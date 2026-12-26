"""Check the bytes users flash, rather than trusting a successful compilation."""
import argparse
import hashlib
import json
import zipfile
from pathlib import Path


def verify(config, image, package, status, adios):
    options = dict(line.split("=", 1) for line in config.read_text().splitlines()
                   if line.startswith("CONFIG_") and "=" in line)
    for name in ("CONFIG_ZRAM", "CONFIG_ZSMALLOC"):
        if options.get(name) != "m":
            raise ValueError(f"{name}=m required for vendor HybridSwap")
    for name in ("CONFIG_BBG_BLOCK_RECOVERY", "CONFIG_BBG_BLOCK_BOOT"):
        if options.get(name) == "y":
            raise ValueError(f"{name} would prevent flashing from Android")
    if adios == "Off" and options.get("CONFIG_MQ_IOSCHED_DEFAULT_ADIOS") == "y":
        raise ValueError("ADIOS became the default despite adios=Off")
    digest = hashlib.sha256(image.read_bytes()).hexdigest()
    if options.get("CONFIG_KPM") == "y":
        metadata = dict(line.split("=", 1) for line in status.read_text().splitlines() if "=" in line)
        if (metadata.get("status") != "patched"
                or metadata.get("patched_image_sha256") != digest
                or metadata.get("raw_image_sha256") == digest):
            raise ValueError("KPM Image is unpatched or differs from the audited Image")
    with zipfile.ZipFile(package) as archive:
        if archive.testzip():
            raise ValueError("Corrupt AnyKernel3 archive")
        if hashlib.sha256(archive.read("Image")).hexdigest() != digest:
            raise ValueError("Packaged Image differs from the standalone artifact")
        if any(name.startswith("ramfix/") for name in archive.namelist()):
            raise ValueError("Legacy RAM property override was bundled again")
        script = archive.read("anykernel.sh").decode()
        if "persist.sys.oplus.nandswap.condition" in script:
            raise ValueError("Flasher forces the legacy RAM property override")
        if 'touch "$RFM/disable"' not in script:
            raise ValueError("Flasher does not disable the legacy RAM override module")
        guard = "tools/op13-device.sh"
        expected = (Path(__file__).resolve().parents[2] / "scripts/op13-device.sh").read_bytes()
        if guard not in archive.namelist() or archive.read(guard) != expected:
            raise ValueError("Missing or modified OP13 device guard")
        before, separator, _ = script.partition("\nsplit_boot")
        if (not separator or ". ./tools/op13-device.sh || abort" not in before
                or 'op13_check_device "$kernel_version" "$model" "$soc" "$plat" ||' not in before):
            raise ValueError("Device verification must precede split_boot")
        checked = 0
        for name in archive.namelist():
            if name.startswith("tools/") and not name.endswith("/"):
                data = archive.read(name)
                if data.startswith(b"\x7fELF"):
                    if len(data) < 20 or data[4:6] != b"\x02\x01" or int.from_bytes(data[18:20], "little") != 183:
                        raise ValueError(f"Non-AArch64 tool in flashable package: {name}")
                    checked += 1
        if checked == 0 or not archive.read("tools/busybox").startswith(b"\x7fELF"):
            raise ValueError("No verified ELF tools/busybox in flashable package")
    return {"image_sha256": digest, "aarch64_tools": checked, "package": str(package)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("config", "image", "package", "status"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--adios", choices=("On", "Off"), required=True)
    args = parser.parse_args()
    print(json.dumps(verify(args.config, args.image, args.package, args.status, args.adios)))
