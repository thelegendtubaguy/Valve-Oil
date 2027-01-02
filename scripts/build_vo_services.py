#!/usr/bin/env python3
"""Build vo-services, Valve Oil's services' program, and vo_klippy.so, Valve Oil's Klipper library, for the printers.

Neither build is in the repository. `scripts/build_installer_bundle.py` and the checks that run the printers' program
ask this script for them (`builds()`), and it builds them only when this machine hasn't built the same source before.

vo-services is a static aarch64-unknown-linux-musl program built from `rust/`, which also builds in the files
OUTSIDE_SOURCES names, for the VO screen. This script builds it in Rust's Alpine image for arm64, pinned by digest,
whose toolchain is the one `rust/rust-toolchain.toml` names and whose native target is the printers'. The image's gcc
and musl build C dependencies for the same target, and the script adds cmake and make at pinned versions for those
built with CMake, such as libjpeg-turbo, in a local image named for its recipe. The build is `--locked`, in a fresh
target directory, with fixed paths inside the container, so the same source gives the same bytes.

The same container builds `rust/crates/vo-klippy` as `vo_klippy.so`, which the installer puts in Valve Oil's Klipper
tree beside c_helper.so (installer/runtime/klipper_tree.py) and Klipper's Python, a glibc program, loads with cffi. It
builds in a target directory of its own with `-C target-feature=-crt-static`, since a musl target makes no shared
library while linking statically, and that flag reaches no other build. The crate uses no C library of its own, so the
library needs none. The build fails unless it names no shared library it needs, exports only the functions
LIBRARY_EXPORT_PREFIXES names, and leaves to the process that loads it only the symbols in LIBRARY_UNDEFINED, which
glibc provides or which are weak and may stay unset.

Docker runs the arm64 image natively on an Apple silicon Mac or an arm64 Linux runner, and through emulation
elsewhere. Crate downloads are kept in ~/.cache/valve-oil/cargo (`VO_CACHE_DIR` moves it), and the last KEEP builds in
~/.cache/valve-oil/vo-services-builds/, each in a folder named by `source_key()`, a hash of what it was built from.
CI builds each source once and passes the folder between its jobs (.github/workflows/check-changed.yml).

`library()` and `--library` build `vo_klippy.so` alone, in seconds, for the tests that run Klipper on the printers' Python
(scripts/printer_python.py). Those builds are in ~/.cache/valve-oil/vo-klippy-builds/, each named by `library_key()`.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.vo_cache import cache_dir  # noqa: E402

WORKSPACE = REPO_ROOT / "rust"
PROGRAM = "vo-services"
LIBRARY = "vo_klippy.so"
# How many sources' builds are kept, at about 12 MB each.
KEEP = 10
LIBRARY_PACKAGE = "vo-klippy"
# The library's functions Klipper calls through cffi, and the only symbols it may export.
LIBRARY_EXPORT_PREFIXES = ("vo_bulk_", "vo_sweep_", "vo_aht20_", "vo_mbus_", "vo_mup_", "vo_cld_", "vo_cuc_", "vo_lc_",
                           "vo_zh_", "vo_tag_", "vo_box_", "vo_exact_")
# What the library may leave to the process that loads it: the memory functions LLVM calls for copies, fills and
# comparisons, strlen, which core reads a C string's length with, and getauxval, which compiler-builtins' atomics read
# the CPU's features with, all of them glibc's in Klipper's Python; and the weak hooks in gcc's crtbeginS.o, which stay
# unset where nothing provides them.
LIBRARY_UNDEFINED = frozenset({
    "memcpy", "memmove", "memset", "memcmp", "bcmp", "strlen", "getauxval",
    "__cxa_finalize", "_ITM_registerTMCloneTable", "_ITM_deregisterTMCloneTable",
    "__register_frame_info", "__deregister_frame_info",
})
TARGET = "aarch64-unknown-linux-musl"
# rust:1.97.1-alpine for linux/arm64 (Alpine 3.24), whose rustc runs as aarch64-unknown-linux-musl.
BUILD_IMAGE = "rust:1.97.1-alpine@sha256:58cc31b637500a7e9098d1592f698a79de86c4b8ffa523195e069399ed06cda3"
TOOLCHAIN = "1.97.1"
# What C dependencies build with, besides the image's gcc 15.2.0, binutils 2.45.1, and musl 1.2.6: Alpine 3.24's
# packages at these versions. Alpine keeps one version of each in a release's repository, so a newer one there fails
# this build until it is pinned here; it never changes a build silently.
BUILD_PACKAGES = ("cmake=4.2.3-r0", "make=4.4.1-r4")
# What the VO screen builds in from outside rust/.
OUTSIDE_SOURCES = (
    "scripts/fonts/Montserrat-VF.ttf",
    "scripts/fonts/NotoSansSC-VF.ttf",
    "scripts/fonts/MPLUS1-VF.ttf",
    "ui/public/favicon.svg",
    "ui/public/valve-tag-mark.svg",
)
DOCKERFILE = f"""FROM {BUILD_IMAGE}
RUN apk add --no-cache {' '.join(BUILD_PACKAGES)}
"""

PROGRAM_SCRIPT = r"""
cargo build --release --locked --target "$TARGET" -p "$PACKAGE"
cp "$CARGO_TARGET_DIR/$TARGET/release/$PACKAGE" "/out/$PACKAGE"
"""
LIBRARY_SCRIPT = r"""
# The Klipper library: dynamically linked, in a target directory of its own, so its flags reach nothing above.
# RUSTFLAGS takes the place of the target's flags for this build only.
CARGO_TARGET_DIR=/tmp/library-target RUSTFLAGS="$LIBRARY_RUSTFLAGS" \
    cargo build --release --locked --target "$TARGET" -p "$LIBRARY_PACKAGE"
