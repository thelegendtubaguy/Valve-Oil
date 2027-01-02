from __future__ import annotations

import contextlib
import errno
import io
import itertools
import json
import signal
import subprocess
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from installer.runtime import board_images, mainboard_firmware, safety, thr_firmware
from installer.runtime.auto_update import LOCK_HELD_ENV
from installer.runtime.cli import main
from installer.runtime.safety import THR_RECOVERY_MARKER, ensure_no_recovery_sentinel
from installer.runtime.errors import InstallerError
from installer.system import vo_thr_catch
from installer.tests.firmware import harness
from installer.tests.helpers import REPO_ROOT, build_env
from scripts import flash_thr_firmware as protocol
from scripts.build_box_firmware import board_spec
from scripts.build_mcu_firmware import patch_mcu

OPEN_IMAGE = thr_firmware.thr_image(REPO_ROOT, json.loads((REPO_ROOT / 'firmware/thr-02.02.01.08.json').read_text()))

PUT_BACK = thr_firmware._put_back(thr_firmware.THR)


def superseded_index(version):
    """The place of the earlier image `version` in the Max 4 manifest's `superseded`."""
    manifest = json.loads((REPO_ROOT / 'firmware/thr-02.02.01.08.json').read_text())
    return [entry['version'] for entry in manifest['thr']['superseded']].index(version)


PATCHED = superseded_index('02.02.01.08-valve-oil.2')  # the last image made by patching QIDI's
FIRST_FIX = superseded_index('02.02.01.08')  # reports QIDI's own version


