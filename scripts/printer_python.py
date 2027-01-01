#!/usr/bin/env python3
"""Run Python code under the printers' Python, Python 3.9 on arm64 Linux with the printers' libraries, which QIDI's
compiled Klipper modules need.

An arm64 Linux machine whose Python is 3.9 with installer/tests/printer-requirements.txt runs it as it is. Anywhere
else it runs in a container, from Python's Debian 11 image pinned by digest, in a local image named for its recipe.
Docker runs that natively on an Apple silicon Mac or an arm64 Linux runner, and through emulation elsewhere.

In the container the checkout is read-only at /repo apart from build/, QIDI's modules are at /qidi-modules
(installer/tests/gcode_flow/qidi_modules.py downloads them), and VO_KLIPPY_LIB names Valve Oil's vo_klippy.so, built from
the checkout (scripts/build_vo_services.py).
"""
from __future__ import annotations

import hashlib
import importlib.util
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
REQUIREMENTS = REPO_ROOT / "installer/tests/printer-requirements.txt"
QIDI_MODULES = REPO_ROOT / "installer/tests/gcode_flow/qidi_modules.py"
# python:3.9-slim-bullseye, Python 3.9.23 on Debian 11, the printers' release.
BASE_IMAGE = "python:3.9-slim-bullseye@sha256:b9e06687fbfc57f6fe563e94e4c8751e39513dde89afc120dc6f56afe5ffc761"
PLATFORM = "linux/arm64"
MODULES_ENV = "VO_QIDI_MODULES"
LIBRARY_ENV = "VO_KLIPPY_LIB"
# What the load cell tests read (installer/tests/load_cell/)
PASSED_ENV = ("VO_LOAD_CELL_ALL",)


def requirements() -> list[str]:
    lines = (line.split("#", 1)[0].strip() for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines())
    return [line for line in lines if line]


def dockerfile() -> str:
    return (f"FROM {BASE_IMAGE}\n"
            f"RUN pip install --no-cache-dir --disable-pip-version-check {' '.join(requirements())}\n")


def is_printers() -> bool:
    """Whether this Python can load QIDI's modules and has the printers' libraries."""
    return (sys.platform == "linux" and platform.machine() in ("aarch64", "arm64") and sys.version_info[:2] == (3, 9)
            and all(importlib.util.find_spec(name) for name in ("jinja2", "greenlet", "cffi", "serial", "crcmod",
                                                                "pyudev")))


def fetch_modules() -> Path:
    """QIDI's modules, downloaded where they're missing; the folder they're in."""
    spec = importlib.util.spec_from_file_location("vo_qidi_modules", QIDI_MODULES)
    module = importlib.util.module_from_spec(spec)
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    spec.loader.exec_module(module)
    return module.fetch()


def fetch_library() -> Path:
    """Valve Oil's Klipper library for the printers, built when this machine doesn't have it yet."""
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from scripts import build_vo_services
    return build_vo_services.library()


def build_image() -> str:
    """The local image, named for its recipe, built when it isn't there yet."""
    recipe = dockerfile()
    tag = f"valve-oil/printer-python:{hashlib.sha256(recipe.encode()).hexdigest()[:16]}"
    present = subprocess.run(["docker", "image", "inspect", tag], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if present.returncode != 0:
        subprocess.run(["docker", "build", "--platform", PLATFORM, "--tag", tag, "-"], input=recipe.encode(), check=True,
                       stdout=sys.stderr)
    return tag


def command(argv: list[str], tree: Path = REPO_ROOT) -> list[str]:
    """The command that runs the printers' Python with ARGV, such as a script and its options, for a caller to run in
    TREE, this checkout or another under the home folder. Relative paths in ARGV are read from there."""
    if is_printers():
        fetch_modules()
        return ["env", f"{LIBRARY_ENV}={fetch_library()}", sys.executable, *argv]
    if shutil.which("docker") is None:
        raise SystemExit("These tests run QIDI's compiled Klipper modules, which need arm64 Linux with Python 3.9. "
                         "Install Docker (https://docs.docker.com/get-docker/), which runs them in a container.")
    if subprocess.run(["docker", "info"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        raise SystemExit("These tests run in a Docker container, and Docker isn't running. Start it and run this again.")
    modules, library = fetch_modules(), fetch_library()
    image = build_image()
    (tree / "build").mkdir(exist_ok=True)
    return ["docker", "run", "--rm", "--init", "--platform", PLATFORM,
            "--user", f"{os.getuid()}:{os.getgid()}", "--workdir", "/repo",
            "-v", f"{tree}:/repo:ro", "-v", f"{tree / 'build'}:/repo/build",
            "-v", f"{modules}:/qidi-modules:ro", "-e", f"{MODULES_ENV}=/qidi-modules",
            "-v", f"{library}:/vo_klippy.so:ro", "-e", f"{LIBRARY_ENV}=/vo_klippy.so",
            # Compiled Python is kept for the run's other workers, outside the checkout.
            "-e", "HOME=/tmp", "-e", "PYTHONPYCACHEPREFIX=/tmp/pycache",
            *(part for name in PASSED_ENV if os.environ.get(name) for part in ("-e", name)),
            image, "python", *argv]