cp "/tmp/library-target/$TARGET/release/libvo_klippy.so" /out/vo_klippy.so
readelf -d /out/vo_klippy.so > /out/vo_klippy.dynamic
readelf --dyn-syms -W /out/vo_klippy.so > /out/vo_klippy.dyn-syms
"""


def source_key(repo: Path = REPO_ROOT) -> str:
    """A hash of every file the build reads: rust/'s files and VO UI's messages git doesn't ignore, the others from
    outside rust/, and this script, which names the image and how it builds."""
    return hash_of(repo, ("rust", "ui/src/i18n/locales"), OUTSIDE_SOURCES)


def library_key(repo: Path = REPO_ROOT) -> str:
    """A hash of every file the library's build reads. The crate has no dependencies, so the rest of rust/ doesn't count."""
    return hash_of(repo, ("rust/crates/vo-klippy", "rust/Cargo.toml", "rust/rust-toolchain.toml"))


def hash_of(repo: Path, folders: tuple[str, ...], files: tuple[str, ...] = ()) -> str:
    listed = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *folders],
                            cwd=repo, check=True, capture_output=True).stdout.decode().split("\0")
    names = sorted({*filter(None, listed), *files, str(Path(__file__).resolve().relative_to(repo))})
    digest = hashlib.sha256()
    for name in names:
        path = repo / name
        if not path.is_file():  # deleted in the working tree
            continue
        digest.update(name.encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def pinned_toolchain() -> str:
    match = re.search(r'^channel = "([^"]+)"', (WORKSPACE / "rust-toolchain.toml").read_text(), re.MULTILINE)
    return match.group(1) if match else ""


def build_image() -> str:
    """The local build image, named for its recipe, built when it isn't there yet."""
    tag = f"valve-oil/vo-services-build:{hashlib.sha256(DOCKERFILE.encode()).hexdigest()[:16]}"
    present = subprocess.run(["docker", "image", "inspect", tag], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if present.returncode != 0:
        subprocess.run(["docker", "build", "--platform", "linux/arm64", "--tag", tag, "-"], input=DOCKERFILE.encode(),
                       check=True)
    return tag


def library_problems(dynamic: str, symbols: str) -> list[str]:
    """What keeps the library from loading in Klipper's Python, from `readelf -d` and `readelf --dyn-syms -W` of it:
    a shared library it needs, an undefined symbol outside LIBRARY_UNDEFINED, or exports other than
    LIBRARY_EXPORT_PREFIXES' functions."""
    problems = []
    needed = [line.split("[", 1)[-1].rstrip("]") for line in dynamic.splitlines() if "(NEEDED)" in line]
    if needed:
        problems.append(f"it needs {', '.join(needed)}, which glibc's loader won't find on the printers; nothing in "
                        f"{LIBRARY_PACKAGE} may link a C library")
    exported = []
    for line in symbols.splitlines():
        fields = line.split()
        if len(fields) < 8 or not fields[0].endswith(":") or not fields[0][:-1].isdigit():
            continue
        kind, binding, index, name = fields[3], fields[4], fields[6], fields[7].split("@", 1)[0]
        if binding == "LOCAL" or not name:
            continue
        if index == "UND":
            if name not in LIBRARY_UNDEFINED:
                problems.append(f"it leaves {name} to the process that loads it")
        elif name.startswith(LIBRARY_EXPORT_PREFIXES) and kind == "FUNC":
            exported.append(name)
        else:
            problems.append(f"it exports {name}, which isn't one of the library's functions")
    if not exported:
        problems.append("it exports none of the library's functions")
    return problems


def build(output_dir: Path, repo: Path = REPO_ROOT, script: str = PROGRAM_SCRIPT + LIBRARY_SCRIPT) -> None:
    """Build the Klipper library into output_dir, and the program with it unless SCRIPT leaves it out."""
    if shutil.which("docker") is None:
        raise SystemExit("Building vo-services needs Docker (https://docs.docker.com/get-docker/).")
    if pinned_toolchain() != TOOLCHAIN:
        raise SystemExit(f"rust/rust-toolchain.toml names {pinned_toolchain()}, but the build image carries {TOOLCHAIN}")
    image = build_image()
    cargo_home = cache_dir("cargo")
    cargo_home.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    rustflags = " ".join((
        "--remap-path-prefix=/repo/rust=rust",
        "--remap-path-prefix=/cargo=cargo",
        "--remap-path-prefix=/tmp/target=target",
    ))
    library_rustflags = " ".join((
        "-C target-feature=-crt-static",
        "--remap-path-prefix=/repo/rust=rust",
        "--remap-path-prefix=/cargo=cargo",
        "--remap-path-prefix=/tmp/library-target=target",
    ))
    subprocess.run(
        [
            "docker", "run", "--rm", "--platform", "linux/arm64",
            "--user", f"{os.getuid()}:{os.getgid()}",
            # The checkout, read-only, for the files the VO screen builds in from outside rust/.
            "-v", f"{repo}:/repo:ro",
            "-v", f"{cargo_home}:/cargo",
            "-v", f"{output_dir.resolve()}:/out",
            "-e", "CARGO_HOME=/cargo",
            "-e", "CARGO_TARGET_DIR=/tmp/target",
            "-e", "HOME=/tmp",
            # The image's toolchain, without the components rust-toolchain.toml asks for on the host.
            "-e", f"RUSTUP_TOOLCHAIN={TOOLCHAIN}",
            "-e", f"TARGET={TARGET}",
            "-e", f"PACKAGE={PROGRAM}",
            "-e", f"CARGO_TARGET_{TARGET.upper().replace('-', '_')}_RUSTFLAGS={rustflags}",
            "-e", f"LIBRARY_PACKAGE={LIBRARY_PACKAGE}",
            "-e", f"LIBRARY_RUSTFLAGS={library_rustflags}",
            "-e", "SOURCE_DATE_EPOCH=1764979200",
            "-e", "CARGO_INCREMENTAL=0",
            "-e", "CARGO_TERM_COLOR=never",
            image, "sh", "-c", "set -eu\ncd /repo/rust\n" + script,
        ],
        check=True,
    )
    problems = library_problems((output_dir / "vo_klippy.dynamic").read_text(),
                                (output_dir / "vo_klippy.dyn-syms").read_text())
    if problems:
        raise SystemExit("vo_klippy.so can't load in Klipper's Python on the printers:\n"
                         + "\n".join(f"  - {problem}" for problem in problems))


def builds(rebuild: bool = False) -> Path:
    """The folder with this source's PROGRAM and LIBRARY, built now when this machine doesn't have them."""
    return built("vo-services-builds", source_key(), (PROGRAM, LIBRARY), rebuild, PROGRAM_SCRIPT + LIBRARY_SCRIPT,
                 "Building vo-services and vo_klippy.so, which takes a few minutes")


def library(rebuild: bool = False) -> Path:
    """This source's LIBRARY, built now when this machine doesn't have it."""
    return built("vo-klippy-builds", library_key(), (LIBRARY,), rebuild, LIBRARY_SCRIPT, "Building vo_klippy.so") / LIBRARY


def built(cache: str, key: str, names: tuple[str, ...], rebuild: bool, script: str, message: str) -> Path:
    """The folder KEY of a cache with the builds NAMES in it, made by SCRIPT when one is missing."""
    kept = cache_dir(cache)
    folder = kept / key
    if rebuild or not all((folder / name).is_file() for name in names):
        print(message, file=sys.stderr, flush=True)
        folder.mkdir(parents=True, exist_ok=True)
        # On the same disk as the folder, so each file is renamed into place whole.
        with tempfile.TemporaryDirectory(prefix=".building-", dir=kept) as temporary:
            build(Path(temporary), script=script)
            for name in names:
                os.replace(Path(temporary) / name, folder / name)
    os.utime(folder)
    forget_old(kept)
    return folder


def forget_old(kept: Path) -> None:
    """Remove all but the KEEP builds used last."""
    folders = [path for path in kept.iterdir() if re.fullmatch(r"[0-9a-f]{64}", path.name) and path.is_dir()]
    for folder in sorted(folders, key=lambda path: path.stat().st_mtime, reverse=True)[KEEP:]:
        shutil.rmtree(folder, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output-dir", type=Path, help="also copy the builds here")
    parser.add_argument("--rebuild", action="store_true", help="build even when this source was built here before")
    parser.add_argument("--key", action="store_true", help="print the name of this source's folder and build nothing")
    parser.add_argument("--library", action="store_true", help="build, or name with --key, vo_klippy.so alone")
    args = parser.parse_args(argv)
    if args.key:
        print(library_key() if args.library else source_key())
        return 0
    folder = library(args.rebuild).parent if args.library else builds(args.rebuild)
    for name in (LIBRARY,) if args.library else (PROGRAM, LIBRARY):
        path = folder / name
        print(f"{path} {sha256(path)} ({path.stat().st_size} bytes)")
        if args.output_dir:
            args.output_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, args.output_dir / name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
