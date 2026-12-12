"""vo-qidi-agent writes each .gcode.3mf file's plate pictures where QIDI's Moonraker names its thumbnails,
.thumbs/<folder>/<name>.gcode/plate_<N>.png under printer_data/gcodes, as QIDI's touchscreen app did, and removes them
with the file (openspec/specs/qidi-app-duties)."""
from __future__ import annotations

import os
import time
import zipfile

from installer.tests.interface.agent_printer import PRINTER_DATA, AgentCase
from installer.tests.interface.harness import for_each_implementation
from installer.tests.interface.test_qidi_files import SLICED, write_3mf


def member(path, name: str) -> bytes:
    with zipfile.ZipFile(path) as archive:
        return archive.read(name)


class ThumbnailCase(AgentCase):
    def setUp(self) -> None:
        super().setUp()
        self.gcodes = self.printer.path(f"{PRINTER_DATA}/gcodes")

    def methods(self) -> dict:
        return {**super().methods(), "server.files.metascan": {}}

    def pictures(self, folder: str) -> dict[str, bytes]:
        """The finished pictures in a folder, without the temporary file of one being written."""
        path = self.gcodes / ".thumbs" / folder
        if not path.is_dir():
            return {}
        return {entry.name: entry.read_bytes() for entry in sorted(path.iterdir()) if entry.name.startswith("plate_")}

    def wait_for_pictures(self, folder: str, count: int) -> dict[str, bytes]:
        self.moonraker.wait_until(lambda: len(self.pictures(folder)) == count, message=f"{count} pictures in {folder}")
        return self.pictures(folder)

    def changed(self, action: str, path: str, source: str | None = None) -> None:
        change = {"action": action, "item": {"root": "gcodes", "path": path}}
        if source is not None:
            change["source_item"] = {"root": "gcodes", "path": source}
        self.moonraker.notify("notify_filelist_changed", [change])


