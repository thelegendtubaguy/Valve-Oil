#!/usr/bin/env python3
"""Build the Max 4's X/Y motor driver firmware with Valve Oil's stall detector from QIDI's image.

firmware/max4-driver-valve-oil-v1.json says what changes. QIDI's image is scrambled with a pad that repeats, so each
change is kept as what to XOR the image with. Nothing flashes the result. What a transfer that stops halfway does to a
driver isn't known.
"""
from __future__ import annotations

import argparse
import json
from hashlib import sha256
from pathlib import Path

MANIFEST = Path(__file__).resolve().parents[1] / "firmware/max4-driver-valve-oil-v1.json"


def patch_driver(stock: bytes, manifest: dict) -> bytes:
    driver = manifest["driver"]
    if len(stock) != driver["size"] or sha256(stock).hexdigest() != driver["stock_sha256"]:
        raise ValueError(f"Not QIDI's Max 4 motor driver image {driver['stock_version']}")
    patched = bytearray(stock)
    for change in driver["changes"]:
        offset = int(change["offset"], 0)
        for index, value in enumerate(bytes.fromhex(change["xor"])):
            patched[offset + index] ^= value
    if sha256(patched).hexdigest() != driver["patched_sha256"]:
        raise ValueError("The changes don't make the image the manifest names")
    return bytes(patched)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock-image", type=Path, required=True,
                        help="QD_MAX4_CLOSED_LOOP_03.01.10.15_20260907.bin from QIDI's package")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    patched = patch_driver(args.stock_image.read_bytes(), json.loads(MANIFEST.read_text()))
    with args.output.open("xb") as output:
        output.write(patched)
    print(f"Wrote {args.output} (SHA-256 {sha256(patched).hexdigest()})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
