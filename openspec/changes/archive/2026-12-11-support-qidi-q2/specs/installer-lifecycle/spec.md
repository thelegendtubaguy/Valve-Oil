## MODIFIED Requirements

### Requirement: Firmware-gated ownership
The installer SHALL identify the printer from its detected supported firmware, select one complete baseline for that firmware, and change only recognized stock state or state proven to be installer-owned. Each supported firmware key SHALL belong to exactly one printer in `installer/package.yaml`. A firmware key SHALL be the SOC version, prefixed with the printer's firmware key prefix when the printer declares one, and every firmware a printer with a prefix lists SHALL carry it.

#### Scenario: Supported firmware selects one baseline
- **WHEN** installation starts on firmware declared for a printer in `installer/package.yaml`
- **THEN** exactly one complete firmware-scoped variant is selected for every required target
- **AND** configuration, managed-source expectations, and stock snapshots come from that printer's baseline
- **AND** the managed macro tree is the common Valve Oil macros plus that printer's macro folder, which provides the same macro names on every printer and no file that the common macros also provide

#### Scenario: Preflight checks only what every printer has
- **WHEN** preflight checks the stock configuration
- **THEN** it requires `config/printer.cfg`, its `[save_variables]` section, and its `[include klipper-macros-qd/*.cfg]` line, however the firmware splits its macros into files
- **AND** a stock macro file that one of the firmware's guarded patches changes refuses the install when it is missing

#### Scenario: Firmware naming another printer is refused
- **WHEN** the firmware manifest's SOC file name does not carry the model prefix of a printer that lists the detected firmware under its key
- **THEN** the firmware is treated as unsupported

#### Scenario: Printers sharing a SOC version are told apart by the SOC file name
- **WHEN** two printers ship the same SOC version and the firmware manifest's SOC file name carries one printer's model prefix
- **THEN** the installer uses that printer's firmware key, baseline, and macro folder
- **AND** installed state, backups, and source-patch records carry that key

#### Scenario: A known printer on firmware the release doesn't list
- **WHEN** the firmware manifest's SOC file name carries a printer's model prefix and its version is one that printer doesn't list
- **THEN** the firmware is treated as unsupported, and the refusal names the printer, the QIDI firmware it runs, and the QIDI firmware the release supports on it
- **AND** when that firmware is older than the printer's target firmware, the refusal says to update the printer to the target firmware with QIDI's update on its touchscreen first, then install Valve Oil again, and otherwise that a newer release may support it
- **AND** an automatic update or **Update now** whose installer run stops on it reports that refusal as the reason it failed

#### Scenario: A shared SOC version without a SOC file name is refused
- **WHEN** the firmware manifest has no SOC file name and its version is declared for more than one printer
- **THEN** the firmware is treated as unsupported

#### Scenario: Invalid admission fails before unsafe work
- **WHEN** firmware is unreadable or unsupported
- **THEN** the operation fails before reading installed state, creating a backup, or writing live files
- **AND** incomplete or ambiguous baseline data or an unclassifiable managed target fails before backup or mutation
- **AND** unowned live content is preserved

#### Scenario: Legacy installation is migrated conservatively
- **WHEN** legacy Valve Oil markers exist without valid installer state
- **THEN** migration requires an idle printer and a validated stock snapshot for the detected firmware
- **AND** vendor-managed, user-specific, and sensitive configuration remains preserved

### Requirement: Installs bring USB Boxes to the bundled Box firmware
After the rest of an install or update, including one run with `--yes` and the install an automatic update runs for a new release, the installer SHALL run the `box-firmware.sh install` flow for every configured USB Box without the `FLASH` prompt. An enrolled printer's update check SHALL run the same flow when a configured USB Box is not on the bundled firmware. Dry runs, uninstall, restore, and update checks on a printer that is not enrolled MUST NOT flash Box firmware.

#### Scenario: Install flashes Boxes that need it
- **WHEN** an install finishes on an idle printer with zero heater targets and a USB Box on QIDI's stock firmware or an earlier build of this project
- **THEN** that Box is backed up, flashed with the bundled firmware, and verified by readback without a question, Boxes already current are not flashed again, and previously active services are restored

#### Scenario: Automatic update installs a release
- **WHEN** an automatic update installs a new release on an idle printer with a USB Box that needs the bundled firmware
- **THEN** that Box is flashed and verified as for an install, and the automatic-update timer is running again afterward

