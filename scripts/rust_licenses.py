#!/usr/bin/env python3
"""Write the license notices of the Rust crates a program in the bundle is built from, from its Cargo.lock: vo-services'
from rust/, or with `--program moonruster` those of Moonruster's fork at the commit scripts/build_moonruster.py pins.

The crates are the third-party ones the workspace's crates use, for the printers' target, without development and
build-only dependencies, which aren't in the program. Their license texts go in LICENSES/<program>-crates.txt and a
table of them in THIRD_PARTY_NOTICES.md between this script's markers. `--check` fails when either is out of date.
vo-services' need cargo with the crates fetched (cargo fetches them when they aren't), and Moonruster's need Docker, as
its build does.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
WORKSPACE = REPO_ROOT / "rust"
TARGET = "aarch64-unknown-linux-musl"
NOTICES = REPO_ROOT / "THIRD_PARTY_NOTICES.md"
# Each program's name for this section's markers, and what its license texts say it is built from.
PROGRAMS = {
    "vo-services": ("rust-crates", "vo-services (installer/system/vo_services/)", "rust/Cargo.lock"),
    "moonruster": ("moonruster-crates", "Moonruster (installer/system/moonruster/)", "its Cargo.lock"),
}
LICENSE_FILE = re.compile(r"^(licen[cs]e|copying|notice|unlicense)", re.IGNORECASE)
# A crate that ships no license file of its own, and the crate from the same repository and license whose files apply.
LICENSE_FROM = {"turbojpeg-sys": "turbojpeg", "asn1-rs-derive": "asn1-rs", "asn1-rs-impl": "asn1-rs"}
# ring names no license for its terms, which its license file has.
OWN_TERMS = "see its license text"
# A crate that builds a bundled C library into the program, and that library's license files, which apply too.
BUNDLED_LICENSES = {"turbojpeg-sys": ("libjpeg-turbo/LICENSE.md", "libjpeg-turbo/README.ijg")}


def cargo(program: str, *arguments: str) -> str:
    if program == "vo-services":
        return subprocess.run(["cargo", *arguments], cwd=WORKSPACE, check=True, capture_output=True, text=True).stdout
    from scripts import build_moonruster

    # Its container sees the cache at /cache.
    output = build_moonruster.container("run", "cargo", *arguments, stdout=subprocess.PIPE, text=True).stdout
    return output.replace('"/cache/', f'"{build_moonruster.CACHE}/')


def crates(program: str) -> list[dict]:
    if program == "moonruster":
        from scripts import build_moonruster

        # A machine that was given the built program has none of its crates, and the container has a network only here.
        build_moonruster.container("fetch", stdout=sys.stderr)
    # cargo tree resolves features as a build for the target does, so it lists only what the program links.
    linked = set(cargo(program, "tree", "--workspace", "--locked", "--target", TARGET, "--edges", "normal", "--prefix",
                       "none", "--format", "{p}").split("\n"))
    linked = {tuple(line.split()[:2]) for line in linked if line.strip() and "(/" not in line and "(*)" not in line}
    metadata = json.loads(cargo(program, "metadata", "--format-version", "1", "--locked", "--filter-platform", TARGET))
    found = [package for package in metadata["packages"]
             if (package["name"], f"v{package['version']}") in linked and package.get("source")]
    return sorted(found, key=lambda package: (package["name"], package["version"]))


def license_files(package: dict, packages: list[dict]) -> list[Path]:
    source = package
    if package["name"] in LICENSE_FROM:
        source = next(other for other in packages if other["name"] == LICENSE_FROM[package["name"]])
    folder = Path(source["manifest_path"]).parent
    files = sorted(path for path in folder.iterdir() if path.is_file() and LICENSE_FILE.match(path.name))
    bundled = Path(package["manifest_path"]).parent
    return files + [bundled / name for name in BUNDLED_LICENSES.get(package["name"], ())]


def texts(program: str, packages: list[dict]) -> str:
    _, name, lock = PROGRAMS[program]
    parts = [
        f"The license texts of the Rust crates {name} is built from, as each crate\n"
        f"ships them. Written by scripts/rust_licenses.py from {lock}.\n",
    ]
    for package in packages:
        files = license_files(package, packages)
        if not files:
            raise SystemExit(f"{package['name']} {package['version']} ships no license file")
        for path in files:
            body = path.read_text(encoding="utf-8", errors="replace").strip("\n")
            name = path.relative_to(Path(package["manifest_path"]).parent).as_posix() if path.is_relative_to(
                Path(package["manifest_path"]).parent) else f"{path.parent.name}/{path.name}"
            parts.append(f"\n{'=' * 100}\n{package['name']} {package['version']} ({package['license'] or OWN_TERMS}): {name}\n"
                         f"{'=' * 100}\n\n{body}\n")
    return "".join(parts)


def markers(program: str) -> tuple[str, str]:
    marker = PROGRAMS[program][0]
    return f"<!-- {marker}:begin (scripts/rust_licenses.py writes this section) -->", f"<!-- {marker}:end -->"


def section(program: str, packages: list[dict]) -> str:
    begin, end = markers(program)
    rows = "\n".join(
        f"| {package['name']} | {package['version']} | {package['license'] or OWN_TERMS} | <{package.get('repository') or ''}> |"
        for package in packages)
    return (f"{begin}\n"
            "| Crate | Version | License | Source |\n|---|---|---|---|\n"
            f"{rows}\n{end}")


def notices(program: str, current: str, packages: list[dict]) -> str:
    begin, end = markers(program)
    start, stop = current.find(begin), current.find(end)
    if start < 0 or stop < start:
        raise SystemExit(f"THIRD_PARTY_NOTICES.md lacks the {begin} and {end} markers")
    return current[:start] + section(program, packages) + current[stop + len(end):]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="fail when the notices are out of date")
    parser.add_argument("--program", choices=list(PROGRAMS), default="vo-services")
    args = parser.parse_args(argv)
    packages = crates(args.program)
    wanted = {REPO_ROOT / f"LICENSES/{args.program}-crates.txt": texts(args.program, packages),
              NOTICES: notices(args.program, NOTICES.read_text(encoding="utf-8"), packages)}
    stale = [path for path, text in wanted.items() if not path.is_file() or path.read_text(encoding="utf-8") != text]
    if args.check:
        for path in stale:
            print(f"{path.relative_to(REPO_ROOT)} is out of date with {PROGRAMS[args.program][2]}; run "
                  f"scripts/rust_licenses.py --program {args.program}.",
                  file=sys.stderr)
        return 1 if stale else 0
    for path in stale:
        path.write_text(wanted[path], encoding="utf-8")
        print(f"wrote {path.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