class Printer(harness.Host):
    """A printer whose THR answers the THR tool, behind Moonraker.

    failure: "unknown-app" or "unknown-boot" (the first read finds an image or bootloader nothing admits), "transfer",
    "interrupt", "fell-back", "end-unconfirmed", or "end-unconfirmed-stock" (how the write ends), "readback" (the write
    reports success and the board still holds QIDI's image), or "restore" (Klipper won't start again), or "no-answer" (the THR answers no read).
    "silent" (the write is whole and the THR never answers again until its next power-on).
    rescue: how the tool's rescue of an unfinished write ends: "patched" (it finishes the write), "stock" (the board
    runs QIDI's image), or "fail".
    manifest: the board's, a THR's or the Smart 5 mainboard's.
    timer: whether the automatic-update timer is installed.
    superseded: the index of the manifest's earlier build the board runs, if any.
    """

    def __init__(self, manifest, stock, boot, *, patched=False, superseded=None, failure=None, timer=True,
                 rescue="patched", gcc=True):
        states = {service: 'active' for service in protocol.SERVICES if timer or not service.endswith('.timer')}
        states['qidi-client.service'] = 'inactive'
        super().__init__(states, fail_start='klipper.service' if failure == 'restore' else None, gcc=gcc)
        self.manifest = manifest
        self.stock, self.boot = stock, boot
        self.spec = board_spec(manifest)
        self.object = 'mcu THR' if 'thr' in manifest else 'mcu'
        self.image = (OPEN_IMAGE if patched else stock if superseded is None
                      else harness.earlier_thr_image(stock, manifest['thr'], superseded))
        self.transfer_backups = []
        self.failure = failure
        self.transfers = 0
        self.rescues = []
        self.rescue = rescue
        self.on_transfer = None
        self.snapshots = 0
        self.state = 'standby'
        self.idle_state = 'Ready'
        self.restarting_queries = 0
        # Klipper's state: "ready", stopped in "error" or "shutdown" with stopped_message, or "startup".
        self.klipper = 'ready'
        self.connected = False  # whether a Klipper that isn't ready had connected to the THR
        self.stopped_message = "mcu 'THR': Unable to connect\nOnce the underlying issue is corrected, use the"
        self.targets = {'extruder': 0, 'heater_bed': 0, 'heater_generic chamber': 0, 'heater_generic extra': 0}

    def version(self):
        thr = self.spec
        versions = {thr['patched_sha256']: thr['patched_version'],
                    **{entry['sha256']: entry['version'] for entry in thr.get('superseded', ())}}
        return versions.get(protocol.digest(self.image), thr['stock_version'])

    def urlopen(self, url, *args, **kwargs):
        if self.restarting_queries:
            self.restarting_queries -= 1
            raise OSError('Klippy not connected')
        if url.endswith('/printer/info'):
            message = self.stopped_message if self.klipper in ('error', 'shutdown') else ''
            info = {'state': self.klipper, 'state_message': message, 'process_id': 1234}
            return io.BytesIO(json.dumps({'result': info}).encode())
        if self.klipper != 'ready':
            # A Klipper that isn't ready has no printer objects to report, or the THR's when it had connected to it.
            thr = {self.object: {'mcu_version': self.version()}} if self.connected else {}
            return io.BytesIO(json.dumps({'result': {'status': {'webhooks': {'state': self.klipper}, **thr}}}).encode())
        status = {'print_stats': {'state': self.state}, 'webhooks': {'state': 'ready'},
                  'idle_timeout': {'state': self.idle_state}, 'heaters': {'available_heaters': list(self.targets)}}
        status.update({name: {'target': value} for name, value in self.targets.items()})
        status[self.object] = {'mcu_version': self.version()}
        return io.BytesIO(json.dumps({'result': {'status': status}}).encode())

    def tool(self, command, **kwargs):
        def result(code=0):
            return subprocess.CompletedProcess(command, code, stdout='', stderr='')

        assert command[1].endswith('/scripts/flash_thr_firmware.py'), command
        if command[2] == 'snapshot':
            self.snapshots += 1
            if self.failure == 'no-answer' or self.failure == 'silent' and self.transfers:
                return result(1)
            destination = Path(command[command.index('--output-dir') + 1])
            destination.mkdir()
            image, boot = self.image, self.boot
            if self.failure == 'unknown-app' and self.snapshots == 1:
                image = image[:-1] + bytes([image[-1] ^ 1])
            if self.failure == 'unknown-boot' and self.snapshots == 1:
                boot = boot[:-1] + bytes([boot[-1] ^ 1])
            if self.failure == 'readback' and self.snapshots == 2:
                image = self.stock
            supported = protocol.digest(boot) in protocol.thr_bootloaders.ADMITTED_BOOTLOADERS
            region = image + b'\xff' * (0x18000 - len(image)) if not supported else None
            protocol.save_snapshot(destination, boot, image, application_region=region)
            return result(0 if supported else protocol.UNSUPPORTED_BOOTLOADER)
        if command[2] == 'transfer':
            self.transfers += 1
            if self.on_transfer:
                self.on_transfer(kwargs)
            backup = Path(command[command.index('--backup-dir') + 1])
            self.transfer_backups.append(protocol.digest((backup / 'application.bin').read_bytes()))
            if self.failure == 'interrupt':
                raise KeyboardInterrupt()
            if self.failure == 'transfer':
                return result(1)
            if self.failure == 'fell-back':
                self.image = self.stock  # the tool wrote QIDI's image instead
                return result(protocol.FELL_BACK)
            if self.failure == 'end-unconfirmed-stock':
                return result(protocol.END_UNCONFIRMED)
            self.image = Path(command[command.index('--image') + 1]).read_bytes()
            protocol.Journal(Path(command[command.index('--progress') + 1])).packet(
                protocol.digest(self.image), (len(self.image) + 1023) // 1024)
            return result(protocol.END_UNCONFIRMED if self.failure == 'end-unconfirmed' else 0)
        if command[2] == 'rescue':
            # The tool reads everything from the record, and writes the outcome beside the run's backups.
            record = json.loads(Path(command[command.index('--record') + 1]).read_text())
            self.rescues.append(record['phase'])
            directory = Path(record['backup_directory'])
            readback = directory / f'rescue-{len(self.rescues)}'
            code = 1
            if self.rescue != 'fail':
                self.image = (Path(record['rescue']['image']).read_bytes() if self.rescue == 'patched'
                              else self.stock)
                readback.mkdir()
                protocol.save_snapshot(readback, self.boot, self.image)
                code = 0 if self.rescue == 'patched' else protocol.FELL_BACK
            (directory / protocol.RESCUE_RESULT).write_text(json.dumps({'exit': code, 'readback': str(readback)}))
            return result(code)
        raise AssertionError('Unexpected external operation: ' + str(command))


class ThrFirmwareFlowTests(unittest.TestCase):
    def fixture(self, *, profile=protocol.thr_bootloaders.FIRST, **kwargs):
        manifest, stock, boot = harness.synthetic_thr_manifest('thr-02.02.01.08.json')
        paths, reporter = harness.printer_home(
            'thr-firmware-flow-', config={}, firmware=harness.qidi_firmware(),
            bundle={'scripts/flash_thr_firmware.py': '# the Printer fake answers for the tool',
                    'installer/system/vo_thr_catch.py': (REPO_ROOT / 'installer/system/vo_thr_catch.py').read_text(),
                    'installer/system/vo_thr_catch.c': (REPO_ROOT / 'installer/system/vo_thr_catch.c').read_text(),
                    'firmware/thr-02.02.01.08.json': json.dumps(manifest),
                    'firmware/thr-02.02.01.09.json': (REPO_ROOT / 'firmware/thr-02.02.01.09.json').read_text()})
        images = paths.bundle_root / 'firmware/thr-open'
        images.mkdir()
        (images / (manifest['thr']['patched_version'] + '.bin')).write_bytes(OPEN_IMAGE)
        printer = Printer(manifest, stock, boot, **kwargs)
        printer.profile = replace(profile, sha256=protocol.digest(boot))
        units = paths.printer_data_root.parent / 'systemd'
        units.mkdir()
        for name, value in (('SYSTEMD_DIR', units), ('CATCH_SCRIPT', units / 'vo_thr_catch.py'),
                            ('CATCH_BINARY', units / 'vo_thr_catch'),
                            ('GENERATOR', units / 'system-generators/vo-thr-catch')):
            patcher = patch.object(thr_firmware, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        return paths, printer, reporter

    @contextlib.contextmanager
    def patched_profiles(self, printer, admit=True):
        profiles = protocol.thr_bootloaders
        with patch.dict(profiles.PROFILES, {printer.profile.sha256: printer.profile}), patch.object(
            profiles, 'ADMITTED_BOOTLOADERS', frozenset((printer.profile.sha256,)) if admit else frozenset(),
        ):
            yield

    def execute(self, paths, printer, reporter, *, admit=True, **kwargs):
        with self.patched_profiles(printer, admit):
            return thr_firmware.flash_thr_firmware(paths=paths, reporter=reporter, **harness.seams(printer), **kwargs)

    def test_stock_and_already_patched_boards_preserve_evidence_and_service_states(self):
        for profile in protocol.thr_bootloaders.PROFILES.values():
            for patched, timer in itertools.product((False, True), repeat=2):
                with self.subTest(profile=profile.sha256, patched=patched, timer=timer):
                    paths, printer, reporter = self.fixture(profile=profile, patched=patched, timer=timer)
                    if not timer:
                        printer.idle_state = 'Idle'
                    printer.restarting_queries = 3
                    outcome = self.execute(paths, printer, reporter)
                    self.assertEqual(outcome, thr_firmware.CURRENT if patched else thr_firmware.FLASHED)
                    self.assertEqual(printer.transfers, 0 if patched else 1)
                    self.assertEqual(printer.states, printer.original)
                    self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())
                    directories = list((paths.printer_data_root / '.vo_thr_firmware_backups').iterdir())
                    self.assertEqual(len(directories), 1)
                    evidence = json.loads((directories[0] / 'verification.json').read_text())
                    self.assertTrue(evidence['verified'])
                    self.assertEqual(evidence['application_sha256'], printer.manifest['thr']['patched_sha256'])
                    self.assertEqual((directories[0] / 'before/bootloader.bin').read_bytes(), printer.boot)
                    if not patched:
                        self.assertEqual((directories[0] / 'before/application.bin').read_bytes(), printer.stock)
                        self.execute(paths, printer, reporter)
                        self.assertEqual(printer.transfers, 1)
                        self.assertEqual(printer.states, printer.original)

    def test_every_earlier_image_moves_to_the_open_one_and_can_go_back(self):
        # An earlier open image, then the patched ones, which hold enough of QIDI's image to rebuild it.
        for index, entry in enumerate(harness.synthetic_thr_manifest('thr-02.02.01.08.json')[0]['thr']['superseded']):
            with self.subTest(earlier=entry['version']):
                paths, printer, reporter = self.fixture(superseded=index)
                if 'size' in entry:
                    with self.assertRaises(thr_firmware.ThrFirmwareError):
                        self.execute(paths, printer, reporter)
                    self.assertEqual((printer.transfers, printer.states), (0, printer.original))
                    self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())
                    update = paths.printer_data_root.parent / 'update'
                    update.mkdir()
                    (update / 'QD_MAX4_THR_02.02.01.08_20260303.bin').write_bytes(printer.stock)
                self.assertEqual(self.execute(paths, printer, reporter), thr_firmware.FLASHED)
                self.assertEqual(printer.transfer_backups, [printer.manifest['thr']['stock_sha256']])
                self.assertEqual((printer.image, printer.states), (OPEN_IMAGE, printer.original))
                self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())
                # QIDI's image is found again among that run's files.
                self.assertEqual(self.execute(paths, printer, reporter, restore=True), thr_firmware.FLASHED)
                self.assertEqual(printer.image, printer.stock)

    def test_qidis_image_is_rebuilt_only_when_it_is_exactly_that(self):
        manifest, stock, _ = harness.synthetic_thr_manifest('thr-02.02.01.08.json')
        for index, entry in enumerate(manifest['thr']['superseded']):
            earlier = harness.earlier_thr_image(stock, manifest['thr'], index)
            self.assertEqual(protocol.stock_from_patched(earlier, manifest), None if 'size' in entry else stock)
        self.assertIsNone(protocol.stock_from_patched(stock[:-1] + b'\x55', manifest))
        self.assertIsNone(protocol.stock_from_patched(OPEN_IMAGE, manifest))

    def plan(self, manifest, journal, *, job='patched_sha256', verified=False, at_boot=True):
        thr = manifest['thr']
        journal = {**journal, 'image_sha256': thr.get(journal['image'], journal['image'])} if journal else {}
        mode, image = protocol.rescue_plan(thr.get(job, job), manifest, journal, verified=verified, at_boot=at_boot)
        return mode, 'qidi' if image == thr['stock_sha256'] else 'open'

    def test_a_rescue_writes_qidis_image_over_one_that_may_never_answer_only_at_a_power_on(self):
        manifest = harness.synthetic_thr_manifest('thr-02.02.01.08.json')[0]
        whole, stock_whole = (len(OPEN_IMAGE) + 1023) // 1024, (manifest['thr']['size'] + 1023) // 1024
        finish, overwrite, keep = protocol.FINISH, protocol.OVERWRITE, protocol.KEEP
        earlier = manifest['thr']['superseded'][-3]['sha256']
        cases = {
            'nothing erased': ({}, {}, (finish, 'open'), (keep, 'open')),
            'start not acknowledged': ({'image': 'patched_sha256', 'next_packet': None}, {}, (overwrite, 'qidi'), (finish, 'open')),
            'partly written': ({'image': 'patched_sha256', 'next_packet': whole - 1}, {}, (finish, 'open'), (finish, 'open')),
            'written whole': ({'image': 'patched_sha256', 'next_packet': whole}, {}, (overwrite, 'qidi'), (finish, 'open')),
            'gone back to QIDI, partly': ({'image': 'stock_sha256', 'next_packet': 3}, {}, (finish, 'qidi'), (finish, 'qidi')),
            'gone back to QIDI, whole': ({'image': 'stock_sha256', 'next_packet': stock_whole}, {}, (overwrite, 'qidi'), (finish, 'qidi')),
            'read back': ({'image': 'patched_sha256', 'next_packet': whole}, {'verified': True}, (keep, 'open'), (keep, 'open')),
            'a restore, partly': ({'image': 'stock_sha256', 'next_packet': 3}, {'job': 'stock_sha256'}, (finish, 'qidi'), (finish, 'qidi')),
            'an earlier release, partly': ({'image': earlier, 'next_packet': 3}, {'job': earlier}, (overwrite, 'qidi'), (finish, 'qidi')),
        }
        for name, (journal, options, at_power_on, otherwise) in cases.items():
            with self.subTest(name):
                self.assertEqual(self.plan(manifest, journal, **options), at_power_on)
                self.assertEqual(self.plan(manifest, journal, at_boot=False, **options), otherwise)

    def boot(self, paths, printer, rescue):
        """The printer is turned off and on, and the boot unit runs."""
        printer.failure, printer.rescue, printer.transfers = None, rescue, 0
        marker = paths.printer_data_root / THR_RECOVERY_MARKER
        printer.tool(['python', '/scripts/flash_thr_firmware.py', 'rescue', '--record', str(marker)])
        with patch.dict('os.environ', build_env(paths.printer_data_root, moonraker_url='http://printer.invalid')), \
                self.patched_profiles(printer), contextlib.redirect_stderr(io.StringIO()) as output:
            return thr_firmware.boot_main([], bundle_root=paths.bundle_root), output.getvalue()

    def test_an_image_that_never_answers_goes_back_to_qidis_and_isnt_written_there_again(self):
        paths, printer, reporter = self.fixture(failure='silent', rescue='fail')
        marker = paths.printer_data_root / THR_RECOVERY_MARKER
        with self.assertRaises(thr_firmware.ThrFirmwareError):
            self.execute(paths, printer, reporter)
        self.assertIn(PUT_BACK, reporter.stream.getvalue())
        self.assertEqual(json.loads(marker.read_text())['phase'], 'programming')
        self.assertTrue(all(state == 'inactive' for state in printer.states.values()))
        # A power-on that doesn't reach the THR keeps the record for the next one, and says so again.
        code, output = self.boot(paths, printer, 'fail')
        self.assertEqual((code, marker.exists()), (1, True))
        self.assertIn(PUT_BACK, output)
        self.assertEqual((self.boot(paths, printer, 'stock')[0], marker.exists()), (0, False))
        printer.states = dict(printer.original)
        stops = printer.stops
        with self.assertRaisesRegex(thr_firmware.ThrFirmwareError, 'thr-firmware.sh install'):
            self.execute(paths, printer, reporter)
        self.assertEqual((printer.stops, printer.image), (stops, printer.stock))
        # thr-firmware.sh install does write it, and an image that then answers is an ordinary one again.
        self.assertEqual(self.execute(paths, printer, reporter, again=True), thr_firmware.FLASHED)
        self.assertEqual(self.execute(paths, printer, reporter, restore=True), thr_firmware.FLASHED)
        self.assertEqual(self.execute(paths, printer, reporter), thr_firmware.FLASHED)

    def test_power_lost_before_the_readback_puts_qidis_image_back_until_the_next_install(self):
        paths, printer, reporter = self.fixture()
        with patch.object(printer, 'tool', side_effect=self.cut_at_the_readback(printer)), self.assertRaises(KeyboardInterrupt):
            self.execute(paths, printer, reporter)
        self.assertEqual(self.boot(paths, printer, 'stock')[0], 0)
        printer.states = dict(printer.original)
        self.assertEqual(printer.image, printer.stock)
        self.assertEqual(self.execute(paths, printer, reporter), thr_firmware.FLASHED)
        self.assertEqual(printer.image, OPEN_IMAGE)

    def cut_at_the_readback(self, printer):
        tool = printer.tool

        def run(command, **kwargs):
            if command[2] == 'snapshot' and printer.transfers:
                raise KeyboardInterrupt
            return tool(command, **kwargs)
        return run

    def test_klipper_not_starting_blames_the_thr_only_when_it_cant_connect_to_it(self):
        config, thr = 'Option speed in section printer must be specified', "mcu 'THR': Unable to connect"
        shutdown = "MCU 'THR' shutdown: ADC out of range"
        for state, message, connected, phase in (('error', config, False, protocol.VERIFIED), ('error', thr, False, 'programming'),
                                                 ('shutdown', shutdown, True, None)):
            with self.subTest(message):
                paths, printer, reporter = self.fixture()
                marker = paths.printer_data_root / THR_RECOVERY_MARKER

                def flashed(kwargs, printer=printer, state=state, message=message, connected=connected):
                    printer.klipper, printer.stopped_message, printer.connected = state, message, connected
                printer.on_transfer = flashed
                if phase is None:
                    # Klipper has talked to the THR on its new image, which is all the record waits for.
                    self.assertEqual(self.execute(paths, printer, reporter), thr_firmware.FLASHED)
                    self.assertFalse(marker.exists())
                    continue
                with self.assertRaises(thr_firmware.ThrFirmwareError) as raised:
                    self.execute(paths, printer, reporter)
                self.assertEqual(json.loads(marker.read_text())['phase'], phase)
                self.assertEqual(PUT_BACK in raised.exception.message, phase == 'programming')
                self.assertEqual(printer.states, printer.original)
                if phase == protocol.VERIFIED:
                    # The next start reads the THR, keeps the image, and is done with the record.
                    self.assertEqual((self.boot(paths, printer, 'patched')[0], marker.exists()), (0, False))
                    self.assertEqual(printer.image, OPEN_IMAGE)
                    # Had it not answered, the one after would have put QIDI's image back.
                    marker.write_text(json.dumps({**self.record(paths), 'phase': phase}))
                    self.assertEqual(self.boot(paths, printer, 'fail')[0], 1)
                    self.assertEqual(json.loads(marker.read_text())['phase'], 'programming')

    def record(self, paths):
        directory, = (paths.printer_data_root / '.vo_thr_firmware_backups').glob('thr-*')
        return {'backup_directory': str(directory), 'services': {}, 'rescue': {
            'image': str(directory / 'patched-thr.bin'), 'backup': str(directory / 'before'),
            'progress': str(directory / 'progress.json'), 'firmware': '01.01.07.02', 'restore': False}}

    def test_a_calibration_is_asked_for_only_between_qidis_image_and_valve_oils(self):
        saved = '#*# <-- SAVE_CONFIG -->\n#*# [input_shaper]\n#*# shaper_freq_x = %s\n#*# shaper_freq_y = 46.9\n'
        cases = (('from stock', {}, {}, True), ('from the patched image', {'superseded': -3}, {}, False),
                 ('from the first fix', {'superseded': -1}, {}, False),
                 ('a failed update from the patched image', {'superseded': -3, 'failure': 'fell-back'}, {}, True),
                 ('a failed update from stock', {'failure': 'fell-back'}, {}, False),
                 ('a restore', {'superseded': -3}, {'restore': True}, True))
        for name, printer_options, options, due in cases:
            for already in (False, True):
                with self.subTest(name, already=already):
                    paths, printer, reporter = self.fixture(**printer_options)
                    ThrFirmwareScriptTests.installed(self, paths)
                    paths.config_root.mkdir(exist_ok=True)
                    (paths.config_root / 'printer.cfg').write_text(saved % '51.5')
                    notice = paths.printer_data_root / 'logs/vo_input_shaper_thr_flash.json'
                    if already:
                        notice.parent.mkdir()
                        notice.write_text(json.dumps({'shaper_freq_x': '51.5', 'shaper_freq_y': '46.9'}))
                    before = notice.read_text() if already else None
                    self.execute(paths, printer, reporter, **options)
                    self.assertEqual(notice.exists(), due or already)
                    if already:
                        self.assertEqual(json.loads(notice.read_text()), json.loads(before))
                    self.assertEqual(thr_firmware.CALIBRATE in reporter.stream.getvalue(),
                                     due and printer_options.get('failure') is None)

    def test_a_flash_stopped_before_its_first_erase_leaves_the_thr_alone(self):
        # The installer was killed, or power was cut, while it stopped the services and read the boards.
        paths, printer, reporter = self.fixture()
        marker = paths.printer_data_root / THR_RECOVERY_MARKER
        record = {'backup_directory': str(paths.printer_data_root), 'services': dict(printer.original), 'phase': protocol.UNSTARTED}
        marker.write_text(json.dumps(record))
        printer.states = {name: 'inactive' for name in printer.states}
        with self.patched_profiles(printer):
            self.assertIsNone(thr_firmware.finish_pending(paths=paths, reporter=reporter, **harness.seams(printer)))
        self.assertEqual((printer.states, printer.rescues, marker.exists()), (printer.original, [], False))
        # At a power-on the tool waits for a bootloader the catch holds to start the application, before Klipper starts.
        marker.write_text(json.dumps(record))
        with patch.object(protocol, 'run_rescue') as rescue, patch.object(protocol.time, 'sleep') as sleep, \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(protocol.main(['rescue', '--record', str(marker), '--at-boot', '--printer-idle-confirmed']), 0)
        rescue.assert_not_called()
        self.assertGreater(sleep.call_args.args[0], 11)
        with patch.dict('os.environ', build_env(paths.printer_data_root, moonraker_url='http://printer.invalid')):
            self.assertEqual(thr_firmware.boot_main([], bundle_root=paths.bundle_root), 0)
        self.assertEqual((marker.exists(), printer.transfers), (False, 0))

    def test_a_record_from_an_earlier_release_ends_on_qidis_image(self):
        # It names a manifest this release doesn't have, and the patched image, which this release doesn't write.
        paths, printer, reporter = self.fixture()
        directory = paths.printer_data_root / '.vo_thr_firmware_backups/thr-1'
        (directory / 'before').mkdir(parents=True)
        protocol.save_snapshot(directory / 'before', printer.boot, printer.stock)
        (directory / 'patched-thr.bin').write_bytes(harness.earlier_thr_image(printer.stock, printer.manifest['thr'], PATCHED))
        record = self.record(paths)
        record['rescue']['manifest'] = 'max4-thr-valve-oil-v2.json'
        marker = paths.printer_data_root / THR_RECOVERY_MARKER
        marker.write_text(json.dumps({**record, 'phase': 'programming'}))
        with patch.object(protocol, 'FIRMWARE', paths.bundle_root / 'firmware'), patch.object(protocol, 'require_ownership'), \
                self.patched_profiles(printer), patch.object(protocol, 'run_rescue', return_value=0) as rescue:
            self.assertEqual(protocol.main(['rescue', '--record', str(marker), '--at-boot', '--printer-idle-confirmed']), 0)
        self.assertEqual((rescue.call_args.args[0], rescue.call_args.kwargs['mode']), (printer.stock, protocol.FINISH))
        with self.patched_profiles(printer):
            printer.rescue = 'stock'
            self.assertEqual(thr_firmware.finish_pending(paths=paths, reporter=reporter, **harness.seams(printer)),
                             thr_firmware.FELL_BACK)
        self.assertFalse(marker.exists())

    def test_unsafe_preconditions_and_unknown_images_never_program(self):
        for case in ('printing', 'paused', 'unknown-state', 'chamber-hot', 'extra-heater-hot', 'malformed-target', 'unknown-app', 'never-ready'):
            with self.subTest(case=case):
                paths, printer, reporter = self.fixture(failure=case)
                if case in ('printing', 'paused', 'unknown-state'):
                    printer.state = case
                if case == 'chamber-hot':
                    printer.targets['heater_generic chamber'] = 60
                if case == 'extra-heater-hot':
                    printer.targets['heater_generic extra'] = 40
                if case == 'never-ready':
                    printer.restarting_queries = 1000
                if case == 'malformed-target':
                    printer.targets['extruder'] = False
                with self.assertRaises(thr_firmware.ThrFirmwareError):
                    self.execute(paths, printer, reporter)
                self.assertEqual(printer.transfers, 0)
                self.assertEqual(printer.states, printer.original)
                self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())

    def test_unrecognized_and_unadmitted_bootloaders_capture_without_firmware_blocker(self):
        for failure, profile, admit in (
            ('unknown-boot', protocol.thr_bootloaders.FIRST, True),
            (None, protocol.thr_bootloaders.SECOND, False),
        ):
            with self.subTest(failure=failure, profile=profile.sha256):
                paths, printer, reporter = self.fixture(failure=failure, profile=profile)
                self.execute(paths, printer, reporter, admit=admit)
                self.assertEqual(printer.transfers, 0)
                self.assertEqual(printer.states, printer.original)
                self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())
                directory, = (paths.printer_data_root / '.vo_thr_firmware_backups').iterdir()
                capture = directory / 'before'
                self.assertEqual((capture / 'application-region.bin').stat().st_size, 0x18000)
                for path in capture.iterdir():
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                summary = json.loads((capture / 'report.json').read_text())
                self.assertFalse(summary['supported_bootloader'])
                self.assertEqual(len(summary['bootloader_page_sha256']), 16)
                self.assertFalse((directory / 'verification.json').exists())
                self.assertIn('THR firmware was not changed', reporter.stream.getvalue())
                self.assertIn(str(capture / 'report.json'), reporter.stream.getvalue())
                ensure_no_recovery_sentinel(paths.recovery_sentinel_path)

    def test_unverified_service_restoration_retains_blocker(self):
        paths, printer, reporter = self.fixture(failure='restore')
        with self.assertRaises(thr_firmware.ThrFirmwareError):
            self.execute(paths, printer, reporter, admit=False)
        self.assertTrue((paths.printer_data_root / THR_RECOVERY_MARKER).exists())
        self.assertEqual(printer.transfers, 0)
        # Klipper wouldn't start; the services after it are started anyway.
        self.assertEqual((printer.states['klipper.service'], printer.states['vo-auto-update.timer']),
                         ('inactive', 'active'))

    def test_the_terminal_going_away_or_ctrl_c_does_not_stop_a_flash(self):
        paths, printer, reporter = self.fixture()
        printer.on_transfer, seen = harness.terminal_goes_away(reporter)
        interrupt = signal.getsignal(signal.SIGINT)
        try:
            outcome = self.execute(paths, printer, reporter)
        except KeyboardInterrupt:
            self.fail('Ctrl-C stopped the flash mid-write')
        self.assertEqual((outcome, seen), (thr_firmware.FLASHED, [(True, signal.SIG_IGN)]))
        self.assertEqual(printer.states, printer.original)
        self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())
        self.assertIs(signal.getsignal(signal.SIGINT), interrupt)  # Ctrl-C works again afterwards

    def test_tool_transfer_ignores_the_terminal_until_it_ends(self):
        paths, printer, reporter = self.fixture()
        backup = paths.printer_data_root / 'backup'
        backup.mkdir()
        protocol.save_snapshot(backup, printer.boot, printer.stock)
        image = paths.printer_data_root / 'image.bin'
        image.write_bytes(OPEN_IMAGE)
        seen = []

        def reset(*args, **kwargs):
            seen.append([signal.getsignal(number) for number in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM)])
            raise ValueError('stop before the bootloader')

        profiles = protocol.thr_bootloaders
        with patch.object(protocol, 'FIRMWARE', paths.bundle_root / 'firmware'), \
                patch.dict(profiles.PROFILES, {printer.profile.sha256: printer.profile}), \
                patch.object(profiles, 'ADMITTED_BOOTLOADERS', frozenset((printer.profile.sha256,))), \
                patch.object(protocol, 'require_ownership'), patch.object(protocol, 'application_session', side_effect=reset), \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(protocol.main(['transfer', '--image', str(image), '--backup-dir', str(backup), '--reset',
                                            '--confirm-write', '--printer-idle-confirmed']), 1)
        self.assertEqual(seen, [[signal.SIG_IGN] * 3])
        self.assertIsNot(signal.getsignal(signal.SIGINT), signal.SIG_IGN)

    def test_unfinished_writes_are_finished_by_the_rescue(self):
        for failure, rescue in itertools.product(('transfer', 'readback', 'end-unconfirmed-stock'), ('patched', 'stock')):
            with self.subTest(failure=failure, rescue=rescue):
                paths, printer, reporter = self.fixture(failure=failure, rescue=rescue)
                outcome = self.execute(paths, printer, reporter)
                self.assertEqual(outcome, thr_firmware.FLASHED if rescue == 'patched' else thr_firmware.FELL_BACK)
                self.assertEqual(printer.rescues, ['programming'])
                self.assertEqual(printer.states, printer.original)
                self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())
                directory, = (paths.printer_data_root / '.vo_thr_firmware_backups').iterdir()
                evidence = json.loads((directory / 'verification.json').read_text())
                expected = 'patched_sha256' if rescue == 'patched' else 'stock_sha256'
                self.assertEqual(evidence['application_sha256'], printer.manifest['thr'][expected])

    def test_a_flash_that_cannot_be_finished_now_is_finished_by_the_next_run(self):
        for failure in ('transfer', 'interrupt'):
            with self.subTest(failure=failure):
                paths, printer, reporter = self.fixture(failure=failure, rescue='fail')
                marker = paths.printer_data_root / THR_RECOVERY_MARKER
                with self.assertRaises(KeyboardInterrupt if failure == 'interrupt' else thr_firmware.ThrFirmwareError):
                    self.execute(paths, printer, reporter)
                # The THR may hold half an image: the services stay stopped and the record stays, so nothing else
                # runs until the flash is finished.
                self.assertTrue(marker.is_file())
                self.assertTrue(all(state == 'inactive' for state in printer.states.values()))
                with self.assertRaises(InstallerError):
                    ensure_no_recovery_sentinel(paths.recovery_sentinel_path)
                printer.failure, printer.rescue = None, 'patched'
                with self.patched_profiles(printer):
                    outcome = thr_firmware.finish_pending(paths=paths, reporter=reporter, **harness.seams(printer))
                self.assertEqual(outcome, thr_firmware.FLASHED)
                self.assertFalse(marker.exists())
                self.assertEqual(protocol.digest(printer.image), printer.manifest['thr']['patched_sha256'])
                self.assertEqual(printer.states['klipper.service'], 'active')
                self.assertTrue((paths.printer_data_root / 'logs/vo_input_shaper_thr_flash.json').is_file())
                ensure_no_recovery_sentinel(paths.recovery_sentinel_path)

    def test_boot_unit_settles_the_rescue_it_ran(self):
        for rescue, settled, gcc in (('patched', True, True), ('stock', True, True), ('fail', False, True),
                                     ('patched', True, False)):
            with self.subTest(rescue=rescue, gcc=gcc):
                paths, printer, reporter = self.fixture(failure='interrupt', rescue=rescue, gcc=gcc)
                if not gcc:
                    # One built from other source is never left for the generator to start.
                    thr_firmware.CATCH_BINARY.write_text('other\n')
                marker = paths.printer_data_root / THR_RECOVERY_MARKER
                with self.assertRaises(KeyboardInterrupt):
                    self.execute(paths, printer, reporter)
                unit = (thr_firmware.SYSTEMD_DIR / thr_firmware.RESCUE_UNIT).read_text()
                lines = unit.splitlines()
                # It runs before Klipper takes the THR's serial port, only while the record exists, and starts with the
                # THR tool's rescue of that record.
                self.assertIn('klipper.service', next(line for line in lines if line.startswith('Before=')).split('=')[1].split())
                self.assertIn('ConditionPathExists=' + str(marker), lines)
                first = next(line for line in lines if line.startswith('ExecStart='))
                self.assertIn('flash_thr_firmware.py rescue --record ' + str(marker), first)
                self.assertIn('--at-boot', first)
                # Before it, root's catch, from the root-owned copy the installer made of it.
                self.assertIn(f'ExecStartPre=-+/usr/bin/python3 -I -S {thr_firmware.CATCH_SCRIPT}', lines)
                self.assertEqual(thr_firmware.CATCH_SCRIPT.read_bytes(),
                                 (REPO_ROOT / 'installer/system/vo_thr_catch.py').read_bytes())
                # The generator starts the catch earlier still, only while the record exists and once per boot.
                generator = thr_firmware.GENERATOR.read_text()
                self.assertTrue(thr_firmware.GENERATOR.stat().st_mode & 0o100)
                self.assertIn(f"[ -e '{marker}' ] || exit 0", generator)
                self.assertIn('[ -e /run/vo-thr-catch.started ] && exit 0', generator)
                # It starts the catch compiled on the printer, built from this bundle's source; on a printer without a C
                # compiler, the same catch in Python.
                self.assertIn(f'{thr_firmware.CATCH_SCRIPT} --early', generator)
                self.assertIn(f'{thr_firmware.CATCH_BINARY} --early', generator)
                self.assertEqual(thr_firmware._catch_build(printer.run, thr_firmware.CATCH_BINARY),
                                 protocol.digest((REPO_ROOT / 'installer/system/vo_thr_catch.c').read_bytes()) if gcc
                                 else None)
                self.assertIn('vo-auto-update.service',
                              next(line for line in lines if line.startswith('Before=')).split('=')[1].split())
                self.assertIn(thr_firmware.RESCUE_UNIT, printer.enabled)
                printer.tool(['python', first.split()[1], 'rescue', '--record', str(marker)])
                with patch.dict('os.environ', build_env(paths.printer_data_root, moonraker_url='http://printer.invalid')), \
                        self.patched_profiles(printer):
                    code = thr_firmware.boot_main([], bundle_root=paths.bundle_root)
                self.assertEqual((code, marker.exists()), (0, False) if settled else (1, True))
                shaper = paths.printer_data_root / 'logs/vo_input_shaper_thr_flash.json'
                self.assertEqual(shaper.exists(), rescue == 'patched')

    def test_a_rescue_at_boot_leaves_ownership_to_the_units_ordering(self):
        # Early in boot systemd can take seconds to answer, more than a THR's startup window allows; the unit is
        # ordered before every service that could take the port (test_boot_unit_settles_the_rescue_it_ran).
        with patch.object(protocol.subprocess, 'run', side_effect=AssertionError('asked systemd at boot')):
            protocol.require_ownership(True, at_boot=True)
            with self.assertRaises(ValueError):
                protocol.require_ownership(False, at_boot=True)

    def test_a_rescue_keeps_the_journal_it_resumes_from(self):
        # A rescue writes the same journal as it sends; until it writes a packet of its own, the transfer's packet is
        # what a later rescue resumes from.
        paths, printer, reporter = self.fixture()
        journal = paths.printer_data_root / 'progress.json'
        protocol.Journal(journal).packet(protocol.digest(printer.stock), 7)
        rescue = protocol.Journal(journal)
        rescue.sent(force=True)
        self.assertEqual(protocol.read_journal(journal, (printer.stock,))[0], (printer.stock, 7))

    def install_asks_klipper(self, paths, finish):
        """Whether ./install.sh on this printer gets as far as asking Klipper for its state, which a new install does
        before it stops a service, reads a board, or installs anything, after `finish` takes any THR record. The run
        is stopped there."""
        env = build_env(paths.printer_data_root, moonraker_url='http://printer.invalid')
        with patch('installer.runtime.cli.ensure_klipper_ready_for_new_install',
                   side_effect=InstallerError('stopped at the Klipper check')) as asked, \
                patch.object(thr_firmware, 'finish_pending', side_effect=finish) as finished:
            self.assertEqual(main(['install', '--yes', '--plain'], bundle_root=REPO_ROOT, environ=env, stream=io.StringIO()), 1)
        return finished.called, asked.called

    def test_an_install_finishes_a_pending_flash_before_anything_else(self):
        paths, printer, reporter = self.fixture(failure='interrupt', rescue='fail')
        marker = paths.printer_data_root / THR_RECOVERY_MARKER
        with self.assertRaises(KeyboardInterrupt):
            self.execute(paths, printer, reporter)

        def cannot(**kwargs):
            raise thr_firmware.ThrFirmwareError('the THR did not answer')
        self.assertEqual(self.install_asks_klipper(paths, cannot), (True, False))
        self.assertTrue(marker.is_file())
        self.assertEqual(self.install_asks_klipper(paths, lambda **kwargs: marker.unlink()), (True, True))

    def test_every_admitted_bootloader_is_flashed_in_recovery_mode_with_its_rescue_in_place(self):
        for profile in protocol.thr_bootloaders.PROFILES.values():
            with self.subTest(profile=profile.sha256):
                paths, printer, reporter = self.fixture(profile=profile)
                seen = []

                def before_erase(kwargs, paths=paths):
                    record = json.loads((paths.printer_data_root / THR_RECOVERY_MARKER).read_text())
                    seen.append(('rescue' in record, (thr_firmware.SYSTEMD_DIR / thr_firmware.RESCUE_UNIT).is_file(),
                                 thr_firmware.RESCUE_UNIT in printer.enabled))
                printer.on_transfer = before_erase
                self.execute(paths, printer, reporter)
                self.assertEqual(seen, [(True, True, True)])

    def test_fallen_back_transfer_restores_services_without_blocker_or_calibration_loss(self):
        paths, printer, reporter = self.fixture(profile=protocol.thr_bootloaders.SECOND, failure='fell-back')
        # The THR still runs the firmware the saved input shaper calibration was measured with; only a FLASHED outcome
        # has the installer ask for a new calibration.
        self.assertEqual(self.execute(paths, printer, reporter), thr_firmware.FELL_BACK)
        self.assertEqual(printer.transfers, 1)
        self.assertEqual(printer.states, printer.original)
        self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())
        directory, = (paths.printer_data_root / '.vo_thr_firmware_backups').iterdir()
        evidence = json.loads((directory / 'verification.json').read_text())
        self.assertEqual(evidence['application_sha256'], printer.manifest['thr']['stock_sha256'])

    def test_unconfirmed_end_is_settled_by_readback(self):
        paths, printer, reporter = self.fixture(profile=protocol.thr_bootloaders.SECOND, failure='end-unconfirmed')
        self.assertEqual(self.execute(paths, printer, reporter), thr_firmware.FLASHED)
        self.assertEqual(printer.rescues, [])
        self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())

    def finish(self, paths, printer, reporter):
        with self.patched_profiles(printer):
            return thr_firmware.finish_pending(paths=paths, reporter=reporter, **harness.seams(printer))

    def phase(self, paths):
        return json.loads((paths.printer_data_root / THR_RECOVERY_MARKER).read_text())['phase']

    def leftover(self):
        """A flash that was read back, on a printer whose Klipper then didn't start for a reason of its own, so its
        record stayed. Klipper runs again now."""
        paths, printer, reporter = self.fixture()

        def stop(kwargs):
            printer.klipper, printer.stopped_message = 'error', 'Option speed in section printer must be specified'
        printer.on_transfer = stop
        with self.assertRaises(thr_firmware.ThrFirmwareError):
            self.execute(paths, printer, reporter)
        self.assertEqual((self.phase(paths), printer.states), (protocol.VERIFIED, printer.original))
        printer.klipper = 'ready'
        return paths, printer, reporter

    def test_services_come_back_after_a_later_run_finishes_the_flash(self):
        paths, printer, reporter = self.fixture(failure='transfer', rescue='fail')
        with self.assertRaises(thr_firmware.ThrFirmwareError):
            self.execute(paths, printer, reporter)
        printer.failure, printer.rescue = None, 'patched'
        self.finish(paths, printer, reporter)
        self.assertEqual(printer.states, printer.original)

    def test_a_leftover_record_never_stops_a_klipper_that_runs(self):
        for name, state in (('a command', {'idle_state': 'Printing'}), ('Moonraker stalled', {'restarting_queries': 10 ** 6})):
            with self.subTest(name), patch.object(safety, '_klipper_api', return_value={'state': 'ready'}):
                paths, printer, reporter = self.leftover()
                for key, value in state.items():
                    setattr(printer, key, value)
                printer.targets['extruder'] = 250
                stops = printer.stops
                with self.assertRaises(InstallerError):
                    self.finish(paths, printer, reporter)
                self.assertEqual((printer.stops, printer.states), (stops, printer.original))

    def test_a_boot_never_settles_on_an_earlier_rescues_result(self):
        paths, printer, reporter = self.fixture(failure='transfer', rescue='patched')
        tool = printer.tool

        def run(command, **kwargs):
            result = tool(command, **kwargs)
            if command[2] == 'rescue':  # it reads the image back, and then Klipper can't connect to it
                printer.klipper = 'error'
            return result
        with patch.object(printer, 'tool', side_effect=run), self.assertRaises(thr_firmware.ThrFirmwareError):
            self.execute(paths, printer, reporter)
        # At the power-on the tool ends without a result, as on a full disk.
        env = build_env(paths.printer_data_root, moonraker_url='http://printer.invalid')
        with patch.dict('os.environ', env), self.patched_profiles(printer), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(thr_firmware.boot_main([], bundle_root=paths.bundle_root), 1)
        self.assertEqual(self.phase(paths), 'programming')

    def test_a_heater_turned_on_after_the_flash_doesnt_keep_its_record(self):
        for name, options, run in (('fell back', {'failure': 'fell-back'}, {}), ('flash', {}, {}),
                                   ('restore', {'superseded': -3}, {'restore': True})):
            with self.subTest(name):
                paths, printer, reporter = self.fixture(**options)
                printer.on_transfer = lambda kwargs, printer=printer: printer.targets.update(extruder=60)
                self.execute(paths, printer, reporter, **run)
                self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())

    def test_a_firmware_update_waits_for_the_rescue_at_boot(self):
        paths, printer, reporter = self.fixture()
        before = [line for line in thr_firmware.rescue_unit_text(paths, paths.bundle_root).splitlines()
                  if line.startswith('Before=')]
        self.assertIn('vo-firmware-update.service', before[0])

    def test_a_calibration_saved_after_the_flash_isnt_asked_for_again(self):
        paths, printer, reporter = self.leftover()
        with patch('installer.runtime.board_firmware.mark_thr_changed', return_value=False) as marked:
            self.boot(paths, printer, 'patched')
        patched = printer.manifest['thr']['patched_sha256']
        self.assertEqual([call.args[2:] for call in marked.call_args_list], [(patched, patched)])

    def test_a_full_disk_after_the_readback_leaves_nothing_stopped(self):
        paths, printer, reporter = self.fixture()
        write = thr_firmware.atomic_write_text

        def full(path, *args, **kwargs):
            if path.name == 'verification.json':
                raise OSError(errno.ENOSPC, 'No space left on device')
            return write(path, *args, **kwargs)
        with patch.object(thr_firmware, 'atomic_write_text', side_effect=full), contextlib.suppress(InstallerError):
            self.execute(paths, printer, reporter)
        self.assertEqual(printer.states, printer.original)

    def test_other_runs_leave_the_flash_of_a_running_firmware_update_alone(self):
        paths, printer, reporter = self.fixture(failure='interrupt', rescue='fail')
        with self.assertRaises(KeyboardInterrupt):
            self.execute(paths, printer, reporter)
        env = build_env(paths.printer_data_root, moonraker_url='http://printer.invalid')
        for state, finishes in (('running', False), ('failed', True)):
            (paths.printer_data_root / safety.FIRMWARE_UPDATE_MARKER).write_text(json.dumps({'id': 'x', 'state': state}))
            for argv in (['thr-firmware', 'restore', '--plain'], ['uninstall', '--yes', '--plain']):
                with self.subTest(state=state, argv=argv), patch('subprocess.run', side_effect=OSError), \
                        patch.object(thr_firmware, 'finish_pending', side_effect=InstallerError('reached')) as finish:
                    main(argv, bundle_root=REPO_ROOT, environ=env, stream=io.StringIO())
                    self.assertEqual(finish.called, finishes)

    def test_a_journal_that_cant_be_written_stops_a_flash_only_before_the_erase(self):
        paths, printer, reporter = self.fixture()
        path = paths.printer_data_root / 'progress.json'
        full = patch.object(protocol.os, 'open', side_effect=OSError(errno.ENOSPC, 'No space left on device'))
        with full, self.assertRaises(OSError):
            protocol.Journal(path).packet('image', None)
        journal = protocol.Journal(path)
        journal.packet('image', 3)
        with full:
            journal.packet('image', 4)
        self.assertEqual(protocol.load_journal(path)['next_packet'], 3)

    def test_the_catch_finds_a_reply_after_noise_and_says_only_then_that_it_caught(self):
        reply = protocol.encode(0, b'\x01\x02\x01\x02')
        for noise in (b'', b'\xa5', b'\xa5\x00\x00\x04', b'\x00\xa5\xa5'):
            with self.subTest(noise=noise):
                # The catch goes on asking, so more bytes follow a reply.
                self.assertIn((0, b'\x01\x02\x01\x02'), list(vo_thr_catch.frames(bytearray(noise + reply + bytes(16)))))
        paths, printer, reporter = self.fixture()
        record = paths.printer_data_root / 'catch.json'
        with patch.object(vo_thr_catch, 'CATCH', str(record)), patch.object(vo_thr_catch, 'PID', str(record) + '.pid'):
            self.assertFalse(vo_thr_catch.join())
            for text, caught in (('{"error": "no port"}', False), ('{"reply": "0102"}', True), ('', False)):
                record.write_text(text)
                self.assertEqual(vo_thr_catch.join(), caught)

    def test_dry_run_and_unsupported_firmware_do_not_access_uart_or_services(self):
        paths, printer, reporter = self.fixture()
        def forbidden(*args, **kwargs):
            raise AssertionError('Preview or admission accessed services/UART')
        thr_firmware.flash_thr_firmware(paths=paths, reporter=reporter, dry_run=True, run=forbidden, urlopen=printer.urlopen)
        self.assertEqual(sorted(paths.printer_data_root.iterdir()), [paths.config_root, paths.firmware_manifest_path])
        # Unsupported firmware, and a supported one that isn't the target (another Klipper), never reach the THR.
        for firmware in ('09.09.09.09', '01.01.06.05'):
            paths.firmware_manifest_path.write_text('{"SOC":{"version":"%s"}}' % firmware)
            with self.subTest(firmware=firmware), self.assertRaises(InstallerError):
                thr_firmware.flash_thr_firmware(paths=paths, reporter=reporter, run=forbidden, urlopen=printer.urlopen)

    def test_services_stopped_by_the_caller_are_left_to_it(self):
        # A firmware update stops Klipper, Moonraker, and the touchscreen itself and starts them again afterwards.
        paths, printer, reporter = self.fixture()
        printer.stopped_by_caller()
        self.assertEqual(self.execute(paths, printer, reporter, services_stopped=True, environ={LOCK_HELD_ENV: '1'}),
                         thr_firmware.FLASHED)
        self.assertEqual((printer.transfers, set(printer.states.values())), (1, {'inactive'}))
        self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())