#### Scenario: Update check finds a Box connected since the last release
- **WHEN** an enrolled printer's update check finds the release already installed and a configured USB Box on QIDI's stock firmware that `box-firmware.sh restore` did not put there
- **THEN** that Box is flashed and verified as for an install
- **AND** when that attempt stops before any write, later checks don't stop services for that Box again until it reports another version or another release is installed, and the waiting work says the next install tries again

#### Scenario: Automatic update finds a Box captured as unsupported
- **WHEN** an automatic update installs a release and the newest capture of a USB Box found a bootloader or application that release still does not admit
- **THEN** that Box is skipped without stopping services or capturing it again, and the output names the earlier capture's summary and where to open a support issue
- **AND** once a release admits what the capture found, the next automatic update that installs it flashes that Box

#### Scenario: Automatic updates and dry runs
- **WHEN** an update check finds the release already installed and every configured USB Box current or restored by the operator, or the printer is not enrolled, or the installer runs with `--dry-run`
- **THEN** no Box serial session, reset, or programming occurs

#### Scenario: A printer whose Box firmware isn't managed
- **WHEN** `box-firmware.sh` runs on a printer whose target firmware no Box manifest pins, identified by its SOC file name on any firmware version or, without a readable firmware manifest, by the firmware recorded at install
- **THEN** it stops before any Box serial session or service change and says Valve Oil doesn't read or flash that printer's Box
- **AND** an install's dry run says the same when Boxes are configured, and the USB installer's time estimate adds no time for Boxes

### Requirement: Install from a USB drive on the touchscreen
Each release SHALL publish one USB drive image that an operator extracts to a USB drive and starts from the touchscreen of any supported printer, without SSH or a network, from QIDI's app's offline update or from the VO screen. It SHALL run the package's install on the touchscreen with the same firmware gate, printer-state checks, backup, rollback, and firmware safeguards as an install started over SSH, and SHALL return the touchscreen to the app the operator chose when the operator quits.

#### Scenario: First install from USB
- **WHEN** an operator starts the USB installer on a supported printer without Valve Oil and confirms the summary
- **THEN** the printer ends with the same installed state as an SSH install with the same answers, and the finish screen says what to do next

#### Scenario: Valve Oil takes the touchscreen when QIDI's app restarts
- **WHEN** QIDI's app has installed the drive's package and restarted
- **THEN** the touchscreen shows Valve Oil's starting screen within seconds, before the bundle is unpacked or Klipper is ready, and keeps showing Valve Oil's screens until the operator quits or the run ends
- **AND** QIDI's app starts again when the starting screen can't be drawn, or when the installer ends or never starts without having taken the app over

#### Scenario: Started from the VO screen
- **WHEN** an operator starts the USB installer from the VO screen
- **THEN** the drive's release runs the installer without QIDI's app or its package install, and QIDI's update folder is left as it was
- **AND** the touchscreen shows Valve Oil's starting screen from the moment the VO screen stops until the installer draws its own
- **AND** when the drive's bundle doesn't match its zip's pin, or the installer never takes the touchscreen over, nothing is installed, the VO screen starts again and says why, and the log is on the drive

#### Scenario: One drive for every printer
- **WHEN** the same drive is plugged into a Max 4, a Plus 5, a Smart 5, or a Q2
- **THEN** that printer's offline update page, and its VO screen, offer only the Valve Oil package for that printer

#### Scenario: The Q2's smaller touchscreen
- **WHEN** the USB installer runs on a Q2, whose framebuffer is 480x272
- **THEN** each screen is the 800x480 screen shrunk by 9/16 to 450x270 and centred, without QR codes, and a tap lands on the button drawn under it
- **AND** a screen left untouched for 10 minutes ends the session without choosing any of its buttons, changes nothing more, and returns the touchscreen to QIDI's app

#### Scenario: The installer's screen can't be used
- **WHEN** the installer's first screen can't be drawn with its buttons, or touches can't be read
- **THEN** the installer changes nothing, says why in its log on the drive, and returns the touchscreen to QIDI's app

#### Scenario: A touchscreen of another size
- **WHEN** the hand-off starts on a printer whose framebuffer is of a size or pixel format the screens aren't drawn for, such as a turned 272x480
- **THEN** the launcher stops before it grants sudo, unpacks the bundle, or starts the installer, and removes the hand-off package's record, the copied bundle, and the hand-off's status file
- **AND** its log on the drive gives the screen size, says to install over SSH, and says nothing was changed when the hand-off put the files of QIDI's update folder back, or that the folder was left empty when it didn't
- **AND** QIDI's app keeps the touchscreen

