import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path

from verify_kernel_package import verify
from verify_kpm_protocol import verify as verify_protocol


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
