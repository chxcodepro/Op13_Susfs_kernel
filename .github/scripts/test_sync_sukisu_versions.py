import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import URLError

import sync_sukisu_versions as sync


PIN = "4bec532dd447e2852aa8932afa768255350c103a"
NOVA_ASSETS = [
    "ksud-aarch64-linux-android",
    "lkm-aarch64-android15-6.6_kernelsu.ko",
    "SukiSU_Nova_v3.0.0_35000-arm64-v8a-release.apk",
    "SukiSU_Nova_v3.0.0_35000-armeabi-v7a-release.apk",
    "SukiSU_Nova_v3.0.0_35000-riscv64-release.apk",
    "SukiSU_Nova_v3.0.0_35000-x86_64-release.apk",
]
MANAGER_UAPI6 = "static const __u32 KERNEL_SU_UAPI_VERSION = 6;\n"
KERNEL_UAPI6 = "DECLARE(__u32, KERNEL_SU_UAPI_VERSION, 6);\n"
EXTENSIONS = "KSU_EXTENSION_VERSION_SPOOF = 5,\n#define KSU_EXTENSION_API_VERSION   2u\n"


def release(*names, **fields):
    return dict(tag_name="v4.2.1", assets=[{"name": name} for name in names], **fields)


def nova(*names, tag="v3.0.0", **fields):
    return dict(tag_name=tag, assets=[{"name": name} for name in names or NOVA_ASSETS], **fields)


def fetcher(manager_uapi=MANAGER_UAPI6, kernel_uapi=KERNEL_UAPI6,
            manager_ext=EXTENSIONS, kernel_ext=EXTENSIONS):
    files = {
        ("uapi/supercall.h", "v3.0.0"): manager_uapi,
        ("uapi/extension.h", "v3.0.0"): manager_ext,
        ("kernel/include/uapi/supercall.h", PIN): kernel_uapi,
        ("kernel/include/uapi/extension.h", PIN): kernel_ext,
    }

    def fetch(paths, ref, optional=False):
        text = files.get((paths[0], ref), "")
        if not text and not optional:
            raise ValueError(f"missing {paths[0]}@{ref}")
        return text

    return fetch


class LegacyReleaseVersionTests(unittest.TestCase):
    """verify_sukisu_uapi.py 仍用 release_version 查旧 Ultra 管理器，行为保持不变。"""

    def test_official_apk_wins_over_other_assets(self):
        payload = release("Other_99999-release.apk", "SukiSU_v4.2.1_40994-release.apk")
        self.assertEqual(sync.release_version(payload), "40994")

    def test_release_apk_wins_over_fallback(self):
        payload = release("SukiSU_88888-debug.apk", "SukiSU_v4.2.1_40994-release.apk")
        self.assertEqual(sync.release_version(payload), "40994")

    def test_fallback_matches_build_resolver(self):
        self.assertEqual(sync.release_version(release("Manager_12345_40994.apk")), "40994")

    def test_invalid_releases_fail(self):
        for payload in [
            release("SukiSU_40994-release.apk", draft=True),
            release("SukiSU_40994-release.apk", prerelease=True),
            release("source.zip"),
            release("SukiSU_Nova_v3.0.0_35000-arm64-v8a-release.apk"),
            release("SukiSU_00000-release.apk"),
            {"assets": [{"name": "SukiSU_40994-release.apk"}]},
        ]:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                sync.release_version(payload)