#### Scenario: Printer already has Valve Oil
- **WHEN** an operator starts the USB installer on a printer with Valve Oil installed
- **THEN** the first screen shows the installed version and the drive's version, and offers updating with the install's current settings

#### Scenario: Unsupported firmware or busy printer
- **WHEN** the printer's firmware is unsupported, a print is running or paused, or a heater has a target
- **THEN** the installer changes nothing in the package's managed state, says why on the touchscreen, and returns the touchscreen to the app the operator chose when the operator quits

#### Scenario: Install finishes
- **WHEN** a USB install finishes
- **THEN** the log is on the drive before the finish screen shows, and the printer restarts when the drive is taken out or the operator chooses to restart with it in
- **AND** when the printer wouldn't start again, the touchscreen says it wasn't restarted and what was found, checks again when the operator taps Try again, and returns the touchscreen to the app the operator chose without restarting when the operator quits

#### Scenario: Install stops
- **WHEN** a USB install stops with an error
- **THEN** the touchscreen names the step and the error, and says what the install left: nothing changed when it stopped before writing anything, everything put back when its rollback restored the files it wrote, or Valve Oil installed with the step left to run again when it stopped after its state was written

#### Scenario: Older supported firmware with no network
- **WHEN** a USB install runs on a printer whose QIDI firmware the release updates from and the printer has no network
- **THEN** the QIDI firmware update uses the package on the drive once it matches the pinned size and SHA-256, and the install continues as it would after a downloaded update

#### Scenario: A board is not admitted
- **WHEN** a new install from USB finds a board the release does not admit
- **THEN** nothing is installed, and the touchscreen names the board and, on the other printers, shows the printer-support issue link, filled in as an SSH install's is, as a code a phone can scan
- **AND** on the Q2, which shows no code, it says the link is in the log on the drive

#### Scenario: A touchscreen the screens are drawn for
- **WHEN** the USB installer starts on a touchscreen of 800x480, upright or turned, or on the Q2's 480x272
- **THEN** it runs there, and on the Q2's the screens are shrunk to fit

#### Scenario: Older firmware the release doesn't update from
- **WHEN** the USB installer starts on a printer whose QIDI firmware is older than the printer's target firmware and isn't one the release lists, such as a Q2 on `01.01.03.02`, whether or not QIDI's Offline Update emptied the update folder
- **THEN** nothing is installed, and the touchscreen names the firmware the printer runs and the firmware the release supports on it, and says to update the printer to the target firmware with QIDI's update first, then run the drive again

### Requirement: The touchscreen shows the install
From a non-dry-run install or update's first board read until it ends, the installer SHALL hold QIDI's touchscreen app stopped and show a Valve Oil install screen on the panel, and SHALL start the app again when the install ends unless a board or installer operation needs recovery or a QIDI firmware update it started has taken the app over.

#### Scenario: An install on an idle printer
- **WHEN** an install or update, automatic ones included, begins with the touchscreen app running and no print running or paused and no heater on
- **THEN** a watcher that starts the app if the installer ends without doing so is armed before the app is stopped, and the panel shows the install screen before the boards are read
- **AND** restarts of the app that install steps ask for wait, and the app starts once when the install ends, whether it succeeded or failed

#### Scenario: The install starts a QIDI firmware update
- **WHEN** the firmware update the install starts stops the app and shows its own screen
- **THEN** neither the install nor its watcher starts the app, which the update starts when it ends
- **AND** when the update ends without changing anything and the install carries on for the current firmware, the install holds the app and shows its screen again

#### Scenario: A board needs recovery
- **WHEN** the install ends, or its process ends, with a board or installer recovery record present
- **THEN** the app stays stopped, as an unverified board write requires, and the panel says the install didn't finish

#### Scenario: The touchscreen isn't taken
- **WHEN** the run is a dry run, a print is running or paused, a heater is on, the app isn't running, or sudo or the watcher can't be started
- **THEN** the app is left as it was and no screen is drawn
- **AND** the install a QIDI firmware update runs leaves the app stopped under the update's own screen, holding its restarts for the update to start the app

