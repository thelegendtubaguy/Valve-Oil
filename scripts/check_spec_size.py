#!/usr/bin/env python3
"""Check that each spec in openspec/specs holds between MIN and MAX requirements.

A spec covers one area of the product that a change usually touches as a whole. One that grows past MAX splits into
areas of its own, and one under MIN joins the spec nearest it (openspec/config.yaml).
"""
from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SPECS = REPO_ROOT / "openspec" / "specs"
MIN, MAX = 10, 40


def main() -> int:
    failures = []
    for spec in sorted(SPECS.glob("*/spec.md")):
        count = sum(1 for line in spec.read_text().splitlines() if line.startswith("### Requirement: "))
        name = spec.parent.name
        if count > MAX:
            failures.append(f"{name}: {count} requirements, over {MAX}. Split it into areas of its own.")
        elif count < MIN:
            failures.append(f"{name}: {count} requirements, under {MIN}. Move them into the spec nearest it.")
    for failure in failures:
        print(failure)
    if failures:
        return 1
    print("Spec sizes check passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
