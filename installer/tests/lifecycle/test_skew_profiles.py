"""Saved skew profiles never keep QIDI's Klipper from starting after an uninstall."""
from __future__ import annotations

import io
import unittest

from installer.runtime.cli import resolve_runtime_paths
from installer.runtime.compatibility import load_supported_upgrade_sources
from installer.runtime.manifest import load_manifest
from installer.runtime.reporter import PlainReporter
from installer.runtime.runner import run_install
from installer.runtime.uninstall import run_uninstall
from installer.tests.helpers import REPO_ROOT, build_env, homing_fixture_bytes, moonraker_urlopen, stock_printer_data

FIRMWARE = "01.01.06.03"
PROFILES = "vo_skew_profile = 'Calilantern'\nvo_skew_profiles = {'Calilantern': [-0.0012027932, 0.0003005214, -0.0000671755]}\n"


class SkewProfilesLifecycleTests(unittest.TestCase):
    def test_an_update_keeps_the_profiles_and_an_uninstall_leaves_no_skew_section(self) -> None:
        manifest = load_manifest(REPO_ROOT / "installer/package.yaml")
        root = stock_printer_data(manifest, FIRMWARE, homing=homing_fixture_bytes(FIRMWARE))
        paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=build_env(
            root, moonraker_url="http://moonraker.invalid/printer/objects/query?print_stats"))
        variables = paths.config_root / "saved_variables.cfg"
        urlopen = moonraker_urlopen(saved_variables_path=variables)

        def install() -> None:
            run_install(paths, manifest, PlainReporter(io.StringIO()), urlopen=urlopen)

        def naming_skew() -> list[str]:
            return sorted(str(path.relative_to(root)) for path in (root / "config").rglob("*.cfg")
                          if path != variables and "skew" in path.read_text(encoding="utf-8").lower())

        install()
        self.assertIn("config/vo-macros/skew.cfg", naming_skew())
        self.assertTrue((paths.managed_klipper_root / "klippy/extras/vo_skew.py").is_file())
        variables.write_text(variables.read_text(encoding="utf-8").rstrip("\n") + "\n" + PROFILES, encoding="utf-8")
        install()
        self.assertIn(PROFILES, variables.read_text(encoding="utf-8"))

        run_uninstall(paths, manifest, load_supported_upgrade_sources(REPO_ROOT / "installer/supported_upgrade_sources.yaml"),
                      PlainReporter(io.StringIO()), input_stream=io.StringIO("Y\n"), urlopen=urlopen)
        self.assertEqual(naming_skew(), [])
        self.assertFalse((paths.managed_klipper_root / "klippy/extras/vo_skew.py").exists())


if __name__ == "__main__":
    unittest.main()