#### Scenario: The Q2's smaller touchscreen
- **WHEN** an install or update holds the touchscreen of a Q2, whose framebuffer is 480x272
- **THEN** the install screen is drawn shrunk to fit it, as the USB installer's screens are
- **AND** QIDI's touchscreen images are not replaced with the still images

#### Scenario: A touchscreen the screens aren't drawn for
- **WHEN** an install or update runs on a printer whose framebuffer is of a size or pixel format the screens aren't drawn for
- **THEN** no install screen is drawn on it, and the install goes on
- **AND** QIDI's touchscreen images are not replaced with the still images, and images an earlier install replaced stay as they are with their restoration

### Requirement: The touchscreen shows install progress
While an install or update holds the touchscreen, whether started from a USB drive, over SSH, or as an automatic update, the screen SHALL show the current step by name, its place among the run's steps, the elapsed time, and how the run was started, with system changes and each board firmware flash as steps of their own.

#### Scenario: Box firmware is flashed
- **WHEN** a touchscreen install flashes a USB Box
- **THEN** the screen names that Box's firmware as the current step for as long as the flash runs

#### Scenario: Automatic update
- **WHEN** an automatic update holds the touchscreen
- **THEN** the screen says the printer is updating itself, from which version to which, and shows the current step

#### Scenario: A touchscreen the screens aren't drawn for
- **WHEN** an install or update holds the touchscreen of a printer whose framebuffer is of a size or pixel format the screens aren't drawn for
- **THEN** no progress screen is drawn on it, and the install goes on

### Requirement: Valve Oil's boot screen
An install SHALL replace QIDI's boot logo with Valve Oil's in a boot partition of the reviewed layout, and SHALL play Valve Oil's boot animation from early in the boot until QIDI's touchscreen app runs. Uninstall SHALL put QIDI's boot logo back.

#### Scenario: A boot partition of the reviewed layout
- **WHEN** an install finds an Android boot image whose id matches its parts and whose resource image holds `logo.bmp` and `logo_kernel.bmp` as full-screen 24-bit BMPs
- **THEN** the partition is saved and its copy verified, both logos are replaced with Valve Oil's in their stored geometry, the id is recomputed, only those blocks are written, logos before the header, and the partition is read back
- **AND** the kernel, the device tree, and every other byte are unchanged
- **AND** a readback that doesn't match writes QIDI's bytes back and the install goes on

#### Scenario: Any other boot partition
- **WHEN** the boot partition doesn't hold such an image
- **THEN** nothing is written, and the install says it kept QIDI's boot logo and why

#### Scenario: Uninstall
- **WHEN** Valve Oil is uninstalled and the partition holds what Valve Oil wrote
- **THEN** QIDI's bytes are written back from the saved partition and verified, and the record and the saved partition are removed
- **AND** a partition changed since Valve Oil wrote it is left as it is

#### Scenario: The boot animation
- **WHEN** the printer boots with the animation installed
- **THEN** it plays from shortly after local file systems are mounted until a touchscreen app process exists, at most 2 minutes, and ends on its first frame, which is the boot logo
- **AND** it draws nothing while a QIDI firmware update or an install shows its own screen, or when the touchscreen app already runs

#### Scenario: The Q2's 480x272 boot screen
- **WHEN** the boot partition's logos are 480x272 and the framebuffer is 480x272, or 800x480 upright or turned
- **THEN** both logos are replaced with Valve Oil's 800x480 logo shrunk by 9/16 to 450x270 and placed at (15, 1), with the margins in its top-left colour, as the installer's screens are drawn on a 480x272 panel, in the stored header, row order, and colour order
- **AND** where the logos' resource entries carry the SHA-1 of their data, those hashes are rewritten for the new logos after the logos are written and before the id, and the device tree's entry is left as it is
- **AND** on a 480x272 framebuffer the boot animation plays shrunk the same way, each frame showing what shrinking the whole frame gives

#### Scenario: A boot partition write that fails or is interrupted
- **WHEN** an install or uninstall writes the boot partition
- **THEN** the saved partition is synced to disk, and a record of what is being written is marked pending before the first block is written, until the partition reads back as written
- **AND** a write or readback that fails writes the same blocks back as they were, reads them back, and puts the record back as it was, and a first install put back so removes its saved partition
- **AND** when they can't be put back, or the write timed out and may still be running, the record stays pending, and the install or uninstall says the partition may be partly written and that running it again puts QIDI's back first
- **AND** the next install or uninstall that finds a pending record over a partition that holds neither QIDI's image nor the one being written puts QIDI's back from the saved partition, after checking its sha256 and length, and reads it back before going on; without a usable saved partition it leaves the partition as it is, names the record and where the saved partition should be, and says to put a copy of QIDI's partition there or delete the record to keep the partition as it is
- **AND** uninstall removes the saved partition only once the partition holds QIDI's bytes

