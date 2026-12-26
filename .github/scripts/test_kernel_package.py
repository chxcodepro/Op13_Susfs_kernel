import hashlib
import tempfile
import unittest
from unittest.mock import patch
import zipfile
from pathlib import Path

from verify_kernel_package import verify
from verify_kpm_protocol import verify as verify_protocol
import verify_sukisu_uapi as uapi


class PackageTests(unittest.TestCase):
    def setUp(self):
        cache = Path(__file__).resolve().parents[2] / ".cache"
        cache.mkdir(exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=cache)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.config, self.image, self.package, self.status = [self.root / name for name in
            ("final.config", "Image", "kernel.zip", "status.txt")]
        self.config.write_text("CONFIG_ZRAM=m\nCONFIG_ZSMALLOC=m\nCONFIG_KPM=y\n")
        self.image.write_bytes(b"patched kernel image")
        self.sha = hashlib.sha256(self.image.read_bytes()).hexdigest()
        self.status.write_text(f"status=patched\nraw_image_sha256=old\npatched_image_sha256={self.sha}\n")
        self.files = {"Image": self.image.read_bytes(), "anykernel.sh": b'touch "$RFM/disable"\n',
                      "tools/busybox": b"\x7fELF\x02\x01" + bytes(12) + (183).to_bytes(2, "little")}

        self.files["tools/op13-device.sh"] = (cache.parent / "scripts/op13-device.sh").read_bytes()
        self.files["anykernel.sh"] += (
            b'. ./tools/op13-device.sh || abort\n'
            b'op13_check_device "$kernel_version" "$model" "$soc" "$plat" || abort\nsplit_boot\n'
        )

    def test_missing_device_guard(self):
        del self.files["tools/op13-device.sh"]
        with self.assertRaisesRegex(ValueError, "device guard"):
            self.check()

    def test_late_device_guard(self):
        self.files["anykernel.sh"] = b'echo start\nsplit_boot\n' + self.files["anykernel.sh"]
        with self.assertRaisesRegex(ValueError, "precede"):
            self.check()

    def check(self):
        with zipfile.ZipFile(self.package, "w") as archive:
            for name, data in self.files.items():
                archive.writestr(name, data)
        return verify(self.config, self.image, self.package, self.status, "Off")

    def test_valid_patched_image_and_arm64_tools(self):
        self.assertEqual(self.check()["image_sha256"], self.sha)

    def test_rejects_raw_image_even_when_config_enables_kpm(self):
        self.status.write_text(f"status=patched\nraw_image_sha256={self.sha}\npatched_image_sha256={self.sha}\n")
        with self.assertRaisesRegex(ValueError, "unpatched"):
            self.check()

    def test_rejects_a_different_packaged_image(self):
        self.files["Image"] = b"raw image"
        with self.assertRaisesRegex(ValueError, "Packaged Image differs"):
            self.check()

    def test_rejects_32_bit_flash_tools(self):
        self.files["tools/busybox"] = b"\x7fELF\x01\x01" + bytes(12) + (40).to_bytes(2, "little")
        with self.assertRaisesRegex(ValueError, "Non-AArch64"):
            self.check()

    def test_rejects_bundled_legacy_ram_override(self):
        self.files["ramfix/service.sh"] = b"setprop persist.sys.oplus.nandswap.condition true"
        with self.assertRaisesRegex(ValueError, "bundled again"):
            self.check()

    def test_requires_disabling_existing_override(self):
        self.files["anykernel.sh"] = b"echo done"
        with self.assertRaisesRegex(ValueError, "does not disable"):
            self.check()

    def test_rejects_unrequested_adios_default(self):
        self.config.write_text(self.config.read_text() + "CONFIG_MQ_IOSCHED_DEFAULT_ADIOS=y\n")
        with self.assertRaisesRegex(ValueError, "ADIOS"):
            self.check()

    def test_rejects_recovery_write_protection(self):
        self.config.write_text(self.config.read_text() + "CONFIG_BBG_BLOCK_RECOVERY=y\n")
        with self.assertRaisesRegex(ValueError, "prevent flashing"):
            self.check()

    def test_disabled_kpm_does_not_require_a_patch_status(self):
        self.config.write_text(self.config.read_text().replace("CONFIG_KPM=y", "# CONFIG_KPM is not set"))
        self.status.unlink()
        self.assertEqual(self.check()["aarch64_tools"], 1)


class ProtocolTests(unittest.TestCase):
    def test_archived_ultra_contract_still_checks_driver_without_missing_release_tags(self):
        root = Path(__file__).resolve().parents[2]
        contract = root / ".github/compat/sukisu-ultra-v4.3.json"
        with tempfile.TemporaryDirectory(dir=root/".cache") as folder:
            kernel = Path(folder)
            (kernel/"include/uapi").mkdir(parents=True)
            (kernel/"include/uapi/supercall.h").write_text("#define KERNEL_SU_UAPI_VERSION 6\n")
            extension = kernel/"include/uapi/extension.h"
            extension.write_text("#define KSU_EXTENSION_API_VERSION 2\n enum { KSU_EXTENSION_VERSION_SPOOF = 5 };\n")
            with patch.object(uapi, "github_json", side_effect=AssertionError("No live lookup for archived contract")):
                result = uapi.verify(kernel, manager_version="41150", archived_contract=contract)
                self.assertEqual(result["mode"], "archived-contract-checked")
                self.assertEqual(result["manager_uapi"], 6)
                with self.assertRaisesRegex(ValueError, "explicitly recorded"):
                    uapi.verify(kernel, manager_version="35000", archived_contract=contract)
                extension.unlink()
                with self.assertRaisesRegex(ValueError, "extension mismatch"):
                    uapi.verify(kernel, manager_version="41150", archived_contract=contract)

    def test_rejects_v1_payload_even_if_its_comment_says_v2(self):
        cache = Path(__file__).resolve().parents[2] / ".cache"
        cache.mkdir(exist_ok=True)
        header = "/* ABI v2 */\n#define SUKISU_KPM_ABI_VERSION {abi}\n" + "\n".join(
            f"#define SUKISU_KPM_SUPERCALL_MAGIC{suffix} {value}UL"
            for suffix, value in (("", "0x53554b504d000002"), ("2", "0x4b504d4252494447"), ("3", "0x53554b494e544552")))
        with tempfile.TemporaryDirectory(dir=cache) as folder:
            driver, payload = Path(folder)/"driver.h", Path(folder)/"payload.h"
            driver.write_text(header.format(abi=2))
            payload.write_text(header.format(abi=1))
            with self.assertRaisesRegex(ValueError, "mismatch"):
                verify_protocol(driver, payload)
            payload.write_text(header.format(abi=2))
            self.assertEqual(verify_protocol(driver, payload)["SUKISU_KPM_ABI_VERSION"], 2)


if __name__ == "__main__":
    unittest.main()