class ThrFirmwareScriptTests(ThrFirmwareFlowTests.__base__):
    """thr-firmware.sh: what an operator runs to check the THR, put QIDI's firmware back, or Valve Oil's on again."""

    fixture = ThrFirmwareFlowTests.fixture
    patched_profiles = ThrFirmwareFlowTests.patched_profiles

    def script(self, paths, printer, reporter, action, answer='FLASH\n', **kwargs):
        with self.patched_profiles(printer):
            return thr_firmware.run_thr_firmware(paths=paths, reporter=reporter, action=action,
                                                 input_stream=io.StringIO(answer), **harness.seams(printer), **kwargs)

    def backups(self, paths):
        return paths.printer_data_root / thr_firmware.BACKUP_DIRECTORY

    def installed(self, paths):
        from installer.runtime.board_firmware import admission_path
        admission_path(paths).write_text('{}')

    def test_restore_puts_qidi_image_back_from_the_backup_an_install_kept(self):
        for installed in (False, True):
            with self.subTest(installed=installed):
                paths, printer, reporter = self.fixture()
                if installed:
                    self.installed(paths)
                # An install flashed Valve Oil's image and kept QIDI's in its backup.
                with self.patched_profiles(printer):
                    thr_firmware.flash_thr_firmware(paths=paths, reporter=reporter, **harness.seams(printer))
                self.assertEqual(protocol.digest(printer.image), printer.manifest['thr']['patched_sha256'])
                shaper = paths.printer_data_root / 'logs/vo_input_shaper_thr_flash.json'
                shaper.unlink(missing_ok=True)
                self.assertEqual(self.script(paths, printer, reporter, 'restore'), 0)
                self.assertEqual(printer.image, printer.stock)
                self.assertEqual(printer.transfers, 2)
                # The transfer's fallback is QIDI's image too, and its bootloader the board's own.
                self.assertEqual(printer.transfer_backups[-1], printer.manifest['thr']['stock_sha256'])
                self.assertEqual(printer.states, printer.original)
                self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())
                evidence = json.loads(sorted(self.backups(paths).glob('thr-*/verification.json'),
                                             key=lambda path: path.stat().st_mtime_ns)[-1].read_text())
                self.assertEqual(evidence['application_sha256'], printer.manifest['thr']['stock_sha256'])
                # Valve Oil's boot rescue stays only where Valve Oil is installed, with Fluidd's calibration warning.
                unit = thr_firmware.SYSTEMD_DIR / thr_firmware.RESCUE_UNIT
                self.assertEqual((unit.exists(), thr_firmware.GENERATOR.exists(), thr_firmware.CATCH_SCRIPT.exists()),
                                 (installed,) * 3)
                self.assertEqual(thr_firmware.RESCUE_UNIT in printer.enabled, installed)
                self.assertEqual(shaper.exists(), installed)
                # Run again, it reads the board (the earlier fix reported QIDI's version too) and writes nothing.
                self.assertEqual(self.script(paths, printer, reporter, 'status'), 0)
                self.assertEqual(self.script(paths, printer, reporter, 'restore'), 0)
                self.assertEqual((printer.transfers, printer.states), (2, printer.original))

    def test_restore_takes_qidi_image_from_update_and_never_writes_without_it(self):
        paths, printer, reporter = self.fixture(patched=True)
        with self.assertRaises(thr_firmware.ThrFirmwareError):
            self.script(paths, printer, reporter, 'restore')
        self.assertEqual((printer.transfers, printer.states), (0, printer.original))
        self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())
        update = paths.printer_data_root.parent / 'update'
        update.mkdir()
        (update / 'QD_MAX4_THR_02.02.01.08_20260303.bin').write_bytes(printer.stock)
        self.assertEqual(self.script(paths, printer, reporter, 'restore'), 0)
        self.assertEqual((printer.image, printer.states), (printer.stock, printer.original))

    def test_a_board_reporting_qidis_version_is_read_since_the_earlier_fix_reports_it_too(self):
        for superseded in (None, -1):
            with self.subTest(superseded=superseded):
                paths, printer, reporter = self.fixture(superseded=superseded)
                self.assertEqual(printer.manifest['thr']['superseded'][-1]['version'],
                                 printer.manifest['thr']['stock_version'])
                if superseded is not None:
                    self.qidi_image_in_update(paths, printer)
                self.assertEqual(self.script(paths, printer, reporter, 'restore'), 0)
                self.assertEqual((printer.image, printer.transfers), (printer.stock, int(superseded is not None)))
                self.assertEqual(printer.states, printer.original)

    def test_a_board_on_the_earlier_valve_oil_build_is_restored_or_updated(self):
        for action in ('status', 'restore', 'install'):
            with self.subTest(action=action):
                paths, printer, reporter = self.fixture(superseded=-3)
                earlier = printer.manifest['thr']['superseded'][-3]['version']
                self.assertEqual(earlier, '02.02.01.08-valve-oil.2')
                self.assertEqual(self.script(paths, printer, reporter, action), 0)
                self.assertIn(earlier, reporter.stream.getvalue())
                image = {'status': harness.earlier_thr_image(printer.stock, printer.manifest['thr'], -3),
                         'restore': printer.stock, 'install': OPEN_IMAGE}[action]
                self.assertEqual((printer.image, printer.transfers, printer.states),
                                 (image, int(action != 'status'), printer.original))

    def test_a_restore_that_falls_back_has_written_qidis_image(self):
        paths, printer, reporter = self.fixture(patched=True, failure='fell-back')
        self.qidi_image_in_update(paths, printer)
        self.assertEqual(self.script(paths, printer, reporter, 'restore'), 0)
        self.assertEqual((printer.image, printer.states), (printer.stock, printer.original))

    def qidi_image_in_update(self, paths, printer):
        update = paths.printer_data_root.parent / 'update'
        update.mkdir()
        (update / 'QD_MAX4_THR_02.02.01.08_20260303.bin').write_bytes(printer.stock)

    def test_cancelled_unsafe_or_automatic_runs_never_touch_the_printer(self):
        for case in ('cancel', 'printing', 'chamber-hot', 'automatic'):
            with self.subTest(case=case):
                paths, printer, reporter = self.fixture(patched=True)
                self.qidi_image_in_update(paths, printer)
                printer.state = 'printing' if case == 'printing' else 'standby'
                printer.targets['heater_generic chamber'] = 60 if case == 'chamber-hot' else 0
                if case == 'cancel':
                    self.assertEqual(self.script(paths, printer, reporter, 'restore', answer='flash\n'), 1)
                else:
                    with self.assertRaises(thr_firmware.ThrFirmwareError):
                        self.script(paths, printer, reporter, 'restore',
                                    **({'environ': {LOCK_HELD_ENV: '1'}} if case == 'automatic' else {}))
                self.assertEqual((printer.service_changes, printer.tool_runs, printer.states), (0, 0, printer.original))
                printer.state, printer.targets['heater_generic chamber'] = 'standby', 0
                self.assertEqual(self.script(paths, printer, reporter, 'restore'), 0)
                self.assertEqual(printer.image, printer.stock)

    def test_restore_goes_ahead_while_klipper_is_stopped(self):
        for klipper, after in itertools.product(('error', 'shutdown'), ('ready', 'error')):
            with self.subTest(klipper=klipper, after=after):
                # A THR that doesn't connect stops Klipper, and the restore can still reach its bootloader.
                paths, printer, reporter = self.fixture(patched=True)
                self.qidi_image_in_update(paths, printer)
                printer.klipper = klipper

                def restored(kwargs, after=after):
                    printer.klipper = after
                printer.on_transfer = restored
                self.assertEqual(self.script(paths, printer, reporter, 'restore'), 0)
                self.assertEqual((printer.image, printer.transfers, printer.states),
                                 (printer.stock, 1, printer.original))
                self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())
                output = reporter.stream.getvalue()
                self.assertIn("Klipper is stopped (mcu 'THR': Unable to connect)", output)
                self.assertEqual("Klipper is still stopped (mcu 'THR': Unable to connect)." in output,
                                 after == 'error')

    def test_a_stopped_klipper_starts_only_a_restore(self):
        for case in ('install', 'starting', 'no-answer'):
            with self.subTest(case=case):
                paths, printer, reporter = self.fixture(patched=case != 'install',
                                                        failure='no-answer' if case == 'no-answer' else None)
                self.qidi_image_in_update(paths, printer)
                printer.klipper = 'startup' if case == 'starting' else 'error'
                with self.assertRaises(thr_firmware.ThrFirmwareError) as raised:
                    self.script(paths, printer, reporter, 'install' if case == 'install' else 'restore')
                self.assertEqual((printer.transfers, printer.states), (0, printer.original))
                self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())
                if case == 'no-answer':
                    # The THR didn't answer, so nothing is written, and the services run again.
                    self.assertEqual(printer.tool_runs, 1)
                    self.assertRegex(raised.exception.message, r'see recovery files: \S+\. THR firmware was not changed\.$')
                else:
                    self.assertEqual((printer.service_changes, printer.tool_runs), (0, 0))

    def test_install_puts_valve_oils_image_back_after_a_restore(self):
        paths, printer, reporter = self.fixture(patched=True)
        self.qidi_image_in_update(paths, printer)
        self.assertEqual(self.script(paths, printer, reporter, 'restore'), 0)
        self.assertEqual(self.script(paths, printer, reporter, 'install'), 0)
        self.assertEqual(protocol.digest(printer.image), printer.manifest['thr']['patched_sha256'])
        transfers = printer.transfers
        self.assertEqual(self.script(paths, printer, reporter, 'install'), 0)
        self.assertEqual(printer.transfers, transfers)

    def test_an_unfinished_restore_is_finished_as_a_restore(self):
        paths, printer, reporter = self.fixture(patched=True, failure='interrupt', rescue='fail')
        self.qidi_image_in_update(paths, printer)
        marker = paths.printer_data_root / THR_RECOVERY_MARKER
        with self.assertRaises(KeyboardInterrupt):
            self.script(paths, printer, reporter, 'restore')
        self.assertTrue(json.loads(marker.read_text())['rescue']['restore'])
        printer.failure, printer.rescue = None, 'patched'
        with self.patched_profiles(printer):
            self.assertEqual(thr_firmware.finish_pending(paths=paths, reporter=reporter, **harness.seams(printer)),
                             thr_firmware.FLASHED)
        self.assertEqual((printer.image, marker.exists()), (printer.stock, False))
        # The rescue unit the write needed goes with the next run on a printer without Valve Oil.
        self.assertTrue((thr_firmware.SYSTEMD_DIR / thr_firmware.RESCUE_UNIT).exists())
        self.assertEqual(self.script(paths, printer, reporter, 'restore'), 0)
        self.assertEqual(printer.transfers, 1)
        self.assertFalse((thr_firmware.SYSTEMD_DIR / thr_firmware.RESCUE_UNIT).exists())

    def test_thr_firmware_takes_status_install_and_restore(self):
        from installer.runtime.cli import parse_args
        for action in ('status', 'install', 'restore'):
            self.assertEqual(parse_args(['thr-firmware', action]).box_action, action)
        for argv in (['thr-firmware'], ['thr-firmware', 'rescue'], ['thr-firmware', 'restore', '--box', '1']):
            with self.subTest(argv=argv), self.assertRaises(SystemExit), \
                    contextlib.redirect_stderr(io.StringIO()):
                parse_args(argv)