#### Scenario: Boot images whose logos carry hashes
- **WHEN** the boot partition's logo entries carry hashes, as on the Q2
- **THEN** the logo is written only when the partition's sha256 is that of a boot image Valve Oil has checked, the boot image of Q2s that shipped with QIDI firmware `01.01.03.02`, or the record says Valve Oil wrote the partition as it is
- **AND** a Q2 whose factory boot image differs keeps QIDI's logo
- **AND** any other such image is left as it is, and the install says it kept QIDI's boot logo because the boot image isn't one Valve Oil has checked

#### Scenario: A screen of another size
- **WHEN** the boot partition's logos or the framebuffer are of a size other than 800x480, 480x800, and 480x272
- **THEN** the install keeps QIDI's boot logo and says why, as for any other boot partition
- **AND** the boot animation draws nothing on that framebuffer

### Requirement: Optional add-ons
The package SHALL let the operator install, update, and remove the add-ons pinned in `installer/package.yaml` (`addons:`) from Fluidd or `addons.sh`, changing nothing on the host but each add-on's directories under `~/vo-addons/`, its systemd unit, and, for an add-on that needs a kernel module QIDI's kernel lacks, its root-owned directory under `/usr/local/lib/vo-addons/`. Add-ons MUST NOT install system packages, change `printer_data/config`, or add Moonraker update-manager sections.

#### Scenario: An add-on installs offline into its own directories
- **WHEN** the operator installs an add-on while no print is running or paused and Klipper is not running G-code such as a calibration, whether or not a heater is on
- **THEN** its source, pinned wheels, and pinned source-only packages are verified against the manifest before anything is written, and it gets its own Python environment without pip under its directory
- **AND** pinned source-only packages are pure Python and are built offline after the wheels, with the setuptools pinned among the wheels
- **AND** its settings and identity are kept in a separate data directory that updates keep
- **AND** its unit is installed, enabled, and started, and the install succeeds only when the service stays running
- **AND** a new install that does not stay running is removed again except for its data

#### Scenario: A downloaded add-on installs only the pinned file
- **WHEN** the operator installs an add-on the manifest pins as a download
- **THEN** its file is not in the bundle, and the printer fetches it from the pinned https address
- **AND** nothing is installed unless the fetched file matches the pinned sha256
- **AND** an add-on without wheels gets no Python environment
- **AND** a release whose download fails leaves the installed build running and is reported without failing the install
- **AND** from a Debian package, only the files the add-on uses are extracted, and an install fails when the package lacks one

#### Scenario: An add-on's kernel modules load only on their kernel builds
- **WHEN** the operator installs an add-on whose manifest entry pins kernel modules
- **THEN** the install is refused before anything is written unless the running kernel is one of the builds `system_optimizations.zram_swap` lists, or one the add-on's `extra_kernel_versions` in `installer/package.yaml` adds
- **AND** the modules, verified against their pinned sha256, and the script that loads them are installed owned by root, outside the `qidi` user's directories
- **AND** the add-on's service runs that script as root before the add-on starts, and the script loads nothing on any other kernel build and waits for udev to set the new devices' permissions
- **AND** a missing or changed module or script is put back without rebuilding the add-on, and removal unloads modules nothing uses and deletes them

#### Scenario: Releases bring installed add-ons to their pinned builds
- **WHEN** install or update runs with an add-on installed whose build differs from the release's
- **THEN** the new build is staged completely before it replaces the installed one, and the previous build is put back if the new one does not stay running
- **AND** an add-on that fails to update is reported without failing the install
- **AND** an installed add-on already at the release's build is not rebuilt

#### Scenario: Add-ons from the earlier add-ons folder move
- **WHEN** install, update, or an `addons.sh` action runs with a package-owned add-on or its data still under `~/tltg-addons/`, where releases up to 26.11.18.1 installed them
- **THEN** each moves into `~/vo-addons/` with its service stopped, keeping its data, and its unit is rewritten for the new folder and started, without rebuilding the add-on
- **AND** a move that was interrupted is finished by the next one
- **AND** when the same add-on was installed again under `~/vo-addons/`, that install keeps running, the earlier program directory is deleted, and the earlier data is kept until the add-on is removed
- **AND** `~/tltg-addons/` is removed once nothing is left in it

