#!/usr/bin/env python3
"""Build Moonruster, the Moonraker server `moonruster.sh on` puts in place of QIDI's, for the printers.

The program isn't in this repository, and neither is its source, Valve Oil's fork at REPOSITORY. This fetches the
fork's COMMIT, whose files git checks against that hash, and builds it with the fork's own tools/container.sh: a static
arm64 program, from a container pinned by digest and the crates its lock file pins, without a network. Each commit is
built once on a machine and kept in the cache (scripts/vo_cache.py). It needs git and Docker, and takes a few minutes.

VO_MOONRUSTER_SOURCE names another repository to fetch COMMIT from, such as a clone on this machine that has it before
GitHub does. To change the program, push the fork, set COMMIT, and run `scripts/rust_licenses.py --program moonruster`.
"""
from __future__ import annotations

import fcntl
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.vo_cache import cache_dir  # noqa: E402

REPOSITORY = "https://github.com/thelegendtubaguy/moonruster"
COMMIT = "c50392ceeb4e1cc7600e0a7b2b51c8c0213d75ff"
PROGRAM = "moonruster"
KEPT = cache_dir("moonruster-builds")
# What tools/container.sh keeps between builds: the crates' downloads.
CACHE = cache_dir("moonruster-cargo")


def source() -> Path:
    """The fork's files at COMMIT, fetched where they aren't kept yet."""
    folder = KEPT / COMMIT / "source"
    if not (folder / "Cargo.lock").is_file():
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        for command in (("init", "--quiet"),
                        ("fetch", "--quiet", "--depth", "1", os.environ.get("VO_MOONRUSTER_SOURCE") or REPOSITORY, COMMIT),
                        ("-c", "advice.detachedHead=false", "checkout", "--quiet", COMMIT)):
            subprocess.run(["git", *command], cwd=folder, check=True)
    return folder


def container(*arguments: str, **options) -> subprocess.CompletedProcess:
    """The fork's tools/container.sh, which builds and tests it."""
    if shutil.which("docker") is None:
        raise SystemExit("Building Moonruster needs Docker (https://docs.docker.com/get-docker/).")
    CACHE.mkdir(parents=True, exist_ok=True)
    jobs = os.environ.get("MOONRUSTER_JOBS") or str(min(os.cpu_count() or 1, 6))
    return subprocess.run([str(source() / "tools/container.sh"), *arguments], check=True, stdin=subprocess.DEVNULL,
                          env={**os.environ, "MOONRUSTER_CACHE": str(CACHE), "MOONRUSTER_JOBS": jobs}, **options)


def build() -> Path:
    """The program built from COMMIT, now when this machine doesn't have it."""
    program = KEPT / COMMIT / PROGRAM
    KEPT.mkdir(parents=True, exist_ok=True)
    with (KEPT / "lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # checks that need it run side by side
        return _built(program)


def _built(program: Path) -> Path:
    if not program.is_file():
        print("Building Moonruster, which takes a few minutes", file=sys.stderr, flush=True)
        container("fetch", stdout=sys.stderr)
        container("build", stdout=sys.stderr)
        partial = program.with_name(PROGRAM + ".partial")
        shutil.copy2(CACHE / "dist/moonruster-linux-aarch64", partial)
        partial.replace(program)
        # Over 1 GB, and of no use to another commit's build.
        shutil.rmtree(CACHE / "target", ignore_errors=True)
    return program


if __name__ == "__main__":
    print(COMMIT if sys.argv[1:] == ["--key"] else build())
