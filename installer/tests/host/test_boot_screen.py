from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import struct
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from installer.runtime import boot_logo, boot_screen, sudo, update_screen, vo_screen_service, vo_services
from installer.runtime.cli import resolve_runtime_paths
from installer.runtime.compatibility import load_supported_upgrade_sources
from installer.runtime.manifest import load_manifest
from installer.runtime.reporter import PlainReporter, create_reporter
from installer.runtime.uninstall import run_uninstall
from installer.tests.helpers import REPO_ROOT, build_env, moonraker_urlopen, stock_printer_data, temp_path

PAGE = 2048


def _bmp(fill: int, width: int = 480, height: int = 800) -> bytes:
    """QIDI's boot logo layout: a top-down 24-bit BMP, 480x800 unless given another size."""
    pixels = bytes([fill]) * (width * height * 3)
    header = struct.pack("<2sIIIIiiHHIIiiII", b"BM", 54 + len(pixels), 0, 54, 40, width, -height, 1, 24, 0,
                         len(pixels), 2835, 2835, 0, 0)
    return header + pixels


def _boot_image(logo: bytes | None = None, *, hashed: bool = False, kernel_logo: bytes | None = None) -> bytes:
    """A boot image of the reviewed layout: kernel, no ramdisk, and a resource image with a device tree and both
    logos, in a partition with room to spare. `hashed` gives each resource entry the SHA-1 of its data, as on the Q2,
    whose 32-byte hash fields hold two more bytes after the hash. The kernel's logo is the bootloader's unless
    given."""
    kernel = os.urandom(5000)
    logo = logo or _bmp(0x22)
    entries = [(b"rk-kernel.dtb", os.urandom(700)), (b"logo.bmp", logo), (b"logo_kernel.bmp", kernel_logo or logo)]
    blocks, data, table = 1 + len(entries), b"", b""
    for name, blob in entries:
        start = blocks + len(data) // 512
        hash_field = hashlib.sha1(blob).digest() + b"\xfc\x7f" + bytes(10) + struct.pack("<I", 20) if hashed else b""
        table += (b"ENTR" + name.ljust(256 - len(hash_field), b"\0") + hash_field
                  + struct.pack("<II", start, len(blob))).ljust(512, b"\0")
        data += blob + b"\0" * (-len(blob) % 512)
    resource = struct.pack("<4sHHBBI", b"RSCE", 0, 0, 1, 1, len(entries)).ljust(512, b"\0") + table + data

    def padded(blob):
        return blob + b"\0" * (-len(blob) % PAGE)

    header = bytearray(struct.pack("<8s10I", b"ANDROID!", len(kernel), 0x10008000, 0, 0x11000000, len(resource),
                                   0x10F00000, 0x10000100, PAGE, 0, 0).ljust(PAGE, b"\0"))
    digest = hashlib.sha1()
    for blob in (kernel, b"", resource):
        digest.update(blob)
        digest.update(struct.pack("<I", len(blob)))
    header[576:596] = digest.digest()
    image = bytes(header) + padded(kernel) + padded(resource)
    return image + b"\0" * (len(image) // 4)


class BootLogoTests(unittest.TestCase):
    def setUp(self):
        self.root = temp_path("boot-logo")
        self.environ = {boot_logo.SYSTEM_ROOT_ENV: str(self.root / "system")}
        self.device = self.root / "system" / boot_logo.DEVICE.lstrip("/")
        self.device.parent.mkdir(parents=True)
        self.original = _boot_image()
        self.device.write_bytes(self.original)
        self.paths = SimpleNamespace(printer_data_root=self.root / "printer_data")
        self.paths.printer_data_root.mkdir()
        self.output = io.StringIO()
        self.reporter = create_reporter(stream=self.output, prefer_plain=True)

    def step(self, action):
        action(self.paths, reporter=self.reporter, environ=self.environ)
        return self.device.read_bytes()

    def test_the_logo_is_replaced_in_place_and_uninstall_puts_qidis_back(self):
        written = self.step(boot_logo.install)
        self.assertNotEqual(written, self.original)
        layout = boot_logo.layout(written)  # still a boot image of the reviewed layout, with a matching id
        # Only the two logos and the header's block changed; the kernel, the device tree, and the rest did not.
        changed = [block for block in range(len(written) // 512)
                   if written[block * 512:(block + 1) * 512] != self.original[block * 512:(block + 1) * 512]]
        logo_blocks = {block for start, size in layout.logos for block in range(start // 512, -(-(start + size) // 512))}
        self.assertTrue(set(changed) - {1} <= logo_blocks, changed)
        start, size = layout.logos[0]
        self.assertTrue(written[start:start + size] == written[layout.logos[1][0]:layout.logos[1][0] + size])
        # The upright logo, turned into the portrait BMP as the framebuffer turns the screen.
        logo = update_screen.decode_png(boot_screen.BOOT_LOGO_IMAGE.read_bytes())
        bmp = written[start + 54:start + size]
        for ux, uy in ((0, 0), (400, 240), (150, 300), (799, 479)):
            stored = ((799 - ux) * 480 + uy) * 3
            self.assertEqual(bmp[stored:stored + 3], logo[uy][ux * 3:ux * 3 + 3][::-1])
        self.assertTrue(self.step(boot_logo.install) == written)  # nothing more to write
        self.assertTrue(self.step(boot_logo.uninstall) == self.original)
        self.assertFalse(boot_logo.record_path(self.paths).exists())
        self.assertFalse(any((self.paths.printer_data_root / boot_logo.BACKUP_DIR).iterdir()))

    def test_the_partition_is_read_as_root_through_the_runs_sudo_route(self):
        reads = []

        def run(command, **kwargs):
            reads.append((command, kwargs["input"]))
            return subprocess.CompletedProcess(command, 0, stdout=self.original, stderr=b"Password: ")

        partition = boot_logo.Partition(Path(boot_logo.DEVICE), password="not-a-real-password", run=run)
        for through in (None, sudo.SECOND_ACCOUNT):
            with mock.patch.object(sudo, "_through", through):
                self.assertTrue(partition.read() == self.original)
        cat = ["sudo", "-S", "-p", "", "cat", boot_logo.DEVICE]
        self.assertEqual(reads, [(cat, b"not-a-real-password\n"),
                                 (["su", "mks", "-c", "sudo -S -p '' cat " + boot_logo.DEVICE],
                                  b"not-a-real-password\nnot-a-real-password\n")])

    def test_a_boot_partition_that_isnt_the_reviewed_layout_is_left_alone(self):
        corrupt_id = bytearray(self.original)
        corrupt_id[576] ^= 0xFF
        no_logo = self.original.replace(b"logo_kernel.bmp", b"other_file.bmp")
        # Screens of other sizes than the logo is made for, whose boot logos are that size.
        for name, image in (("id", bytes(corrupt_id)), ("logos", no_logo), ("not a boot image", b"\0" * 4096),
                            ("screen size", _boot_image(_bmp(0x22, 1024, 600))),
                            ("turned 480x272", _boot_image(_bmp(0x22, 272, 480)))):
            with self.subTest(name):
                self.device.write_bytes(image)
                self.assertTrue(self.step(boot_logo.install) == image)
                self.assertIn("Kept QIDI's boot logo", self.output.getvalue())
                self.assertFalse(boot_logo.record_path(self.paths).exists())

    def test_on_a_touchscreen_of_another_size_the_partition_is_not_read(self):
        other = update_screen.Geometry(1024, 600, 4, ((16, 8), (8, 8), (0, 8)), 1024 * 4, 0)
        with mock.patch.object(update_screen, "read_geometry", return_value=other), \
                mock.patch.object(boot_logo.Partition, "read", side_effect=AssertionError("the partition was read")):
            self.assertTrue(self.step(boot_logo.install) == self.original)
            self.assertIn("1024x600", boot_logo.dry_run_line(self.environ))
        self.assertIn("Kept QIDI's boot logo", self.output.getvalue())
        self.assertIn("1024x600", self.output.getvalue())
        self.assertFalse(boot_logo.record_path(self.paths).exists())
        self.assertIn("would replace", boot_logo.dry_run_line(self.environ))

    def test_on_the_q2s_480x272_screen_the_logo_is_shrunk_as_the_install_screens_are(self):
        # Two different logos, whose headers differ too, so the written logos differ and each hash is its own.
        kernel_logo = bytearray(_bmp(0x33, 480, 272))
        kernel_logo[38:42] = struct.pack("<i", 3780)
        original = _boot_image(_bmp(0x22, 480, 272), hashed=True, kernel_logo=bytes(kernel_logo))
        self.device.write_bytes(original)
        reviewed = mock.patch.object(boot_logo, "REVIEWED_HASHED_IMAGES", {hashlib.sha256(original).hexdigest()})
        reviewed.start()
        self.addCleanup(reviewed.stop)
        small = update_screen.Geometry(480, 272, 4, ((16, 8), (8, 8), (0, 8)), 480 * 4, 0)
        writes, write = [], boot_logo.Partition.write

        def recorded(partition, data, runs):
            writes.append(runs)
            write(partition, data, runs)

        with mock.patch.object(update_screen, "read_geometry", return_value=small), \
                mock.patch.object(boot_logo.Partition, "write", recorded):
            self.assertIn("would replace", boot_logo.dry_run_line(self.environ))
            written = self.step(boot_logo.install)
        layout = boot_logo.layout(written)  # still a boot image of the reviewed layout, with its id and hashes updated
        self.assertNotEqual(written[576:596], original[576:596])
        # The resource image starts at the second page after the kernel's; its header, then one block per entry.
        resource = PAGE + -(-5000 // PAGE) * PAGE
        dtb_entry, entries = resource // 512 + 1, [resource // 512 + 2, resource // 512 + 3]
        self.assertEqual([entry // 512 for entry in layout.hashed], entries)
        for (start, size), entry in zip(layout.logos, layout.hashed):
            self.assertEqual(written[entry + 224:entry + 244], hashlib.sha1(written[start:start + size]).digest())
            self.assertEqual(written[entry + 244:entry + 260], original[entry + 244:entry + 260])
        # Only the two logos, their entries, and the header's block changed; the kernel, the resource header, the
        # device tree and its entry, and the rest did not.
        changed = [block for block in range(len(written) // 512)
                   if written[block * 512:(block + 1) * 512] != original[block * 512:(block + 1) * 512]]
        logo_blocks = {block for start, size in layout.logos
                       for block in range(start // 512, -(-(start + size) // 512))}
        self.assertTrue({1, *entries} <= set(changed))
        self.assertTrue(set(changed) - {1, *entries} <= logo_blocks, changed)
        self.assertNotIn(dtb_entry, changed)
        self.assertNotIn(resource // 512, changed)
        # Written logos first, then their entries, then the id; uninstall writes QIDI's back in the same order.
        self.assertEqual(len(writes), 1)
        self.assertTrue(all(first in logo_blocks for first, _ in writes[0][:-2]), writes)
        self.assertEqual(writes[0][-2:], [(entries[0], 2), (1, 1)])
        self.assertNotEqual(written[entries[0] * 512 + 224:entries[0] * 512 + 244],
                            written[entries[1] * 512 + 224:entries[1] * 512 + 244])
        # Both logos hold the 800x480 logo shrunk to 450x270 at (15, 1), in the margins its top-left colour, in
        # QIDI's header, top-down rows, and BGR order.
        logo = update_screen.decode_png(boot_screen.BOOT_LOGO_IMAGE.read_bytes())
        shown = update_screen._scaled_rows([[int.from_bytes(row[i:i + 3], "big") for i in range(0, len(row), 3)]
                                            for row in logo])
        expected = b"".join(key.to_bytes(3, "little") for row in shown for key in row)
        for start, size in layout.logos:
            self.assertEqual(written[start:start + 54], original[start:start + 54])
            self.assertTrue(written[start + 54:start + size] == expected, "the logo is the shrunk picture")
        start = layout.logos[0][0] + 54
        self.assertEqual(written[start:start + 3], bytes(logo[0][0:3])[::-1])
        self.assertEqual(written[start + (271 * 480 + 479) * 3:start + (271 * 480 + 480) * 3],
                         bytes(logo[0][0:3])[::-1])
        # Panel (15, 1) is the logo's first shrunk pixel: 9/16 of source pixel 0 and 7/16 of pixel 1 each way.
        weights = {(0, 0): 81, (1, 0): 63, (0, 1): 63, (1, 1): 49}
        first = bytes((sum(w * logo[y][x * 3 + c] for (x, y), w in weights.items()) + 128) // 256 for c in range(3))
        self.assertEqual(written[start + (480 + 15) * 3:start + (480 + 16) * 3], first[::-1])
        self.assertTrue(self.step(boot_logo.install) == written)  # nothing more to write
        with mock.patch.object(boot_logo.Partition, "write", recorded):
            self.assertTrue(self.step(boot_logo.uninstall) == original)
        self.assertEqual(len(writes), 2)
        self.assertTrue(all(first in logo_blocks for first, _ in writes[1][:-2]), writes)
        self.assertEqual(writes[1][-2:], [(entries[0], 2), (1, 1)])
        self.assertFalse(boot_logo.record_path(self.paths).exists())
        self.assertFalse(any((self.paths.printer_data_root / boot_logo.BACKUP_DIR).iterdir()))

    def test_a_logo_entry_whose_hash_isnt_of_the_reviewed_layout_is_left_alone(self):
        original = _boot_image(_bmp(0x22, 480, 272), hashed=True)
        entry = boot_logo.layout(original).hashed[0]
        self.assertEqual(boot_logo.layout(_boot_image()).hashed, (None, None))
        for name, at, value in (("wrong hash", entry + 224, b"\0" * 20), ("hash size", entry + 256, b"\x10"),
                                ("longer hash", entry + 256, b"\x20")):
            with self.subTest(name):
                image = bytearray(original)
                image[at:at + len(value)] = value
                _, kernel, _, _, _, second = struct.unpack_from("<8sIIIII", image, 0)
                resource = PAGE + -(-kernel // PAGE) * PAGE
                parts = [(PAGE, kernel), (resource, 0), (resource, second)]
                image[576:596] = boot_logo._image_id(bytes(image), parts)  # the id matches: the hash is refused
                with self.assertRaisesRegex(boot_logo.BootLogoError, "hash"):
                    boot_logo.patched(bytes(image), boot_logo._logo_rows())

    def test_uninstall_finds_the_backup_the_rename_moved(self):
        # Releases 26.11.22.3 to 26.11.23.1 moved the backup folder to its vo_ name and left the record naming the old.
        self.step(boot_logo.install)
        record_file = boot_logo.record_path(self.paths)
        record = json.loads(record_file.read_text(encoding="utf-8"))
        record["backup"] = record["backup"].replace(boot_logo.BACKUP_DIR, "tltg_optimized_system_backups")
        record_file.write_text(json.dumps(record), encoding="utf-8")
        self.assertTrue(self.step(boot_logo.uninstall) == self.original)
        self.assertFalse(record_file.exists())
        self.assertFalse(any((self.paths.printer_data_root / boot_logo.BACKUP_DIR).iterdir()))

    def test_uninstall_leaves_a_partition_changed_since_valve_oil_wrote_it(self):
        self.step(boot_logo.install)
        replaced = _boot_image()
        self.device.write_bytes(replaced)
        self.assertTrue(self.step(boot_logo.uninstall) == replaced)
        self.assertIn("left as it is", self.output.getvalue())
        # QIDI's partition stays saved, and the record that names it, since the partition isn't QIDI's.
        record = json.loads(boot_logo.record_path(self.paths).read_text(encoding="utf-8"))
        self.assertTrue(Path(record["backup"]).read_bytes() == self.original)
        self.assertIn(record["backup"], self.output.getvalue())

    def failing_writes(self, failures):
        """Partition.write whose first `failures` calls fail, the first after writing its first run."""
        calls, write = [], boot_logo.Partition.write

        def failing(partition, data, runs):
            calls.append(runs)
            if len(calls) <= failures:
                write(partition, data, runs[:1] if len(calls) == 1 else [])
                raise OSError("dd was cut short")
            write(partition, data, runs)

        return mock.patch.object(boot_logo.Partition, "write", failing)

    def misread(self, *wrong):
        """Partition.read whose calls numbered in `wrong`, from 1, return other bytes than the partition holds."""
        calls, read = [], boot_logo.Partition.read

        def reading(partition):
            calls.append(True)
            data = read(partition)
            return data[:-1] + bytes([data[-1] ^ 1]) if len(calls) in wrong else data

        return mock.patch.object(boot_logo.Partition, "read", reading)

    def test_a_write_cut_short_is_put_back_and_verified(self):
        events, write, save, save_text = [], boot_logo.Partition.write, boot_logo.atomic_write_bytes, \
            boot_logo.atomic_write_text

        def recorded_write(partition, data, runs):
            record = json.loads(boot_logo.record_path(self.paths).read_text(encoding="utf-8"))
            events.append(("write", record.get("pending")))
            write(partition, data, runs)

        def recorded_save(path, data, **kwargs):
            events.append(("save", Path(path).name))
            (save if isinstance(data, bytes) else save_text)(path, data, **kwargs)

        with mock.patch.object(boot_logo.Partition, "write", recorded_write), \
                mock.patch.object(boot_logo, "atomic_write_bytes", recorded_save), \
                mock.patch.object(boot_logo, "atomic_write_text", recorded_save):
            written = self.step(boot_logo.install)
        # QIDI's partition is saved, synced, before the record says a write is pending, and that before the write.
        backup = boot_logo._backup_path(self.paths, hashlib.sha256(self.original).hexdigest()).name
        self.assertEqual(events, [("save", backup), ("save", boot_logo.RECORD), ("write", True),
                                  ("save", boot_logo.RECORD)])
        self.assertNotIn("pending", json.loads(boot_logo.record_path(self.paths).read_text(encoding="utf-8")))
        self.assertTrue(self.step(boot_logo.uninstall) == self.original)

        with self.failing_writes(1):
            self.assertTrue(self.step(boot_logo.install) == self.original)
        self.assertIn("put back and verified", self.output.getvalue())
        self.assertFalse(boot_logo.record_path(self.paths).exists())
        # A first install put back forgets its saved copy.
        self.assertFalse(any((self.paths.printer_data_root / boot_logo.BACKUP_DIR).iterdir()))
        # So does one that wrote but read back wrong (reads: before, after the write, after the write back).
        with self.misread(2):
            self.assertTrue(self.step(boot_logo.install) == self.original)
        self.assertEqual(self.output.getvalue().count("put back and verified"), 2)
        self.assertFalse(boot_logo.record_path(self.paths).exists())
        self.assertFalse(any((self.paths.printer_data_root / boot_logo.BACKUP_DIR).iterdir()))
        # The same over Valve Oil's own logo: the uninstall's write is undone, and the record stays as it was.
        self.assertTrue(self.step(boot_logo.install) == written)
        record = boot_logo.record_path(self.paths).read_text(encoding="utf-8")
        with self.failing_writes(1):
            self.assertTrue(self.step(boot_logo.uninstall) == written)
        self.assertEqual(boot_logo.record_path(self.paths).read_text(encoding="utf-8"), record)
        self.assertTrue(Path(json.loads(record)["backup"]).read_bytes() == self.original)

    def test_uninstall_keeps_the_record_and_saved_copy_without_the_partition(self):
        self.step(boot_logo.install)
        record = boot_logo._load_record(self.paths)
        self.device.unlink()
        boot_logo.uninstall(self.paths, reporter=self.reporter, environ=self.environ)
        self.assertEqual(boot_logo._load_record(self.paths), record)
        self.assertTrue(Path(record["backup"]).read_bytes() == self.original)

    def test_a_write_neither_finished_nor_undone_is_put_back_by_the_next_run(self):
        with self.failing_writes(2):
            half = self.step(boot_logo.install)
        self.assertFalse(half == self.original)
        self.assertIn("could not be put back and verified", self.output.getvalue())
        self.assertIn("WARNING: The boot partition may be partly written. Run the installer again: it puts QIDI's "
                      "partition back from", self.output.getvalue())
        self.assertTrue(boot_logo._load_record(self.paths)["pending"])
        self.assertEqual(boot_logo.plan(boot_logo.Partition(self.device, password=None, fake=True), self.paths),
                         "recover")
        # A recovery that doesn't read back as QIDI's stays pending (reads: before, after the write back).
        with self.misread(2):
            self.step(boot_logo.install)
        self.assertIn("didn't read back as written", self.output.getvalue())
        self.assertTrue(boot_logo._load_record(self.paths)["pending"])
        # The next install puts QIDI's partition back from its saved copy, then writes the logo.
        written = self.step(boot_logo.install)
        self.assertTrue(written == boot_logo.patched(self.original, boot_logo._logo_rows()))
        self.assertIn("Putting back QIDI's boot partition", self.output.getvalue())
        self.assertNotIn("pending", boot_logo._load_record(self.paths))
        # An uninstall whose write back reads back wrong stays pending, and the next uninstall finishes.
        with self.misread(2, 3):  # reads: before, after the write, after the write back
            self.assertTrue(self.step(boot_logo.uninstall) == written)
        self.assertIn("could not be put back and verified", self.output.getvalue())
        self.assertIn("Run the uninstall again: it puts QIDI's partition back from", self.output.getvalue())
        self.assertTrue(boot_logo._load_record(self.paths)["pending"])
        self.assertTrue(self.step(boot_logo.uninstall) == self.original)
        self.assertFalse(boot_logo.record_path(self.paths).exists())
        # Uninstall puts back an install left partly written.
        with self.failing_writes(2):
            self.step(boot_logo.install)
        self.assertTrue(self.step(boot_logo.uninstall) == self.original)
        self.assertFalse(boot_logo.record_path(self.paths).exists())
        self.assertFalse(any((self.paths.printer_data_root / boot_logo.BACKUP_DIR).iterdir()))

    def test_a_pending_record_over_a_whole_image_is_only_corrected(self):
        written = self.step(boot_logo.install)
        record = boot_logo._load_record(self.paths)
        for partition in (written, self.original):
            with self.subTest(whole="written" if partition is written else "original"):
                self.device.write_bytes(partition)
                boot_logo.record_path(self.paths).write_text(json.dumps({**record, "pending": True}), encoding="utf-8")
                with mock.patch.object(boot_logo.Partition, "write", side_effect=AssertionError("rewritten")) \
                        if partition is written else contextlib.nullcontext():
                    self.assertTrue(self.step(boot_logo.install) == written)
                self.assertEqual(boot_logo._load_record(self.paths), record)
        # Without its saved copy, a partly written partition is left alone, naming where the copy should be.
        Path(record["backup"]).unlink()
        boot_logo.record_path(self.paths).write_text(json.dumps({**record, "pending": True}), encoding="utf-8")
        half = written[:len(written) // 2] + self.original[len(written) // 2:]
        self.device.write_bytes(half)
        for action in (boot_logo.install, boot_logo.uninstall):
            self.assertTrue(self.step(action) == half)
        self.assertIn(f"its saved copy, {record['backup']}, is missing", self.output.getvalue())
        self.assertIn(f"delete {boot_logo.record_path(self.paths)}", self.output.getvalue())
        self.assertNotIn("again: it puts", self.output.getvalue())
        self.assertTrue(boot_logo._load_record(self.paths)["pending"])
        # Nor is it put back from a saved copy that doesn't match its record.
        Path(record["backup"]).write_bytes(bytes(len(self.original)))
        for action in (boot_logo.install, boot_logo.uninstall):
            self.assertTrue(self.step(action) == half)
        self.assertIn("doesn't match its record", self.output.getvalue())

    def test_uninstall_leaves_a_partition_alone_when_its_saved_copy_doesnt_match(self):
        written = self.step(boot_logo.install)
        backup = Path(boot_logo._load_record(self.paths)["backup"])
        backup.write_bytes(bytes(len(self.original)))
        self.assertTrue(self.step(boot_logo.uninstall) == written)
        self.assertIn("doesn't match its record", self.output.getvalue())

    def test_recovery_writes_the_logos_then_their_entries_then_the_id(self):
        original = _boot_image(_bmp(0x22, 480, 272), hashed=True)
        self.device.write_bytes(original)
        with mock.patch.object(boot_logo, "REVIEWED_HASHED_IMAGES", {hashlib.sha256(original).hexdigest()}):
            written = self.step(boot_logo.install)
        layout = boot_logo.layout(written)
        record = boot_logo._load_record(self.paths)
        boot_logo.record_path(self.paths).write_text(json.dumps({**record, "pending": True}), encoding="utf-8")
        start, size = layout.logos[1]
        self.device.write_bytes(written[:start + size - 1] + b"\x01" + written[start + size:])  # all but one byte
        writes, write = [], boot_logo.Partition.write

        def recorded(partition, data, runs):
            writes.append(runs)
            write(partition, data, runs)

        with mock.patch.object(boot_logo.Partition, "write", recorded):
            self.assertTrue(self.step(boot_logo.uninstall) == original)
        logo_blocks = {block for start, size in layout.logos
                       for block in range(start // 512, -(-(start + size) // 512))}
        self.assertTrue(all(first in logo_blocks for first, _ in writes[0][:-2]), writes)
        self.assertEqual(writes[0][-2:], [(layout.hashed[0] // 512, 2), (1, 1)])

    def test_a_malformed_record_is_taken_for_none(self):
        boot_logo.record_path(self.paths).write_text(json.dumps(
            {"original": "0" * 64, "written": "1" * 64, "backup": 3, "pending": True}), encoding="utf-8")
        self.assertTrue(self.step(boot_logo.install) == boot_logo.patched(self.original, boot_logo._logo_rows()))
        self.assertTrue(self.step(boot_logo.uninstall) == self.original)

    def test_a_second_uninstall_puts_back_what_the_first_left_partly_written(self):
        manifest = load_manifest(REPO_ROOT / "installer/package.yaml")
        printer_data = stock_printer_data(manifest, "01.01.06.03")
        paths = resolve_runtime_paths(bundle_root=REPO_ROOT, environ=build_env(
            printer_data, moonraker_url="http://moonraker.invalid/printer/objects/query?print_stats"))
        self.paths.printer_data_root = paths.printer_data_root
        written = self.step(boot_logo.install)
        compatibility = load_supported_upgrade_sources(REPO_ROOT / "installer/supported_upgrade_sources.yaml")
        output = io.StringIO()

        def uninstall():
            run_uninstall(paths, manifest, compatibility, PlainReporter(output), input_stream=io.StringIO("Y\n"),
                          environ=self.environ, urlopen=moonraker_urlopen())
            return self.device.read_bytes()

        with self.failing_writes(2):
            half = uninstall()
        self.assertFalse(half == written or half == self.original)
        self.assertTrue(boot_logo._load_record(paths)["pending"])
        self.assertIn("Run the uninstall again", output.getvalue())
        self.assertTrue(uninstall() == self.original)
        self.assertFalse(boot_logo.record_path(paths).exists())

    def test_a_write_that_times_out_is_left_pending_for_the_next_run(self):
        calls, write = [], boot_logo.Partition.write

        def timing_out(partition, data, runs):
            calls.append(runs)
            write(partition, data, runs[:1])
            raise subprocess.TimeoutExpired(["dd"], 120)

        with mock.patch.object(boot_logo.Partition, "write", timing_out):
            self.step(boot_logo.install)
        self.assertEqual(len(calls), 1, "a write back could race the dd that timed out")
        self.assertIn("didn't finish in time", self.output.getvalue())
        self.assertIn("wait a minute before running it again", self.output.getvalue())
        self.assertTrue(boot_logo._load_record(self.paths)["pending"])
        self.assertTrue(self.step(boot_logo.install) == boot_logo.patched(self.original, boot_logo._logo_rows()))
        self.assertTrue(self.step(boot_logo.uninstall) == self.original)
        # A recovery that times out leaves the record pending with the same advice.
        with self.failing_writes(2):
            self.step(boot_logo.install)
        with mock.patch.object(boot_logo.Partition, "write", side_effect=subprocess.TimeoutExpired(["dd"], 120)):
            self.step(boot_logo.install)
        self.assertEqual(self.output.getvalue().count("wait a minute before running it again"), 2)
        self.assertTrue(boot_logo._load_record(self.paths)["pending"])

    def test_a_boot_image_with_hashed_logos_is_written_only_when_reviewed_or_valve_oils(self):
        original = _boot_image(_bmp(0x22, 480, 272), hashed=True)
        self.device.write_bytes(original)
        self.assertTrue(self.step(boot_logo.install) == original)
        self.assertIn("isn't one Valve Oil has checked", self.output.getvalue())
        self.assertFalse(boot_logo.record_path(self.paths).exists())
        self.assertIn("a boot image Valve Oil has checked", boot_logo.dry_run_line(self.environ))
        with mock.patch.object(boot_logo, "REVIEWED_HASHED_IMAGES", {hashlib.sha256(original).hexdigest()}):
            written = self.step(boot_logo.install)
        self.assertFalse(written == original)
        # An update with another logo writes over Valve Oil's own image, which isn't a reviewed stock image.
        rows = [bytes(len(row)) for row in boot_logo._logo_rows()]
        with mock.patch.object(boot_logo, "_logo_rows", return_value=rows):
            updated = self.step(boot_logo.install)
        self.assertTrue(updated == boot_logo.patched(original, rows))
        self.assertTrue(self.step(boot_logo.uninstall) == original)

    def test_a_record_from_an_earlier_release_loads_as_it_did(self):
        written = self.step(boot_logo.install)
        record = boot_logo._load_record(self.paths)
        self.assertEqual(set(record), {"original", "backup", "written"})
        self.assertFalse(boot_logo._report_unfinished(self.paths, self.reporter, "installer"))
        self.assertTrue(self.step(boot_logo.install) == written)


class BootAnimationTests(unittest.TestCase):
    def setUp(self):
        self.globals = {}
        exec(compile(boot_screen.player_source(), "vo_boot_animation.py", "exec"), self.globals)
        self.player = SimpleNamespace(**self.globals)
        self.animation = self.player.decode(__import__("base64").b64decode(self.player.ANIMATION))

    def framebuffer(self, name, *, sliced=True, size=(480, 800)):
        """A 32-bit framebuffer in a file, portrait as on the printers unless given another size, drawn by slicing or
        pixel by pixel."""
        width, height = size
        path = temp_path("boot-animation") / name
        path.write_bytes(bytes(width * height * 4))
        screen = self.player.Screen.__new__(self.player.Screen)
        screen.fd = os.open(path, os.O_RDWR)
        screen.width, screen.height, screen.pixel_bytes = width, height, 4
        screen.channels = ((16, 8), (8, 8), (0, 8))
        screen.stride, screen.start, screen.pixels = width * 4, 0, {}
        screen.turned = height > width
        screen.upright = (height, width) if screen.turned else (width, height)
        screen.bytes_at = (2, 1, 0) if sliced else None
        self.addCleanup(os.close, screen.fd)
        return screen, path

    def test_the_animation_plays_and_ends_on_the_boot_logo(self):
        _, width, height, frames = self.animation
        self.assertEqual((width, height), update_screen.IMAGE_SIZE)
        logo = update_screen.decode_png(boot_screen.BOOT_LOGO_IMAGE.read_bytes())
        self.assertTrue(frames[0][0][4] == b"".join(logo), "the animation starts on the boot logo")
        played, played_path = self.framebuffer("played")
        drawn = []
        original = played.draw
        played.draw = lambda *args: drawn.append(args[:4]) or original(*args)
        ticks = iter(range(len(frames) * 2 + 7))
        self.player.play(self.animation, played, stop=lambda: next(ticks) >= len(frames) * 2 + 5,
                         clock=lambda: 0.0, sleep=lambda seconds: None)
        self.assertGreater(len(drawn), len(frames) * 2)  # it looped
        still, still_path = self.framebuffer("still", sliced=False)
        still.draw(0, 0, width, height, frames[0][0][4])
        self.assertTrue(played_path.read_bytes() == still_path.read_bytes())

        # QIDI's app first shows its logo alone on a plain background, drawn in two bands some time apart, and may draw
        # while a frame is being drawn: the animation draws over the whole logo screen and plays on. When the app then
        # draws its home screen, the animation stops and leaves the app's screen as the app drew it.
        app, app_path = self.framebuffer("app")
        size = 480 * 800 * 4
        splash = bytearray(b"\x14\x14\x14\x00" * 480 * 800)
        for line in range(200, 600):  # the logo, in the middle of the upright screen turned onto this framebuffer
            splash[line * 480 * 4 + 160 * 4:line * 480 * 4 + 320 * 4] = b"\xff\x80\x40\x00" * 160
        home = b"\x11" * size
        now, writes, app_drew = [0.0], [0], []
        write = app._write

        def player_writes(data, offset):
            writes[0] += 1
            if writes[0] == 2000:  # in the middle of a frame
                os.pwrite(app.fd, bytes(splash[size // 2:]), size // 2)
                app_drew.append("half of the logo screen")
            elif writes[0] == 6000:
                os.pwrite(app.fd, home, 0)
                app_drew.append("the home screen")
            write(data, offset)

        def sleep(seconds):
            if app_drew == ["half of the logo screen"]:
                os.pwrite(app.fd, bytes(splash[:size // 2]), 0)
                app_drew.append("the logo screen")
            now[0] += seconds

        app._write = player_writes
        self.assertTrue(self.player.play(self.animation, app, stop=lambda: False, clock=lambda: now[0], sleep=sleep))
        self.assertEqual(app_drew, ["half of the logo screen", "the logo screen", "the home screen"])
        self.assertTrue(app_path.read_bytes() == home, "the home screen is left as the app drew it")

    def test_nothing_is_drawn_on_a_screen_of_another_size(self):
        screen, path = self.framebuffer("other", size=(1024, 600))
        with self.assertRaises(ValueError):  # main logs it and ends
            self.player.play(self.animation, screen, stop=lambda: False, clock=lambda: 0.0, sleep=lambda seconds: None)
        self.assertTrue(path.read_bytes() == bytes(1024 * 600 * 4))

    def test_on_the_q2s_480x272_screen_the_animation_plays_shrunk_as_the_install_screens_are(self):
        noise = os.urandom(48 * 32 * 3)
        self.assertEqual(self.player.shrink(noise, 48, 32), update_screen.shrink(noise, 48, 32))
        fps, width, height, frames = self.animation
        small = self.player.scaled(self.animation)
        self.assertEqual(small[:3], (fps, 480, 272))
        logo = update_screen.decode_png(boot_screen.BOOT_LOGO_IMAGE.read_bytes())
        shown = update_screen._scaled_rows([[int.from_bytes(row[i:i + 3], "big") for i in range(0, len(row), 3)]
                                            for row in logo])
        first = b"".join(key.to_bytes(3, "big") for row in shown for key in row)
        self.assertTrue(small[3][0] == [(0, 0, 480, 272, first)], "the first frame")

        # Every frame, also after the loop goes back to frame 1, shows what shrinking the whole frame shows.
        def whole(rgb):
            return self.player.scaled((fps, width, height, [[(0, 0, width, height, bytes(rgb))]]))[3][0][0][4]

        def paint(canvas, canvas_width, rectangles):
            for x, y, w, h, rgb in rectangles:
                for row in range(h):
                    at = ((y + row) * canvas_width + x) * 3
                    canvas[at:at + w * 3] = rgb[row * w * 3:(row + 1) * w * 3]

        full, shrunk = bytearray(frames[0][0][4]), bytearray(first)
        for index in [*range(1, len(frames)), *range(1, len(frames))]:
            paint(full, width, frames[index])
            paint(shrunk, 480, small[3][index])
            if frames[index]:
                self.assertTrue(shrunk == whole(full), f"frame {index}")

        # Played on the Q2's framebuffer, it ends on the shrunk boot logo when the VO screen starts.
        root = temp_path("boot-animation-q2")
        screen, path = self.framebuffer("q2", size=(480, 272))
        log = root / "boot.log"
        calls = []
        self.globals.update(PRINTER_DATA=str(root), LOG=str(log), open_screen=lambda: screen,
                            app_running=lambda: (calls.append(True), None if len(calls) < 12 else "vo_screen")[1])
        screen.close = lambda: None
        self.assertEqual(self.player.main(), 0)
        self.globals["_log"].close()
        self.assertIn("playing on a 480x272 framebuffer", log.read_text())
        self.assertIn("ended: the VO screen started", log.read_text())
        still, still_path = self.framebuffer("q2-logo", sliced=False, size=(480, 272))
        still.draw(0, 0, 480, 272, first)
        self.assertTrue(path.read_bytes() == still_path.read_bytes(), "the shrunk boot logo is left on the screen")

    def test_nothing_is_drawn_while_a_firmware_update_or_an_install_holds_the_screen(self):
        root = temp_path("boot-animation-owned")
        boot_id = root / "boot_id"
        boot_id.write_text("this-boot\n")
        drew = []
        self.globals.update(PRINTER_DATA=str(root), BOOT_ID=str(boot_id), app_running=lambda: False,
                            Screen=lambda: drew.append(True))
        contents = {self.player.FIRMWARE_UPDATE: "{}", self.player.INSTALL_SCREEN: "4242\nthis-boot\n"}
        self.assertEqual(sorted(contents), sorted(self.player.SCREEN_OWNERS))
        for owner, content in contents.items():
            with self.subTest(owner=owner):
                (root / owner).write_text(content)
                self.assertEqual(self.player.main(), 0)
                self.assertTrue((root / owner).exists())
                (root / owner).unlink()
        self.assertEqual(drew, [])

    def test_an_install_marker_from_an_earlier_boot_doesnt_hold_the_screen(self):
        # The USB installer restarts the printer while it holds the screen, so its marker outlives that boot. Kept, it
        # stopped the animation, and with it the only program to take the display off the bootloader's logo (#604).
        root = temp_path("boot-animation-stale")
        boot_id = root / "boot_id"
        boot_id.write_text("this-boot\n")
        log = root / "boot.log"
        self.globals.update(PRINTER_DATA=str(root), BOOT_ID=str(boot_id), LOG=str(log))
        marker = root / self.player.INSTALL_SCREEN
        for content in ("4242\nan-earlier-boot\n", "4242\n"):  # the second, as releases before the boot id wrote it
            with self.subTest(content=content):
                marker.write_text(content)
                self.globals["_log"] = log.open("w", encoding="utf-8")
                self.assertFalse(self.player.screen_owned())
                self.assertFalse(marker.exists())
                self.globals["_log"].close()
                self.assertIn("removed an install's screen marker from an earlier boot", log.read_text())
        # Which boot wrote it can't be told without a boot id: the install may be running, so it holds the screen.
        marker.write_text("4242\nthis-boot\n")
        boot_id.unlink()
        self.assertTrue(self.player.screen_owned())
        self.assertTrue(marker.exists())

    def test_the_animation_hands_the_screen_to_either_touchscreen_app(self):
        # QIDI's app is known by its process name, and the VO screen by the unit its services program runs in, since
        # every Valve Oil service shares the program's name.
        proc = temp_path("boot-animation-proc")
        (proc / "1").mkdir()
        (proc / "1/comm").write_bytes(b"systemd\n")
        self.assertIsNone(self.player.app_running(str(proc)))
        (proc / "40").mkdir()
        (proc / "40/comm").write_bytes(b"python3\n")
        self.assertIsNone(self.player.app_running(str(proc)))
        self.assertIn(f"ExecStart={vo_services.command('screen')}\n", vo_screen_service.UNIT_CONTENT)
        self.assertEqual(Path(vo_services.PROGRAM_FILE).name.encode(), self.player.VO_SERVICES_APP)
        (proc / "40/comm").write_bytes(b"vo-services\n")
        (proc / "40/cgroup").write_bytes(b"1:name=systemd:/system.slice/vo-status.service\n")
        self.assertIsNone(self.player.app_running(str(proc)), "another Valve Oil service")
        (proc / "40/cgroup").write_bytes(b"0::/system.slice/vo-screen.service\n")
        self.assertEqual(self.player.app_running(str(proc)), "vo_screen")
        (proc / "40/comm").write_bytes(b"qidiclient\n")
        self.assertEqual(self.player.app_running(str(proc)), "qidi")
        # The VO screen draws whole screens of its own: once its process runs, the animation ends with the boot logo
        # in place, without waiting for it to draw. Nothing plays when it already runs.
        root = temp_path("boot-animation-vo-screen")
        screen, path = self.framebuffer("vo-screen")
        log = root / "boot.log"
        calls = []
        self.globals.update(PRINTER_DATA=str(root), LOG=str(log), open_screen=lambda: screen,
                            app_running=lambda: (calls.append(True), None if len(calls) == 1 else "vo_screen")[1])
        screen.close = lambda: None
        self.assertEqual(self.player.main(), 0)
        logo, logo_path = self.framebuffer("logo", sliced=False)
        _, width, height, frames = self.animation
        logo.draw(0, 0, width, height, frames[0][0][4])
        self.assertTrue(path.read_bytes() == logo_path.read_bytes(), "the boot logo is left on the screen")
        self.globals["_log"].close()
        self.assertIn("ended: the VO screen started", log.read_text())
        self.globals.update(app_running=lambda: "vo_screen")
        self.assertEqual(self.player.main(), 0)
        self.globals["_log"].close()
        self.assertIn("not played: the touchscreen app runs", log.read_text())

    def test_the_player_waits_for_the_framebuffer_to_become_its_own(self):
        now, opened = [0.0], []

        def screen():
            if now[0] < 2:
                raise PermissionError("[Errno 13] Permission denied: '/dev/fb0'")
            opened.append(now[0])
            return "screen"

        def sleep(seconds):
            now[0] += seconds

        self.globals.update(Screen=screen)
        self.assertEqual(self.player.open_screen(sleep=sleep, clock=lambda: now[0]), "screen")
        self.assertEqual(len(opened), 1)
        now[0] = 0.0
        self.globals.update(FRAMEBUFFER_WAIT_SECONDS=1)
        with self.assertRaises(PermissionError):
            self.player.open_screen(sleep=sleep, clock=lambda: now[0])


if __name__ == "__main__":
    unittest.main()