#### Scenario: Installs made outside the package are left alone
- **WHEN** an add-on's unit exists without the package marker, or the add-on's own installer left its directories
- **THEN** the add-on is listed as installed outside Valve Oil, and install and remove refuse without changing anything

#### Scenario: Uninstall removes add-ons
- **WHEN** uninstall succeeds
- **THEN** every package-owned add-on is stopped and disabled, and its unit, directories, and data are removed

#### Scenario: Only one remote-access add-on is installed
- **WHEN** the operator installs OctoEverywhere while Obico is installed, by the package or otherwise, or Obico while OctoEverywhere is
- **THEN** the install is refused before anything is written, and the list names the add-on to remove first
- **AND** an add-on already installed still updates
- **AND** Tailscale and ZeroTier install alongside either

#### Scenario: Obico leaves the printer configuration alone
- **WHEN** Obico is installed and running
- **THEN** it does not add includes to `printer.cfg` or files to `printer_data/config`, and it streams video with the Raspberry Pi Debian 11 Janus build in its source
- **AND** without an H.264 encoder it sends camera frames to Janus only while Obico's server reports someone viewing the printer, and until that has been off for a minute
- **AND** a plugin release without the entry points the package's launcher replaces fails to start, so its install or update is rolled back

#### Scenario: Obico keeps its server and link across updates
- **WHEN** an update rebuilds Obico
- **THEN** its server address and account link are kept, while its Moonraker address, log path, and remote-access target are the package's
- **AND** `addons.sh relink obico [--server URL]` forgets the account link, sets the server when one is given, and restarts Obico so it can be linked again, and refuses any server that is not an http or https address before changing anything

#### Scenario: Tailscale runs without kernel or system changes
- **WHEN** Tailscale is installed and running
- **THEN** `tailscaled` runs as the `qidi` user with userspace networking, keeping its state and control socket in its data directory
- **AND** it needs no TUN device and changes no routes, firewall rules, or DNS settings
- **AND** an update keeps the printer's tailnet identity
- **AND** removing it logs the printer out of the tailnet before its identity is deleted

#### Scenario: ZeroTier runs as the qidi user on the package's tun module
- **WHEN** ZeroTier is installed and running
- **THEN** the package's `tun` module, built from the zram modules' kernel tree and configuration, provides `/dev/net/tun`, on those kernel builds and the ones `installer/package.yaml` adds for it
- **AND** `zerotier-one` runs as the `qidi` user with only `CAP_NET_ADMIN` and `CAP_NET_RAW`, keeping its identity, networks, and local API token in its data directory
- **AND** an update keeps the printer's ZeroTier identity and networks

#### Scenario: ZeroTier's tun module is tried one boot at a time on the Q2's kernel
- **WHEN** ZeroTier starts on a Q2, whose kernel is the zram modules' tree built without swap
- **THEN** each boot that loads the `tun` module is a trial, recorded in a load-attempt file before the module loads
- **AND** the file is deleted once ZeroTier is online on a network within an hour of the load
- **AND** while a file from an earlier boot remains, ZeroTier is not started, and its service log names the file to delete to try again

## ADDED Requirements

### Requirement: QIDI Q2 support
The installer SHALL admit QIDI Q2 firmware `01.01.03.04` as the Q2, under firmware key `q2-01.01.03.04`, with its stock snapshot, source-patch expectations, guarded-patch variants, and macro folder. It SHALL apply firmware and host fixes built for other printers to a Q2 only where that Q2's hardware, firmware image, bootloader, or kernel is recognized for them,.

#### Scenario: Q2 firmware selects the Q2 baseline
- **WHEN** installation starts on firmware `01.01.03.04` whose firmware manifest SOC file starts with `QD_Q2_SOC_`
- **THEN** the Q2 stock snapshot, the Q2 variant of every guarded patch, the Q2 `homing.py` source patch, and `installer/klipper/printers/q2/` are used
- **AND** a guarded patch with no Q2 variant leaves the Q2's value unchanged
- **AND** QIDI's Q2 `RESUME`, `PAUSE`, `CANCEL_PRINT`, `CUT_FILAMENT_1`, `MOVE_TO_TRASH`, `M106`, `M107`, `M84`, `homing_override`, `_lazy_home_inner`, `save_zoffset`, `set_zoffset`, `SHAPER_CALIBRATE`, `M603`, and `M604` are removed from `gcode_macro.cfg` by guarded deletions and provided by Valve Oil's macros and the Q2 compatibility file, its `filament_switch_sensor` is removed from `printer.cfg` as on the other printers, and uninstall puts them back

