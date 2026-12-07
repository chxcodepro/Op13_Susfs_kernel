"""Reject a KernelPatch payload whose framing differs from the compiled driver."""
import argparse
import json
import re
from pathlib import Path

FIELDS = ("SUKISU_KPM_ABI_VERSION", "SUKISU_KPM_SUPERCALL_MAGIC",
          "SUKISU_KPM_SUPERCALL_MAGIC2", "SUKISU_KPM_SUPERCALL_MAGIC3")


def protocol(path):
    source = re.sub(r"/\*.*?\*/|//[^\n]*", "", path.read_text(encoding="utf-8"), flags=re.S)
    values = {}
    for field in FIELDS:
        matches = re.findall(r"(?m)^\s*#define\s+" + field + r"\s+(0[xX][0-9a-fA-F]+|[0-9]+)[uUlL]*\s*$", source)
        if len(matches) != 1:
            raise ValueError(f"Expected one numeric {field} in {path}")
        values[field] = int(matches[0], 0)
    return values


def verify(driver, payload):
    actual, expected = protocol(driver), protocol(payload)
    if actual != expected:
        raise ValueError(f"KPM bridge mismatch: driver={actual}, payload={expected}")
    if actual["SUKISU_KPM_ABI_VERSION"] != 2:
        raise ValueError("The Nova lane requires the audited ABI v2 payload")
    return actual


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("driver", type=Path)
    parser.add_argument("payload", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.driver, args.payload), sort_keys=True))