class Thumbnails(ThumbnailCase):
    def test_files_there_at_the_start_get_each_plates_picture(self) -> None:
        (self.gcodes / "parts").mkdir()
        write_3mf(self.gcodes / "parts/Campfire lamp.gcode.3mf", SLICED["Campfire lamp.gcode.3mf"])
        write_3mf(self.gcodes / "Foldable_carrot.gcode.3mf", SLICED["Foldable_carrot.gcode.3mf"])
        write_3mf(self.gcodes / "project.3mf", SLICED["Foldable_carrot.gcode.3mf"])
        # A file whose picture is newer than it keeps that picture.
        write_3mf(self.gcodes / "Little+Stitch.gcode.3mf", SLICED["Little+Stitch.gcode.3mf"])
        kept = self.gcodes / ".thumbs/Little+Stitch.gcode/plate_1.png"
        kept.parent.mkdir(parents=True)
        kept.write_bytes(b"\x89PNG kept")
        later = os.stat(self.gcodes / "Little+Stitch.gcode.3mf").st_mtime + 10
        os.utime(kept, (later, later))
        self.start()

        lamp = self.wait_for_pictures("parts/Campfire lamp.gcode", 3)
        carrot = self.wait_for_pictures("Foldable_carrot.gcode", 1)

        self.assertEqual(list(lamp), ["plate_1.png", "plate_2.png", "plate_3.png"])
        for index in (1, 2, 3):
            self.assertEqual(lamp[f"plate_{index}.png"],
                             member(self.gcodes / "parts/Campfire lamp.gcode.3mf", f"Metadata/plate_{index}.png"))
        self.assertEqual(carrot["plate_1.png"],
                         member(self.gcodes / "Foldable_carrot.gcode.3mf", "Metadata/plate_1.png"))
        self.assertEqual(kept.read_bytes(), b"\x89PNG kept")
        self.assertFalse((self.gcodes / ".thumbs/project").exists())

    def test_a_new_file_gets_its_pictures_and_loses_them_when_deleted(self) -> None:
        self.start()
        path = self.gcodes / "Campfire lamp.gcode.3mf"
        write_3mf(path, SLICED["Campfire lamp.gcode.3mf"])
        self.changed("create_file", "Campfire lamp.gcode.3mf")
        self.wait_for_pictures("Campfire lamp.gcode", 3)

        # Written again over the old ones when the file changes, leaving no temporary file.
        write_3mf(path, SLICED["Foldable_carrot.gcode.3mf"])
        self.changed("modify_file", "Campfire lamp.gcode.3mf")
        self.moonraker.wait_until(
            lambda: self.pictures("Campfire lamp.gcode").get("plate_1.png")
            == member(path, "Metadata/plate_1.png"), message="plate 1 written again")
        # The file's one plate is written, so no temporary file is left.
        self.assertEqual(sorted(entry.name for entry in (self.gcodes / ".thumbs/Campfire lamp.gcode").iterdir()),
                         ["plate_1.png", "plate_2.png", "plate_3.png"])

        path.unlink()
        self.changed("delete_file", "Campfire lamp.gcode.3mf")
        self.moonraker.wait_until(lambda: not (self.gcodes / ".thumbs/Campfire lamp.gcode").exists(),
                                  message="pictures removed")

    def test_a_plate_keeps_the_index_its_slice_info_gives_it(self) -> None:
        self.start()
        path = self.gcodes / "second.gcode.3mf"
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("Metadata/slice_info.config",
                             '<config><plate><metadata key="index" value="2"/></plate></config>')
            archive.writestr("Metadata/plate_1.png", b"\x89PNG one")
            archive.writestr("Metadata/plate_2.png", b"\x89PNG two")
        self.changed("create_file", "second.gcode.3mf")
        self.assertEqual(self.wait_for_pictures("second.gcode", 1), {"plate_2.png": b"\x89PNG two"})

    def test_a_moved_file_is_rescanned_under_its_new_name(self) -> None:
        write_3mf(self.gcodes / "a.gcode.3mf", SLICED["Foldable_carrot.gcode.3mf"])
        self.start()
        self.wait_for_pictures("a.gcode", 1)

        (self.gcodes / "parts").mkdir()
        (self.gcodes / "a.gcode.3mf").rename(self.gcodes / "parts/b.gcode.3mf")
        self.changed("move_file", "parts/b.gcode.3mf", "a.gcode.3mf")

        self.wait_for_pictures("parts/b.gcode", 1)
        self.moonraker.wait_for("server.files.metascan", where=lambda params: params == {"filename": "parts/b.gcode.3mf"})
        self.assertFalse((self.gcodes / ".thumbs/a.gcode").exists())

    def test_a_moved_folder_moves_its_pictures(self) -> None:
        (self.gcodes / "old").mkdir()
        write_3mf(self.gcodes / "old/a.gcode.3mf", SLICED["Foldable_carrot.gcode.3mf"])
        self.start()
        self.wait_for_pictures("old/a.gcode", 1)

        (self.gcodes / "old").rename(self.gcodes / "new")
        self.changed("move_dir", "new", "old")

        self.wait_for_pictures("new/a.gcode", 1)
        self.moonraker.wait_for("server.files.metascan", where=lambda params: params == {"filename": "new/a.gcode.3mf"})
        self.assertFalse((self.gcodes / ".thumbs/old").exists())

        (self.gcodes / "new/a.gcode.3mf").unlink()
        (self.gcodes / "new").rmdir()
        self.changed("delete_dir", "new")
        self.moonraker.wait_until(lambda: not (self.gcodes / ".thumbs/new").exists(), message="folder removed")
        self.assertTrue((self.gcodes / ".thumbs").is_dir())

    def test_a_folder_copied_in_gets_its_pictures(self) -> None:
        self.start()
        (self.gcodes / "USB/deep").mkdir(parents=True)
        write_3mf(self.gcodes / "USB/deep/a.gcode.3mf", SLICED["Foldable_carrot.gcode.3mf"])
        (self.gcodes / "USB/broken.gcode.3mf").write_bytes(b"not a zip")
        self.changed("create_dir", "USB")
        self.wait_for_pictures("USB/deep/a.gcode", 1)
        self.assertFalse((self.gcodes / ".thumbs/USB/broken.gcode").exists())

    def test_paths_outside_gcodes_are_left_alone(self) -> None:
        outside = self.printer.path(f"{PRINTER_DATA}/config/a.gcode")
        outside.mkdir(parents=True)
        (outside / "plate_1.png").write_bytes(b"\x89PNG")
        self.start()
        self.changed("delete_file", "../config/a.gcode.3mf")
        self.changed("delete_dir", "..")
        self.moonraker.notify("notify_filelist_changed",
                              [{"action": "delete_dir", "item": {"root": "config", "path": "a.gcode"}}])
        # A later change is handled, so the ones before it were.
        write_3mf(self.gcodes / "a.gcode.3mf", SLICED["Foldable_carrot.gcode.3mf"])
        self.changed("create_file", "a.gcode.3mf")
        self.wait_for_pictures("a.gcode", 1)
        self.assertTrue((outside / "plate_1.png").exists())


class DriveThumbnails(ThumbnailCase):
    # The agent looks for a mounted USB drive every 30 s, 1.5 s here.
    time_scale = 0.05

    def test_a_drive_mounted_later_gets_its_pictures(self) -> None:
        self.start()
        # The first look finds no drive.
        time.sleep(2.0)
        drive = self.gcodes / "USB"
        (drive / "prints").mkdir(parents=True)
        write_3mf(drive / "prints/a.gcode.3mf", SLICED["Foldable_carrot.gcode.3mf"])
        self.printer.write("/proc/mounts", f"/dev/root / ext4 rw,relatime 0 0\n/dev/sda1 {drive} vfat rw 0 0\n")

        self.wait_for_pictures("USB/prints/a.gcode", 1)


for_each_implementation("qidi-agent", globals(), Thumbnails)
for_each_implementation("qidi-agent", globals(), DriveThumbnails)