#### Scenario: The Q2's camera entry streams
- **WHEN** Moonraker's camera entry on a Q2 is QIDI's, named `Qidi` where the other printers' is `qidi`, with QIDI's snapshot-polling viewer
- **THEN** install switches its viewer to the MJPEG stream, and uninstall puts QIDI's viewer back, as on the other printers

#### Scenario: Q2 on older firmware is refused
- **WHEN** an install over SSH or from a USB drive, or an automatic update, runs on a Q2 on firmware `01.01.03.02`, which the release doesn't list and QIDI's Q2 package mirror doesn't hold
- **THEN** nothing is installed and QIDI's firmware isn't updated
- **AND** the installer says the Q2 runs `01.01.03.02`, that the release supports `01.01.03.04` on it, and to update the printer to `01.01.03.04` with QIDI's update on its touchscreen first, then install Valve Oil again

#### Scenario: Q2 stock macro names the other printers' library provides
- **WHEN** the common macros, the project's Q2 slicer packs, or QIDI's Q2 macros call a stock macro name that the Q2's stock configuration does not define
- **THEN** the Q2 macro folder's compatibility file defines it, so no call reaches a name nothing defines

#### Scenario: Q2 tree holds every common macro file
- **WHEN** install or update builds the Q2's managed macro tree
- **THEN** every common macro file, the RFID and BOX485 modules included, is installed as on the other printers

#### Scenario: Q2 boards and host fixes
- **WHEN** install, update, or a firmware tool runs on a Q2
- **THEN** its THR gets the FIFO fix built from QIDI's `02.02.01.08` image, the image the Q2 package carries
- **AND** the mainboard is not read or flashed, and the mainboard firmware tool stops on it without touching it
- **AND** USB Boxes are not read or flashed, and `box-firmware.sh` stops on it without touching them
- **AND** zram modules load only on a kernel build declared for them

#### Scenario: Privileged steps where sudo refuses the printer user
- **WHEN** a process's first authentication finds that `sudo -v` refuses the printer user outright and QIDI's second account `mks` exists with an `sh`, `bash`, or `dash` login shell
- **THEN** every privileged step of that process runs as `su mks -c '<the same sudo -S -p "" command>'`, with `mks`'s password written to stdin twice, once for `su` and once for `sudo`, and never on a command line
- **AND** the password is QIDI's default for `mks`, and a run that can ask asks once, in a prompt that names `mks`, when the default is refused
- **AND** a run that can't ask, including the reboot units, which start as the printer user with a clean environment, uses the default and fails where it needs root when the default is refused
- **AND** when `mks`'s own `sudo` also refuses, or its login shell is another, the run fails saying so, without asking for a password
- **AND** on a printer where `sudo` accepts the printer user, or no `mks` account exists, every privileged step runs as `sudo -S -p "" <command>` with the printer user's password on stdin once, and `su` is never run

#### Scenario: Q2 Box motion keeps QIDI's values
- **WHEN** install, update, or idle automatic-update repair runs on a Q2
- **THEN** no Box motion release default is saved

#### Scenario: The Q2's Fluidd nginx site
- **WHEN** install or update runs on a Q2 whose Fluidd nginx site names `/home/mks/fluidd`
- **THEN** the site is served as on the other printers
- **AND** uninstall restores QIDI's site byte for byte

#### Scenario: Taps from the Printer screen card on the Q2
- **WHEN** a Q2's touchscreen advertises 800x480 over its 480x272 framebuffer
- **THEN** the Printer screen service writes each tap at its framebuffer pixel, so it lands where the viewer pressed

#### Scenario: The Q2's 480x272 touchscreen
- **WHEN** an install, update, or boot runs on a Q2
- **THEN** Valve Oil's boot logo and boot animation are shown shrunk, as The Q2's 480x272 boot screen describes, and QIDI's touchscreen app images are left as they are
- **AND** the installer's screens are drawn shrunk to fit it, as Install from a USB drive on the touchscreen and The touchscreen shows the install describe
