"""Every reviewed build of QIDI's touchscreen app is patched to write no .3mf plate thumbnails under gcodes/.thumbs and
remove none, which Valve Oil's agent writes and removes (openspec/specs/qidi-app-duties)."""
from __future__ import annotations

import unittest

from installer.runtime import qidiclient_firmware_popup as popup

CBNZ_X2 = bytes.fromhex("e20300b5")  # cbnz x2, +0x7c
REMOVER_ENTRY = bytes.fromhex("e30300aafd7bb3a9")  # mov x3, x0; stp x29, x30, [sp, #-0xd0]!

# QIDI's reviewed builds, by the stock app's SHA-256.
REVIEWED = {
    "b5285d1a52f1180757360d0893f0f8ed619aaaa31d2d621917c0a963bc3fde4e": "Max 4 01.01.07.01",
    "9287c89267f997c8a20d3f7d2f372a4d2cb96203c2ee461e6cf90bc69741e1d7": "Max 4 01.01.07.02",
    "6c09a58a636427d468b77b78149e5305f0b1182e785a0abff67aec53b3aeb855": "Plus 5 01.01.02.01",
    "51e8f485089febd97a0ba27874710c1e95c96d367700ed15d0c6b44a960c0e2a": "Plus 5 01.01.02.02",
    "6beea0a13cc7448c7f6ab8c345915f22e6d5c04c917a66478d6e43b1ceecd6bf": "Smart 5 01.01.02.01",
    "17f28862359a06855fee1f3e542b335663e162d799153f9086f4c1cc366582d0": "Q2 01.01.03.04",
}
# installer/tests/helpers.py fake_qidiclient() adds a stand-in of a few hundred bytes to BUILDS, under this model, for
# the installer's patch and restore tests. It holds only the sites those tests use and no thumbnail code, and it stays
# in BUILDS for the rest of a test process that ran one of them.
STAND_IN_MODEL = "QD_TEST"


class QidiclientThumbnails(unittest.TestCase):
    def test_every_qidi_build_is_listed_here(self) -> None:
        # A build added to the patch is checked below once it is listed.
        self.assertEqual({sha256 for sha256, build in popup.BUILDS.items() if build.model != STAND_IN_MODEL},
                         set(REVIEWED))

    def test_every_reviewed_build_writes_and_removes_no_thumbnails(self) -> None:
        for sha256, name in REVIEWED.items():
            build = popup.BUILDS[sha256]
            with self.subTest(build=name):
                write, remove = [site for site in build.sites if site.duty == "thumbnails"]
                # The path builder's branch to make the folder falls through to its empty result.
                self.assertEqual((write.original, write.patched), (CBNZ_X2, popup.NOP))
                # The remover of a file's or folder's thumbnails returns false at its entry.
                self.assertEqual((remove.original, remove.patched), (REMOVER_ENTRY, popup.RETURN_FALSE))
                # The builder follows the remover in every build's source tree.
                self.assertEqual(write.offset - remove.offset, 0x580)
                self.assertFalse(write.blocking or remove.blocking or write.retired or remove.retired)

    def test_forms_without_the_thumbnail_sites_are_finished_by_updates(self) -> None:
        for sha256, name in REVIEWED.items():
            build = popup.BUILDS[sha256]
            with self.subTest(build=name):
                # The form each earlier package wrote, without the thumbnail sites, is still taken forward.
                self.assertTrue(build.other_patched_sha256 and build.other_blocked_sha256)
                for form in build.forms():
                    self.assertEqual(popup.stock_sha256(form), sha256)


if __name__ == "__main__":
    unittest.main()
