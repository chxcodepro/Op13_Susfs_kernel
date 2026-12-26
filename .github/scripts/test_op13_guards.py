"""Exercise actual workflow fragments without touching a boot partition."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[2]
BASH = r"C:\Program Files\Git\bin\bash.exe" if os.name == "nt" else "bash"
HOOK = "__tracepoint_android_vh_mm_get_zone_mark"


class GuardTests(unittest.TestCase):
    def test_device_matrix(self):
        cases = [
            ("6.6.118-android15", "PJZ110", "SM8750", "sun", True),
            ("6.6.118", "CPH2653", "", "sun", True),
            ("6.6.118", "PJZ110", "SM8750-AB", "", True),
            ("5.15.1", "PJZ110", "SM8750", "sun", False),
            ("6.1.0", "PJZ110", "SM8750", "sun", False),
            ("6.60.0", "PJZ110", "SM8750", "sun", False),
            ("6.6.118", "PJZ110", "", "", False),
            ("6.6.118", "PJZ110", "SM8650", "sun", False),
            ("6.6.118", "PJZ110", "SM8750", "pineapple", False),
            ("6.6.118", "other", "SM8750", "sun", False),
            ("6.6.118", "", "SM8750", "sun", False),
        ]
        for *args, expected in cases:
            with self.subTest(args=args):
                r = subprocess.run([BASH, "-c", '. scripts/op13-device.sh; op13_check_device "$@"',
                                    "test", *args], cwd=ROOT)
                self.assertEqual(r.returncode, 0 if expected else 1)

    def test_all_lanes_reject_missing_exports(self):
        lanes = list((ROOT / ".github/workflows").glob("Build*.yml"))
        self.assertEqual(len(lanes), 3)
        for lane in lanes:
            code = lane.read_text(encoding="utf-8")
            guard = re.search(r"          for sym in " + HOOK + r"; do\n.*?^          done",
                              code, re.S | re.M).group()
            self.assertIn("verify_kernel_package.py", code)
            self.assertIn("cp scripts/op13-device.sh ak3_work/tools/op13-device.sh", code)
            self.assertLess(code.index("op13_check_device "), code.index("\n          split_boot"))
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "_ox_debug").mkdir()
                (root / "out").mkdir()
                for present, exported in [(False, False), (True, False), (True, True)]:
                    with self.subTest(lane=lane.name, present=present, exported=exported):
                        table = f"0001 D {HOOK}\n" if present else ""
                        if exported:
                            table += f"0002 r __ksymtab_{HOOK}\n"
                        (root / "out/System.map").write_bytes(table.encode())
                        r = subprocess.run([BASH, "-c", 'set -euo pipefail\nGITHUB_WORKSPACE="$PWD"\n'
                                            + textwrap.dedent(guard)], cwd=root, capture_output=True)
                        self.assertEqual(r.returncode, 0 if exported else 1, r.stderr)