class SerialMainboardFlowTests(unittest.TestCase):
    """The Smart 5's mainboard, which the THR's tool, record, and boot rescue flash through mainboard-firmware.sh and an
    install's delivery."""
    NAME = 'smart5-mcu-valve-oil-v1.json'

    # The manifest's earlier builds
    EARLIER = {0: '02.01.01.110-valve-oil.1', 1: '02.01.01.110-valve-oil.2'}

    def fixture(self, *, earlier=None, **kwargs):
        """earlier: the one of EARLIER the mainboard runs."""
        manifest, stock, boot = harness.synthetic_manifest(self.NAME)
        sources = {name: (REPO_ROOT / name).read_text() for name in (
            'installer/system/vo_thr_catch.py', 'installer/system/vo_thr_catch.c', 'firmware/thr-02.02.01.08.json',
            'firmware/thr-02.02.01.09.json', 'firmware/max4-mcu-valve-oil-v1.json')}
        paths, reporter = harness.printer_home(
            'serial-mainboard-', config={'printer.cfg': '[mcu]\nserial: /dev/ttyS1\n'},
            firmware=harness.qidi_firmware('01.01.02.01', 'S5_SOC_'),
            bundle={'scripts/flash_thr_firmware.py': '# the Printer fake answers for the tool', **sources,
                    'firmware/' + self.NAME: json.dumps(manifest)})
        printer = Printer(manifest, stock, boot, **kwargs)
        printer.profile = replace(protocol.thr_bootloaders.SMART5_MAINBOARD, sha256=protocol.digest(boot))
        printer.patched = patch_mcu(stock, manifest)
        if earlier is not None:
            printer.image = harness.earlier_mainboard_image(stock, manifest['mcu']['superseded'][earlier], earlier)
        units = paths.printer_data_root.parent / 'systemd'
        units.mkdir()
        profiles = protocol.thr_bootloaders
        for target, name, value in (
                (thr_firmware, 'SYSTEMD_DIR', units), (thr_firmware, 'CATCH_SCRIPT', units / 'vo_thr_catch.py'),
                (thr_firmware, 'CATCH_BINARY', units / 'vo_thr_catch'),
                (thr_firmware, 'GENERATOR', units / 'system-generators/vo-thr-catch'),
                (profiles, 'MAINBOARD_PROFILES', {printer.profile.sha256: printer.profile}),
                (profiles, 'ADMITTED_BOOTLOADERS', frozenset((printer.profile.sha256,)))):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        return paths, printer, reporter

    def run_script(self, paths, printer, reporter, action, answer='FLASH\n', **kwargs):
        return mainboard_firmware.run_mainboard_firmware(
            paths=paths, reporter=reporter, action=action, input_stream=io.StringIO(answer),
            **harness.seams(printer), **kwargs)

    def test_install_and_restore_flash_only_when_needed(self):
        paths, printer, reporter = self.fixture()
        self.assertEqual(self.run_script(paths, printer, reporter, 'install', answer='no\n'), 1)
        self.assertEqual((printer.transfers, printer.stops), (0, 0))
        self.assertEqual(self.run_script(paths, printer, reporter, 'install'), 0)
        self.assertEqual(printer.image, printer.patched)
        self.assertEqual(printer.states, printer.original)
        self.assertEqual(self.run_script(paths, printer, reporter, 'install'), 0)
        self.assertEqual(printer.transfers, 1)
        self.assertEqual(self.run_script(paths, printer, reporter, 'status'), 0)
        # QIDI's image is rebuilt from what the mainboard holds, so a restore needs no backup.
        for backup in (paths.printer_data_root / '.vo_mainboard_firmware_backups').glob('mainboard-*/*/application.bin'):
            backup.unlink()
        self.assertEqual(self.run_script(paths, printer, reporter, 'restore'), 0)
        self.assertEqual((printer.image, printer.transfers), (printer.stock, 2))
        self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())
        output = reporter.stream.getvalue()
        self.assertIn("Valve Oil's mainboard firmware (02.01.01.110-valve-oil.3)", output)
        self.assertNotIn('THR', output)

    def test_the_earlier_build_is_replaced_or_restored_with_no_backup_of_qidis_image(self):
        for earlier, (action, confirmed) in itertools.product(
                self.EARLIER, (('install', False), ('install', True), ('restore', False))):
            with self.subTest(earlier=self.EARLIER[earlier], action=action, confirmed=confirmed):
                paths, printer, reporter = self.fixture(earlier=earlier)
                self.assertEqual(self.run_script(paths, printer, reporter, 'status'), 0)
                self.assertIn(f"an earlier build of Valve Oil's mainboard firmware ({self.EARLIER[earlier]})",
                              reporter.stream.getvalue())
                delivery = ({'pinned': board_images.pinned_for_installed_printer(paths, 'mcu'), 'outcomes': {}}
                            if confirmed else {})
                self.assertEqual(self.run_script(paths, printer, reporter, action, confirmed=confirmed, **delivery), 0)
                self.assertEqual(printer.image, printer.patched if action == 'install' else printer.stock)
                # The transfer falls back to QIDI's image, made again from the earlier build.
                self.assertEqual(printer.transfer_backups, [protocol.digest(printer.stock)])
                self.assertEqual(printer.states, printer.original)
                self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())

    def test_an_interrupted_update_from_the_earlier_build_is_finished_or_goes_back_to_qidis(self):
        for earlier, ending in itertools.product(self.EARLIER, ('patched', 'stock')):
            with self.subTest(earlier=self.EARLIER[earlier], ending=ending):
                paths, printer, reporter = self.fixture(earlier=earlier, failure='interrupt', rescue=ending)
                with self.assertRaises(KeyboardInterrupt):
                    self.run_script(paths, printer, reporter, 'install')
                printer.failure = None
                self.run_script(paths, printer, reporter, 'rescue')
                self.assertEqual(printer.image, getattr(printer, ending))
                self.assertFalse((paths.printer_data_root / THR_RECOVERY_MARKER).exists())
        # One an earlier release left while it wrote its own build ends on QIDI's image.
        manifest = json.loads((REPO_ROOT / 'firmware' / self.NAME).read_text())
        self.assertEqual([entry['version'] for entry in manifest['mcu']['superseded']], list(self.EARLIER.values()))
        for entry, packet, at_boot in itertools.product(manifest['mcu']['superseded'], (None, 3), (False, True)):
            earlier = entry['sha256']
            _, wanted = protocol.rescue_plan(earlier, manifest, {'image_sha256': earlier, 'next_packet': packet},
                                             verified=False, at_boot=at_boot)
            self.assertEqual(wanted, manifest['mcu']['stock_sha256'])

    def test_an_installs_delivery_flashes_without_a_prompt_and_asks_for_no_calibration(self):
        paths, printer, reporter = self.fixture()
        pinned = board_images.pinned_for_installed_printer(paths, 'mcu')
        outcomes = {}
        self.assertEqual(self.run_script(paths, printer, reporter, 'install', answer='', confirmed=True, pinned=pinned,
                                         outcomes=outcomes), 0)
        self.assertEqual((outcomes['mcu'][0], printer.image), (thr_firmware.FLASHED, printer.patched))
        self.assertNotIn('input shaper', reporter.stream.getvalue())
        self.assertEqual(list(paths.printer_data_root.glob('logs/*shaper*')), [])

    def test_a_flash_stopped_half_way_is_finished_by_the_boot_rescue_on_the_mainboards_port(self):
        paths, printer, reporter = self.fixture(failure='interrupt')
        with self.assertRaises(KeyboardInterrupt):
            self.run_script(paths, printer, reporter, 'install')
        marker = paths.printer_data_root / THR_RECOVERY_MARKER
        record = json.loads(marker.read_text())
        self.assertEqual((record['board'], record['phase']), ('mcu', 'programming'))
        # The boot unit and the generator reach the mainboard's port, not the THR's.
        unit = (thr_firmware.SYSTEMD_DIR / thr_firmware.RESCUE_UNIT).read_text()
        self.assertIn(f'ExecStartPre=-+/usr/bin/python3 -I -S {thr_firmware.CATCH_SCRIPT} /dev/ttyS1\n', unit)
        self.assertEqual(thr_firmware.GENERATOR.read_text().count(' --early /dev/ttyS1 <'), 2)
        self.assertIn('finishes the mainboard firmware', thr_firmware.pending_step(paths))
        # Nothing else runs until it is finished, and rescue finishes it as the boot unit does.
        with self.assertRaisesRegex(InstallerError, "board firmware flash didn't finish"):
            ensure_no_recovery_sentinel(paths.recovery_sentinel_path)
        printer.failure = None
        self.assertEqual(self.run_script(paths, printer, reporter, 'rescue'), 0)
        self.assertEqual((printer.rescues, printer.image, marker.exists()), (['programming'], printer.patched, False))
        self.assertIn('The mainboard firmware is finished and verified.', reporter.stream.getvalue())
        self.assertEqual(self.run_script(paths, printer, reporter, 'rescue'), 0)
        self.assertIn('Nothing to rescue', reporter.stream.getvalue())

    def test_an_image_klipper_cant_connect_to_goes_back_to_qidis_at_the_next_power_on(self):
        paths, printer, reporter = self.fixture()

        def silent(kwargs):
            printer.klipper, printer.stopped_message = 'error', "mcu 'mcu': Unable to connect"
        printer.on_transfer = silent
        with self.assertRaisesRegex(InstallerError, "puts QIDI's mainboard firmware back"):
            self.run_script(paths, printer, reporter, 'install')
        self.assertEqual(json.loads((paths.printer_data_root / THR_RECOVERY_MARKER).read_text())['phase'], 'programming')

    def test_the_boot_catch_opens_the_port_it_is_given(self):
        opened = []

        def chown(device, group):
            opened.append(device)
            raise OSError('stop before the port')
        record = Path(self.fixture()[0].printer_data_root / 'catch.json')
        for arguments, device in (([], '/dev/ttyS4'), (['/dev/ttyS1'], '/dev/ttyS1'), (['--early', '/dev/ttyS1'], '/dev/ttyS1')):
            with patch.object(vo_thr_catch, 'CATCH', str(record)), patch.object(vo_thr_catch, 'PID', str(record) + '.pid'), \
                    patch.object(vo_thr_catch.shutil, 'chown', side_effect=chown), \
                    patch.object(vo_thr_catch, 'elapsed', return_value=1.0), \
                    patch.object(vo_thr_catch.sys, 'argv', ['vo_thr_catch.py', *arguments]):
                previous = signal.getsignal(signal.SIGTERM)
                try:
                    vo_thr_catch.main()
                finally:
                    signal.signal(signal.SIGTERM, previous)
            record.unlink()
            self.assertEqual(opened.pop(), device)
