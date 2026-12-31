#!/usr/bin/env python3
"""Generate Valve Oil's hash-locked mainboard firmware from QIDI's stock image: the Max 4's closed-loop reply fix, or the
Smart 5's step loss detector."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

if __package__:
    from .build_box_firmware import apply_patches
else:
    from build_box_firmware import apply_patches

FIRMWARE = Path(__file__).resolve().parents[1] / "firmware"
PATCH_MANIFEST = FIRMWARE / "max4-mcu-valve-oil-v1.json"
SMART5_MANIFEST = FIRMWARE / "smart5-mcu-valve-oil-v1.json"


def load_manifest(path: Path = PATCH_MANIFEST) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def patch_mcu(stock: bytes, manifest: dict) -> bytes:
    return apply_patches(stock, manifest["mcu"], "mainboard")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stock-image", type=Path, required=True,
                        help="QIDI's mainboard application image, QD_MAX4_MCU_02.01.01.12 or S5_MCU_02.01.01.110")
    parser.add_argument("--output", type=Path, required=True, help="new file; must not exist")
    args = parser.parse_args()
    try:
        if args.output.exists() or args.output.is_symlink():
            raise ValueError("Output already exists; choose a new destination")
        stock = args.stock_image.read_bytes()
        manifest = next((found for found in map(load_manifest, (PATCH_MANIFEST, SMART5_MANIFEST))
                         if found["mcu"]["stock_sha256"] == hashlib.sha256(stock).hexdigest()), None)
        if manifest is None:
            raise ValueError("Unrecognized stock mainboard image; no patch applied")
        patched = patch_mcu(stock, manifest)
        with args.output.open("xb") as handle:
            handle.write(patched)
    except (OSError, ValueError) as error:
        print(f"Mainboard firmware generation failed: {error}", file=sys.stderr)
        return 1
    print(f"Generated {args.output} ({manifest['mcu']['patched_version']}, SHA-256 {manifest['mcu']['patched_sha256']}). Nothing was flashed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