class NovaReleaseTests(unittest.TestCase):
    def test_v3_release_assets(self):
        self.assertEqual(sync.nova_release(nova()), ("v3.0.0", "35000"))

    def test_invalid_releases_fail(self):
        for payload in [
            nova(draft=True),
            nova(prerelease=True),
            nova(tag=""),
            nova(tag='v3"; rm -rf /'),
            nova("SukiSU_Nova_v3.0.0_35000-x86_64-release.apk"),
            nova("SukiSU_Nova_v3.0.0_35000-arm64-v8a-release.apk",
                 "SukiSU_Nova_v3.0.0_35001-x86_64-release.apk"),
            nova("SukiSU_Nova_v3.0.0_00000-arm64-v8a-release.apk"),
            nova("SukiSU_v4.3.0_41150-release.apk"),
            nova("SukiSU_Nova_v3.0.0_35000-arm64-v8a-debug.apk"),
        ]:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                sync.nova_release(payload)


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.source = sync.NOVA_WORKFLOW.read_bytes().decode("utf-8").replace("\r\n", "\n")

    def test_pin_matches_setup_and_both_defaults(self):
        self.assertEqual(sync.workflow_pin(self.source), PIN)
        self.assertEqual(sync.workflow_pin(self.source.replace("\n", "\r\n")), PIN)

    def test_pin_disagreement_fails(self):
        once = self.source.replace(f'default: "{PIN}"', 'default: "builtin"', 1)
        for source in [
            once,
            self.source.replace(f'  SUKISU_SETUP_REF: "{PIN}"', '  SUKISU_SETUP_REF: "builtin"'),
        ]:
            with self.subTest(source=source[:40]), self.assertRaises(ValueError):
                sync.workflow_pin(source)

    def test_manager_lines_update_and_stay_idempotent(self):
        updated = sync.update_manager(self.source, "v3.1.0", "35100")
        self.assertIn('  NOVA_MANAGER_TAG: "v3.1.0"\n  NOVA_MANAGER_VERSION: "35100"\n', updated)
        self.assertEqual(sync.update_manager(updated, "v3.1.0", "35100"), updated)
        self.assertEqual(
            sync.update_manager(self.source, "v3.1.0", "35100").replace(
                '"v3.1.0"', '"v3.0.0"').replace('"35100"', '"35000"'),
            self.source,
        )

    def test_line_endings_are_preserved(self):
        crlf = self.source.replace("\n", "\r\n")
        updated = sync.update_manager(crlf, "v3.1.0", "35100")
        self.assertEqual(updated.count("\r\n"), updated.count("\n"))

    def test_bad_values_or_layout_fail(self):
        for tag, version in [('v3"x', "35100"), ("v3.1.0", "${{ github.token }}"), ("v3.1.0", "00000")]:
            with self.subTest(tag=tag, version=version), self.assertRaises(ValueError):
                sync.update_manager(self.source, tag, version)
        with self.assertRaises(ValueError):
            sync.update_manager(self.source.replace("NOVA_MANAGER_VERSION", "OTHER"), "v3.1.0", "35100")


class CheckPairTests(unittest.TestCase):
    def test_matching_contract(self):
        self.assertEqual(sync.check_pair("v3.0.0", PIN, fetcher()), {
            "manager_uapi": 6,
            "kernel_uapi": 6,
            "manager_extension_api": 2,
            "kernel_extension_api": 2,
        })

    def test_missing_extension_headers_are_allowed(self):
        result = sync.check_pair("v3.0.0", PIN, fetcher(manager_ext="", kernel_ext=""))
        self.assertEqual((result["manager_extension_api"], result["kernel_extension_api"]), (0, 0))

    def test_uapi_mismatch_fails(self):
        manager7 = MANAGER_UAPI6.replace("= 6", "= 7")
        with self.assertRaisesRegex(ValueError, "UAPI 7.*UAPI 6"):
            sync.check_pair("v3.0.0", PIN, fetcher(manager_uapi=manager7))

    def test_missing_version_spoof_fails(self):
        with self.assertRaisesRegex(ValueError, "版本伪装"):
            sync.check_pair("v3.0.0", PIN, fetcher(kernel_ext="#define KSU_EXTENSION_API_VERSION 2u\n"))


class SyncWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.source = sync.NOVA_WORKFLOW.read_bytes().decode("utf-8").replace("\r\n", "\n")
        self.newer = nova(*[name.replace("v3.0.0_35000", "v3.1.0_35100") for name in NOVA_ASSETS], tag="v3.1.0")
        self.fetch = fetcher()
        files = {("uapi/supercall.h", "v3.1.0"): MANAGER_UAPI6, ("uapi/extension.h", "v3.1.0"): EXTENSIONS}
        base = self.fetch
        self.fetch = lambda paths, ref, optional=False: files.get((paths[0], ref)) or base(paths, ref, optional)

    def test_check_mode_then_write_then_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "workflow.yml"
            path.write_bytes(self.source.encode("utf-8"))
            result = sync.sync_workflow(path, self.newer, True, self.fetch)
            self.assertEqual((result["tag"], result["version"], result["changed"]), ("v3.1.0", "35100", True))
            self.assertEqual(path.read_bytes(), self.source.encode("utf-8"))
            self.assertTrue(sync.sync_workflow(path, self.newer, fetch=self.fetch)["changed"])
            self.assertFalse(sync.sync_workflow(path, self.newer, fetch=self.fetch)["changed"])
            self.assertIn('NOVA_MANAGER_TAG: "v3.1.0"', path.read_text(encoding="utf-8"))

    def test_incompatible_manager_leaves_file_unchanged(self):
        manager7 = fetcher(manager_uapi=MANAGER_UAPI6.replace("= 6", "= 7"))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "workflow.yml"
            path.write_bytes(self.source.encode("utf-8"))
            with self.assertRaises(ValueError):
                sync.sync_workflow(path, nova(), fetch=manager7)
            self.assertEqual(path.read_bytes(), self.source.encode("utf-8"))


class MainTests(unittest.TestCase):
    def setUp(self):
        self.source = sync.NOVA_WORKFLOW.read_bytes().decode("utf-8").replace("\r\n", "\n")

    def run_main(self, directory, drift):
        workflow = Path(directory) / "workflow.yml"
        output = Path(directory) / "outputs"
        summary = Path(directory) / "summary"
        workflow.write_bytes(self.source.encode("utf-8"))
        real_sync = sync.sync_workflow
        with patch.object(sync, "NOVA_WORKFLOW", workflow), \
             patch.object(sync, "latest_release", return_value=nova()), \
             patch.object(sync, "sync_workflow",
                          lambda path, payload, check=False: real_sync(path, payload, check, fetcher())), \
             patch.object(sync, "builtin_drift", **drift), \
             patch.dict("os.environ", {"GITHUB_OUTPUT": str(output), "GITHUB_STEP_SUMMARY": str(summary)}), \
             patch("sys.argv", ["sync_sukisu_versions.py"]), \
             contextlib.redirect_stdout(io.StringIO()) as stdout:
            code = sync.main()
        return code, output.read_text(encoding="utf-8"), summary.read_text(encoding="utf-8"), stdout.getvalue()

    def test_current_manager_reports_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            code, output, summary, _ = self.run_main(directory, {"return_value": (PIN, 0)})
        self.assertEqual(code, 0)
        self.assertEqual(output, "tag=v3.0.0\nversion=35000\nchanged=false\n")
        self.assertIn("v3.0.0（versionCode 35000）", summary)
        self.assertIn("builtin 分支与固定源码一致", summary)

    def test_builtin_drift_is_a_notice_not_a_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            code, _, summary, stdout = self.run_main(directory, {"return_value": ("a" * 40, 3)})
        self.assertEqual(code, 0)
        self.assertIn("::notice::", stdout)
        self.assertIn("多 3 个提交", summary)

    def test_drift_lookup_failure_only_warns(self):
        with tempfile.TemporaryDirectory() as directory:
            code, _, summary, stdout = self.run_main(directory, {"side_effect": URLError("offline")})
        self.assertEqual(code, 0)
        self.assertIn("::warning::", stdout)
        self.assertIn("查询失败", summary)

    def test_api_failure_does_not_update_workflow(self):
        with patch.object(sync, "latest_release", side_effect=URLError("offline")), \
             patch.object(sync, "sync_workflow") as writer, \
             patch("sys.argv", ["sync_sukisu_versions.py"]), \
             contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(sync.main(), 1)
            writer.assert_not_called()
            self.assertIn("offline", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
