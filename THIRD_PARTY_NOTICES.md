# Third-Party Notices

Except for the third-party material identified below, repository-authored content is licensed under the GNU General Public License version 3 only (`GPL-3.0-only`) in [`LICENSE`](LICENSE).

## GPL-3.0-only components

The full GPLv3 text is available in [`LICENSE`](LICENSE) and [`LICENSES/GPL-3.0-only.txt`](LICENSES/GPL-3.0-only.txt).

### Klipper

- Source: <https://github.com/Klipper3d/klipper>
- License: GPL-3.0-only
- Paths:
  - `installer/klipper/qidi/homing.py`
  - `installer/klipper/qidi/homing-sync-reset.py`
  - `installer/tests/fixtures/source-patches/01.01.06.04/homing-sync-reset.py`
  - `installer/klipper/extras/resonance_sweep.py` (adapted portions)
  - `installer/system/klipper_chelper/*.so`
  - `chelper/*.patch`
  - `klipper/` (upstream Klipper v0.14.0 with QIDI's Klipper changes and Valve Oil's port)
  - `firmware/thr-open/klipper.patch` and `firmware/thr-open/open-valve-oil.*.bin`

The installer payloads are modified QIDI/Klipper homing sources. `homing.py` was modified for QIDI Max 4 homing behavior and timing on 2026-07-26. `homing-sync-reset.py` carries the same modifications against the alternate QIDI source variant dated 2026-07-28. Copyright and licensing notices in those files remain in effect.

`installer/system/klipper_chelper/qidi_c_helper.so` is Klipper's C helper library built unmodified from commit `ca815f52c8420225f93f90698768a5c4714654a9`, byte for byte the library QIDI ships. `installer/system/klipper_chelper/c_helper.so` is the same code built with the patches in [`chelper/`](chelper/), backports of later upstream Klipper commits. [`scripts/build_klipper_chelper.py`](scripts/build_klipper_chelper.py) and [`chelper/README.md`](chelper/README.md) hold the steps that rebuild both.

`firmware/thr-open/open-valve-oil.*.bin` is Klipper's firmware for the toolhead board, built from commit `ca815f52c8420225f93f90698768a5c4714654a9` with `klipper.patch` and `qidi_thr.c`, which is Valve Oil's own. The release bundle carries both beside the image, with the build configuration. [`scripts/build_open_thr_firmware.py`](scripts/build_open_thr_firmware.py) rebuilds the image byte for byte, and [`firmware/thr-open/README.md`](firmware/thr-open/README.md) says how.

`klipper/` is upstream Klipper v0.14.0 (commit `c9559fa04`) with QIDI's GPL-3.0 Klipper sources for the Max 4 (01.01.07.01), Plus 5 and Smart 5 (01.01.02.01) merged in and modified for Valve Oil from 2026-11-22; [`klipper/README.md`](klipper/README.md) describes the changes. Copyright and licensing notices in its files remain in effect, and `klipper/COPYING` is Klipper's license text.

`resonance_sweep.py` adapts the sweeping resonance test from Klipper's `klippy/extras/resonance_tester.py` (Copyright (C) 2020-2024 Dmitry Butyugin) and the junction calculation from `klippy/toolhead.py` (Copyright (C) 2016-2024 Kevin O'Connor) on 2026-11-07, as credited in its header.

### Fluidd base configuration

- Source: <https://github.com/fluidd-core/fluidd-config>
- License: GPL-3.0-only
- Path: `config/fluidd.cfg`

### QIDI Fluidd box filament source

- Upstream: <https://github.com/fluidd-core/fluidd>
- License: GPL-3.0-only
- Path: `installer/tests/fixtures/fluidd_box_variables.js`

The fixture contains the unmodified minified `getVariables` getter, printer-store mutations, and QIDI Box card picker accessors extracted from the QIDI Max 4 firmware `01.01.07.01` Fluidd `v1.30.5` bundle `/home/qidi/fluidd/assets/index-DlFvHGAh.js`. Fluidd is distributed under GNU GPLv3.

### QIDI Moonraker metadata storage

- Upstream: <https://github.com/Arksine/moonraker>
- License: GPL-3.0-only
- Path: `installer/tests/fixtures/moonraker_metadata_storage.py`

The fixture contains the unmodified `MetadataStorage` class and metascan handler extracted from QIDI Max 4 Moonraker source captured on 2026-09-15. The enclosing module credits Copyright (C) 2020 Eric Callahan and distribution under GNU GPLv3. The fixture retains that attribution without the contact address; imports and service dependencies are supplied by the test harness.

### Moonraker MQTT component

- Upstream: <https://github.com/Arksine/moonraker>
- License: GPL-3.0-only
- Path: `installer/system/vo_moonraker_mqtt.py`

The file is Moonraker `v0.9.3`'s `moonraker/components/mqtt.py`, Copyright (C) 2021 Eric Callahan, distributed under GNU GPLv3, with the contact address left out of its copyright line. Valve Oil changed it on 2026-11-22: a header says where it comes from, and its `load_component` at the end loads a stand-in that connects nowhere when `moonraker.conf` has no `[mqtt]` section.

### Kalico

- Source: <https://github.com/KalicoCrew/kalico> (`klippy/extras/control_mpc.py` at `5ae413a4`)
- License: GPL-3.0
- Paths:
  - `klipper/klippy/extras/control_mpc.py`
  - `klipper/klippy/extras/mpc_calibrate.py`

Valve Oil wrote its MPC from Kalico's control law and calibration steps, starting 2026-12-22. `control_mpc.py`'s header says what differs.

### Shake&Tune

- Source: <https://github.com/Frix-x/klippain-shaketune> (main `354ee4b`, with fixes from open pull requests, forks, and v7.1.0)
- License: GPL-3.0
- Paths:
  - `installer/klipper/extras/shaketune.py`
  - `rust/vo-services/src/shaketune/`

Copyright (C) 2024 Félix Boisselier (Frix_x), distributed under GNU GPLv3. Valve Oil ported Shake&Tune's measurement commands to a Klipper module that streams accelerometer samples to a file, and its analysis to Rust, starting 2026-12-06. Each file's header says which upstream files it comes from and what changed.

### klipper-phase-correction

- Source: <https://github.com/tetsu97/klipper-phase-correction> (`f1fda5617af3b0f7cf6e26de6681c8fa03c2d6b7`, plugin 0.14.0)
- License: GPL-3.0
- Paths:
  - `klipper/klippy/chelper/phase_shift.c`
  - `installer/klipper/extras/phase_correction.py`
  - `rust/vo-services/src/phase_correction/`
  - `ui/src/components/tune/phase-math.ts`

Copyright (C) tetsu97, distributed under GNU GPLv3. Its correction model and calibration follow Prusa Research's Buddy firmware (<https://github.com/prusa3d/Prusa-Firmware-Buddy>, GPL-3.0). Valve Oil ported its step-timing correction to a filter in Valve Oil's Klipper step generator, its measurement commands to a Klipper module that streams accelerometer samples to a file, and its analysis to Rust, starting 2026-12-08. Each file's header says which upstream files it comes from and what changed.

### chopper-autotune

- Source: <https://github.com/anton-vinogradov/chopper-autotune> (`b569440cba6c5b975436d9fe27467b4ab4621a7b`, v0.3.0)
- License: MIT
- Paths:
  - `rust/vo-services/src/chopper_tuning/`
  - `scripts/chopper_tuning_reference.py`

Its license file names no copyright holder. The project is Anton Vinogradov's. Valve Oil ported its chopper register search, scoring and verification to Rust, run by a Klipper module that makes the strokes and streams accelerometer samples to a file, starting 2026-12-18. Each ported file's header says which upstream files it comes from and what changed. The MIT license's text:

> Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated documentation files (the "Software"), to deal in the Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and to permit persons to whom the Software is furnished to do so, subject to the following conditions:
>
> The above copyright notice and this permission notice shall be included in all copies or substantial portions of the Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

### WobbleScope

- Source: <https://github.com/mjonuschat/wobblescope> (v0.4.5, commit `eef4b20`)
- License: GPL-3.0-or-later, used here under GPL-3.0
- Paths:
  - `rust/vo-services/src/shaketune/`
  - `scripts/shaketune_reference.py`

WobbleScope is a port of Shake&Tune by Morton Jonuschat (mjonuschat). Its repository carries no copyright line of its own, and its `LICENSE` and `Cargo.toml` give GPL-3.0-or-later. Valve Oil ported its corrections to Shake&Tune's analysis into the Rust analysis and the reference script on 2026-12-08, as `rust/vo-services/src/shaketune/README.md` lists, and one from v0.6.0 on 2026-12-30. Each module's header names the WobbleScope files it ports from.

### Valve Tag

- Source: <https://github.com/brandonblock/valve-tag> (main `c9630d1`), a fork of lanetag-klipper (<https://github.com/DIEHARDave/lanetag-klipper>, v0.12.1)
- License: GPL-3.0
- Paths:
  - `installer/klipper/extras/usb_ccid.py`
  - `ui/public/valve-tag-mark.svg`

Valve Tag by brandonblock reads spool tags on a USB NFC reader for the external spool, and builds on lanetag-klipper by DIEHARDave. Valve Oil adapted its USB smart card (CCID) reader code to a Klipper module on 2026-12-17, with brandonblock's agreement, and shows Valve Tag's mark beside the reader in Valve Oil UI and on the VO screen. The module's header says which upstream files it comes from.

### Moonraker Timelapse

- Source: <https://github.com/mainsail-crew/moonraker-timelapse>
- License: GPL-3.0-only
- Paths:
  - `config/timelapse.cfg`
  - `installer/stock/qidi-max4-defaults/firmwares/*/config/timelapse.cfg`
  - `installer/tests/fixtures/runtime/base/config/timelapse.cfg`

### Klipper Macros

- Source: <https://github.com/jschuh/klipper-macros>
- License: GPL-3.0-only
- Roots:
  - `config/klipper-macros-qd/`
  - `installer/stock/qidi-max4-defaults/firmwares/*/config/klipper-macros-qd/`
  - `installer/tests/fixtures/runtime/base/config/klipper-macros-qd/`
- Applicable filenames where present:
  - `bed_mesh.cfg`
  - `beep.cfg`
  - `fans.cfg`
  - `filament.cfg`
  - `globals.cfg`
  - `heaters.cfg`
  - `idle.cfg`
  - `kinematics.cfg`
  - `park.cfg`
  - `pause_resume_cancel.cfg`
  - `start_end.cfg`
  - `state.cfg`
  - `status_events.cfg`
  - `velocity.cfg`

These files contain QIDI and project modifications to upstream macro material. Embedded copyright and licensing notices remain in effect. QIDI-specific files not listed above remain covered by the QIDI stock-material section.

### Klipper Adaptive Meshing and Purging

- Source: <https://github.com/kyleisah/Klipper-Adaptive-Meshing-Purging>
- License: GPL-3.0-only
- Paths:
  - `config/KAMP/`
  - `installer/stock/qidi-max4-defaults/firmwares/*/config/KAMP/`

### crowsnest configuration

- Source: <https://github.com/mainsail-crew/crowsnest>
- License: GPL-3.0-only
- Paths:
  - `config/crowsnest.conf`
  - `installer/stock/qidi-max4-defaults/firmwares/*/config/crowsnest.conf`

## GPL-2.0-only components

The full GPLv2 text is available in [`LICENSES/GPL-2.0-only.txt`](LICENSES/GPL-2.0-only.txt).

### Linux kernel modules

- Source: <https://github.com/armbian/linux-rockchip> commit `709c51c64e1652d4f8c87b1815db86f56d188268`
- License: GPL-2.0-only
- Paths:
  - `installer/system/zram/*.ko`
  - `installer/system/tun/tun.ko`

The `lz4_compress`, `lz4_decompress`, `lz4`, `zsmalloc`, `zram`, and `tun` modules are built unmodified from that source for QIDI's Max 4 kernel. [`scripts/build_kernel_modules.py`](scripts/build_kernel_modules.py) and [`kernel/`](kernel/) hold the configuration and steps that rebuild them.

## Vendored Python dependencies

Vendored dependency versions and artifact hashes are recorded in `installer/runtime/vendor/DEPENDENCIES.yaml`. The corresponding source is under `installer/runtime/vendor/`.

| Component | Version | License | License text |
|---|---:|---|---|
| PyYAML | 6.0.2 | MIT | [`LICENSES/PyYAML-MIT.txt`](LICENSES/PyYAML-MIT.txt) |
| Rich | 13.9.4 | MIT | [`LICENSES/Rich-MIT.txt`](LICENSES/Rich-MIT.txt) |
| typing_extensions | 4.12.2 | PSF-2.0 | [`LICENSES/typing_extensions-PSF-2.0.txt`](LICENSES/typing_extensions-PSF-2.0.txt) |

`installer/runtime/vendor/rich/_spinners.py` includes cli-spinners material under the MIT license.

## Rust crates in vo-services

`installer/system/vo_services/vo-services` in the release bundle, the program Valve Oil's services run from, is built from [`rust/`](rust/) by [`scripts/build_vo_services.py`](scripts/build_vo_services.py), with the crates below linked into it unmodified. Their license texts, as each crate ships them, are in [`LICENSES/vo-services-crates.txt`](LICENSES/vo-services-crates.txt). `libsqlite3-sys` includes SQLite, which is in the public domain. `turbojpeg-sys` includes libjpeg-turbo, built from its source and linked in, under the IJG License and the Modified (3-clause) BSD License, whose texts are in the same file. This software is based in part on the work of the Independent JPEG Group.

<!-- rust-crates:begin (scripts/rust_licenses.py writes this section) -->
| Crate | Version | License | Source |
|---|---|---|---|
| ab_glyph_rasterizer | 0.1.10 | Apache-2.0 | <https://github.com/alexheretic/ab-glyph> |
| adler2 | 2.0.1 | 0BSD OR MIT OR Apache-2.0 | <https://github.com/oyvindln/adler2> |
| arrayref | 0.3.9 | BSD-2-Clause | <https://github.com/droundy/arrayref> |
| arrayvec | 0.7.9 | MIT OR Apache-2.0 | <https://github.com/bluss/arrayvec> |
| ascii | 1.1.0 | Apache-2.0 OR MIT | <https://github.com/tomprogrammer/rust-ascii> |
| base64 | 0.22.1 | MIT OR Apache-2.0 | <https://github.com/marshallpierce/rust-base64> |
| base64 | 0.23.1 | MIT OR Apache-2.0 | <https://github.com/marshallpierce/rust-base64> |
| bitflags | 1.3.2 | MIT/Apache-2.0 | <https://github.com/bitflags/bitflags> |
| bitflags | 2.13.4 | MIT OR Apache-2.0 | <https://github.com/bitflags/bitflags> |
| bytemuck | 1.25.2 | Zlib OR Apache-2.0 OR MIT | <https://github.com/Lokathor/bytemuck> |
| bytes | 1.12.2 | MIT | <https://github.com/tokio-rs/bytes> |
| cfg-if | 1.0.5 | MIT OR Apache-2.0 | <https://github.com/rust-lang/cfg-if> |
| chunked_transfer | 1.6.0 | MIT OR Apache-2.0 | <https://tangled.org/rwell.org/rust-chunked-transfer> |
| core_maths | 0.1.1 | MIT | <https://github.com/robertbastian/core_maths> |
| crc32fast | 1.5.6 | MIT OR Apache-2.0 | <https://github.com/srijs/rust-crc32fast> |
| data-url | 0.3.2 | MIT OR Apache-2.0 | <https://github.com/servo/rust-url> |
| equivalent | 1.0.3 | Apache-2.0 OR MIT | <https://github.com/indexmap-rs/equivalent> |
| fallible-iterator | 0.3.0 | MIT/Apache-2.0 | <https://github.com/sfackler/rust-fallible-iterator> |
| fallible-streaming-iterator | 0.1.9 | MIT/Apache-2.0 | <https://github.com/sfackler/fallible-streaming-iterator> |
| fdeflate | 0.3.7 | MIT OR Apache-2.0 | <https://github.com/image-rs/fdeflate> |
| flate2 | 1.1.11 | MIT OR Apache-2.0 | <https://github.com/rust-lang/flate2-rs> |
| float-cmp | 0.9.0 | MIT | <https://github.com/mikedilger/float-cmp> |
| foca | 2.0.0 | MPL-2.0 | <https://caio.co/de/foca/> |
| foldhash | 0.2.0 | Zlib | <https://github.com/orlp/foldhash> |
| gcd | 2.3.0 | MIT/Apache-2.0 | <https://github.com/frewsxcv/rust-gcd> |
| getrandom | 0.2.17 | MIT OR Apache-2.0 | <https://github.com/rust-random/getrandom> |
| hashbrown | 0.17.2 | MIT OR Apache-2.0 | <https://github.com/rust-lang/hashbrown> |
| hashlink | 0.12.3 | MIT OR Apache-2.0 | <https://github.com/djc/hashlink> |
| http | 1.6.0 | MIT OR Apache-2.0 | <https://github.com/hyperium/http> |
| httparse | 1.10.1 | MIT OR Apache-2.0 | <https://github.com/seanmonstar/httparse> |
| httpdate | 1.0.4 | MIT OR Apache-2.0 | <https://github.com/pyfisch/httpdate> |
| imagesize | 0.13.0 | MIT | <https://github.com/Roughsketch/imagesize> |
| indexmap | 2.15.0 | Apache-2.0 OR MIT | <https://github.com/indexmap-rs/indexmap> |
| itoa | 1.0.19 | MIT OR Apache-2.0 | <https://github.com/dtolnay/itoa> |
| kurbo | 0.11.3 | Apache-2.0 OR MIT | <https://github.com/linebender/kurbo> |
| libc | 0.2.192 | MIT OR Apache-2.0 | <https://github.com/rust-lang/libc> |
| libm | 0.2.16 | MIT | <https://github.com/rust-lang/compiler-builtins> |
| libsqlite3-sys | 0.40.0 | MIT | <https://github.com/rusqlite/rusqlite> |
| log | 0.4.35 | MIT OR Apache-2.0 | <https://github.com/rust-lang/log> |
| memchr | 2.8.4 | Unlicense OR MIT | <https://github.com/BurntSushi/memchr> |
| miniz_oxide | 0.8.9 | MIT OR Zlib OR Apache-2.0 | <https://github.com/Frommi/miniz_oxide/tree/master/miniz_oxide> |
| miniz_oxide | 0.9.1 | MIT OR Zlib OR Apache-2.0 | <https://github.com/Frommi/miniz_oxide/tree/master/miniz_oxide> |
| num-complex | 0.4.6 | MIT OR Apache-2.0 | <https://github.com/rust-num/num-complex> |
| num-integer | 0.1.47 | MIT OR Apache-2.0 | <https://github.com/rust-num/num-integer> |
| num-traits | 0.2.19 | MIT OR Apache-2.0 | <https://github.com/rust-num/num-traits> |
| once_cell | 1.21.4 | MIT OR Apache-2.0 | <https://github.com/matklad/once_cell> |
| percent-encoding | 2.3.2 | MIT OR Apache-2.0 | <https://github.com/servo/rust-url/> |
| pico-args | 0.5.0 | MIT | <https://github.com/RazrFalcon/pico-args> |
| png | 0.17.16 | MIT OR Apache-2.0 | <https://github.com/image-rs/image-png> |
| primal-check | 0.3.4 | MIT OR Apache-2.0 | <https://github.com/huonw/primal> |
| proc-macro2 | 1.0.113 | MIT OR Apache-2.0 | <https://github.com/dtolnay/proc-macro2> |
| quote | 1.0.47 | MIT OR Apache-2.0 | <https://github.com/dtolnay/quote> |
| rand | 0.10.5 | MIT OR Apache-2.0 | <https://github.com/rust-random/rand> |
| rand_core | 0.10.1 | MIT OR Apache-2.0 | <https://github.com/rust-random/rand_core> |
| resvg | 0.45.1 | Apache-2.0 OR MIT | <https://github.com/linebender/resvg> |
| rgb | 0.8.53 | MIT | <https://github.com/kornelski/rust-rgb> |
| ring | 0.17.14 | Apache-2.0 AND ISC | <https://github.com/briansmith/ring> |
| roxmltree | 0.20.0 | MIT OR Apache-2.0 | <https://github.com/RazrFalcon/roxmltree> |
| rusqlite | 0.43.0 | MIT | <https://github.com/rusqlite/rusqlite> |
| rustfft | 6.4.1 | MIT OR Apache-2.0 | <https://github.com/ejmahler/RustFFT> |
| rustls | 0.23.49 | Apache-2.0 OR ISC OR MIT | <https://github.com/rustls/rustls> |
| rustls-pki-types | 1.16.0 | MIT OR Apache-2.0 | <https://github.com/rustls/pki-types> |
| rustls-webpki | 0.103.17 | ISC | <https://github.com/rustls/webpki> |
| rustybuzz | 0.20.1 | MIT | <https://github.com/harfbuzz/rustybuzz> |
| serde | 1.0.230 | MIT OR Apache-2.0 | <https://github.com/serde-rs/serde> |
| serde_core | 1.0.230 | MIT OR Apache-2.0 | <https://github.com/serde-rs/serde> |
| serde_json | 1.0.158 | MIT OR Apache-2.0 | <https://github.com/serde-rs/json> |
| sha1_smol | 1.0.1 | BSD-3-Clause | <https://github.com/mitsuhiko/sha1-smol> |
| simd-adler32 | 0.3.10 | MIT | <https://github.com/mcountryman/simd-adler32> |
| simplecss | 0.2.2 | Apache-2.0 OR MIT | <https://github.com/linebender/simplecss> |
| siphasher | 1.0.6 | MIT OR Apache-2.0 | <https://github.com/jedisct1/rust-siphash> |
| smallvec | 1.16.8 | MIT OR Apache-2.0 | <https://github.com/smallvec/smallvec> |
| strength_reduce | 0.2.4 | MIT OR Apache-2.0 | <http://github.com/ejmahler/strength_reduce> |
| strict-num | 0.1.1 | MIT | <https://github.com/RazrFalcon/strict-num> |
| subtle | 2.6.1 | BSD-3-Clause | <https://github.com/dalek-cryptography/subtle> |
| svgtypes | 0.15.3 | Apache-2.0 OR MIT | <https://github.com/linebender/svgtypes> |
| syn | 2.0.119 | MIT OR Apache-2.0 | <https://github.com/dtolnay/syn> |
| thiserror | 1.0.69 | MIT OR Apache-2.0 | <https://github.com/dtolnay/thiserror> |
| thiserror-impl | 1.0.69 | MIT OR Apache-2.0 | <https://github.com/dtolnay/thiserror> |
| tiny-skia | 0.11.4 | BSD-3-Clause | <https://github.com/RazrFalcon/tiny-skia> |
| tiny-skia-path | 0.11.4 | BSD-3-Clause | <https://github.com/RazrFalcon/tiny-skia/tree/master/path> |
| tiny_http | 0.12.2 | MIT OR Apache-2.0 | <https://github.com/tiny-http/tiny-http> |
| transpose | 0.2.3 | MIT OR Apache-2.0 | <https://github.com/ejmahler/transpose> |
| ttf-parser | 0.25.1 | MIT OR Apache-2.0 | <https://github.com/harfbuzz/ttf-parser> |
| turbojpeg | 1.6.0 | Unlicense OR MIT | <https://github.com/honzasp/rust-turbojpeg> |
| turbojpeg-sys | 1.2.0 | Unlicense OR MIT | <https://github.com/honzasp/rust-turbojpeg/turbojpeg-sys> |
| unicode-bidi-mirroring | 0.4.0 | MIT/Apache-2.0 | <https://github.com/RazrFalcon/unicode-bidi-mirroring> |
| unicode-ccc | 0.4.0 | MIT/Apache-2.0 | <https://github.com/RazrFalcon/unicode-ccc> |
| unicode-ident | 1.0.27 | (MIT OR Apache-2.0) AND Unicode-3.0 | <https://github.com/dtolnay/unicode-ident> |
| unicode-properties | 0.1.5 | (MIT OR Apache-2.0) AND Unicode-3.0 | <https://github.com/unicode-rs/unicode-properties> |
| unicode-script | 0.5.9 | MIT OR Apache-2.0 | <https://github.com/unicode-rs/unicode-script> |
| untrusted | 0.9.0 | ISC | <https://github.com/briansmith/untrusted> |
| ureq | 3.6.1 | MIT OR Apache-2.0 | <https://github.com/algesten/ureq> |
| ureq-proto | 0.7.3 | MIT OR Apache-2.0 | <https://github.com/algesten/ureq-proto> |
| usvg | 0.45.1 | Apache-2.0 OR MIT | <https://github.com/linebender/resvg> |
| utf8-zero | 0.8.1 | MIT OR Apache-2.0 | <https://github.com/algesten/utf8-zero> |
| xmlwriter | 0.1.0 | MIT | <https://github.com/RazrFalcon/xmlwriter> |
| zeroize | 1.9.2 | Apache-2.0 OR MIT | <https://github.com/RustCrypto/utils> |
| zmij | 1.0.23 | MIT | <https://github.com/dtolnay/zmij> |
<!-- rust-crates:end -->

## Moonruster

`installer/system/moonruster/moonruster` in the release bundle is [Moonruster](https://github.com/Rusti3D/moonruster), a port of [Moonraker](https://github.com/Arksine/moonraker) to Rust by [shawn-makes-stuff](https://github.com/shawn-makes-stuff) and the other authors of Rusti3D/moonruster. It is licensed under the GNU General Public License version 3 only, whose text is in [`LICENSES/GPL-3.0-only.txt`](LICENSES/GPL-3.0-only.txt). [`scripts/build_moonruster.py`](scripts/build_moonruster.py) builds it from Valve Oil's fork, <https://github.com/thelegendtubaguy/moonruster>, at the commit it names as `COMMIT`. The fork's `README.md` lists what it changes, and its `tools/container.sh` builds the same bytes.

The crates below are linked into it unmodified. Their license texts, as each crate ships them, are in [`LICENSES/moonruster-crates.txt`](LICENSES/moonruster-crates.txt). `libsqlite3-sys` includes SQLite, which is in the public domain.

<!-- moonruster-crates:begin (scripts/rust_licenses.py writes this section) -->
| Crate | Version | License | Source |
|---|---|---|---|
| adler2 | 2.0.1 | 0BSD OR MIT OR Apache-2.0 | <https://github.com/oyvindln/adler2> |
| ahash | 0.8.12 | MIT OR Apache-2.0 | <https://github.com/tkaitchuck/ahash> |
| aho-corasick | 1.1.5 | Unlicense OR MIT | <https://github.com/BurntSushi/aho-corasick> |
| asn1-rs | 0.5.2 | MIT/Apache-2.0 | <https://github.com/rusticata/asn1-rs.git> |
| asn1-rs-derive | 0.4.0 | MIT/Apache-2.0 | <https://github.com/rusticata/asn1-rs.git> |
| asn1-rs-impl | 0.1.0 | MIT/Apache-2.0 | <https://github.com/rusticata/asn1-rs.git> |
| async-broadcast | 0.7.2 | MIT OR Apache-2.0 | <https://github.com/smol-rs/async-broadcast> |
| async-recursion | 1.2.0 | MIT OR Apache-2.0 | <https://github.com/dcchut/async-recursion> |
| async-trait | 0.1.92 | MIT OR Apache-2.0 | <https://github.com/dtolnay/async-trait> |
| atomic-waker | 1.1.2 | Apache-2.0 OR MIT | <https://github.com/smol-rs/atomic-waker> |
| base64 | 0.21.7 | MIT OR Apache-2.0 | <https://github.com/marshallpierce/rust-base64> |
| base64 | 0.22.1 | MIT OR Apache-2.0 | <https://github.com/marshallpierce/rust-base64> |
| base64 | 0.23.1 | MIT OR Apache-2.0 | <https://github.com/marshallpierce/rust-base64> |
| bit-set | 0.8.0 | Apache-2.0 OR MIT | <https://github.com/contain-rs/bit-set> |
| bit-vec | 0.8.0 | Apache-2.0 OR MIT | <https://github.com/contain-rs/bit-vec> |
| bitflags | 2.13.2 | MIT OR Apache-2.0 | <https://github.com/bitflags/bitflags> |
| blake2 | 0.10.6 | MIT OR Apache-2.0 | <https://github.com/RustCrypto/hashes> |
| block-buffer | 0.10.4 | MIT OR Apache-2.0 | <https://github.com/RustCrypto/utils> |
| bumpalo | 3.20.3 | MIT OR Apache-2.0 | <https://github.com/fitzgen/bumpalo> |
| bytemuck | 1.25.2 | Zlib OR Apache-2.0 OR MIT | <https://github.com/Lokathor/bytemuck> |
| byteorder-lite | 0.1.0 | Unlicense OR MIT | <https://github.com/image-rs/byteorder-lite> |
| bytes | 1.12.1 | MIT | <https://github.com/tokio-rs/bytes> |
| cfg-if | 1.0.5 | MIT OR Apache-2.0 | <https://github.com/rust-lang/cfg-if> |
| chrono | 0.4.45 | MIT OR Apache-2.0 | <https://github.com/chronotope/chrono> |
| cpufeatures | 0.2.17 | MIT OR Apache-2.0 | <https://github.com/RustCrypto/utils> |
| crc32fast | 1.5.3 | MIT OR Apache-2.0 | <https://github.com/srijs/rust-crc32fast> |
| crypto-common | 0.1.7 | MIT OR Apache-2.0 | <https://github.com/RustCrypto/traits> |
| curve25519-dalek | 4.1.3 | BSD-3-Clause | <https://github.com/dalek-cryptography/curve25519-dalek/tree/main/curve25519-dalek> |
| data-encoding | 2.11.1 | MIT | <https://github.com/ia0/data-encoding> |
| der-parser | 8.2.0 | MIT/Apache-2.0 | <https://github.com/rusticata/der-parser.git> |
| deranged | 0.5.9 | MIT OR Apache-2.0 | <https://github.com/jhpratt/deranged> |
| digest | 0.10.7 | MIT OR Apache-2.0 | <https://github.com/RustCrypto/traits> |
| displaydoc | 0.2.7 | MIT OR Apache-2.0 | <https://github.com/yaahc/displaydoc> |
| ed25519 | 2.2.3 | Apache-2.0 OR MIT | <https://github.com/RustCrypto/signatures/tree/master/ed25519> |
| ed25519-dalek | 2.2.0 | BSD-3-Clause | <https://github.com/dalek-cryptography/curve25519-dalek/tree/main/ed25519-dalek> |
| encoding_rs | 0.8.42 | (Apache-2.0 OR MIT) AND BSD-3-Clause | <https://github.com/hsivonen/encoding_rs> |
| endi | 1.1.1 | MIT | <https://github.com/zeenix/endi> |
| enumflags2 | 0.7.12 | MIT OR Apache-2.0 | <https://github.com/meithecatte/enumflags2> |
| enumflags2_derive | 0.7.12 | MIT OR Apache-2.0 | <https://github.com/meithecatte/enumflags2> |
| equivalent | 1.0.3 | Apache-2.0 OR MIT | <https://github.com/indexmap-rs/equivalent> |
| errno | 0.3.14 | MIT OR Apache-2.0 | <https://github.com/lambda-fairy/rust-errno> |
| event-listener | 5.4.2 | Apache-2.0 OR MIT | <https://github.com/smol-rs/event-listener> |
| event-listener-strategy | 0.5.4 | Apache-2.0 OR MIT | <https://github.com/smol-rs/event-listener-strategy> |
| fallible-iterator | 0.3.0 | MIT/Apache-2.0 | <https://github.com/sfackler/rust-fallible-iterator> |
| fallible-streaming-iterator | 0.1.9 | MIT/Apache-2.0 | <https://github.com/sfackler/fallible-streaming-iterator> |
| fancy-regex | 0.14.0 | MIT | <https://github.com/fancy-regex/fancy-regex> |
| fastrand | 2.5.0 | Apache-2.0 OR MIT | <https://github.com/smol-rs/fastrand> |
| fdeflate | 0.3.7 | MIT OR Apache-2.0 | <https://github.com/image-rs/fdeflate> |
| flate2 | 1.1.10 | MIT OR Apache-2.0 | <https://github.com/rust-lang/flate2-rs> |
| flume | 0.12.0 | Apache-2.0/MIT | <https://github.com/zesterer/flume> |
| foldhash | 0.2.0 | Zlib | <https://github.com/orlp/foldhash> |
| form_urlencoded | 1.2.2 | MIT OR Apache-2.0 | <https://github.com/servo/rust-url> |
| futures | 0.3.34 | MIT OR Apache-2.0 | <https://github.com/rust-lang/futures-rs> |
| futures-channel | 0.3.34 | MIT OR Apache-2.0 | <https://github.com/rust-lang/futures-rs> |
| futures-core | 0.3.34 | MIT OR Apache-2.0 | <https://github.com/rust-lang/futures-rs> |
| futures-executor | 0.3.34 | MIT OR Apache-2.0 | <https://github.com/rust-lang/futures-rs> |
| futures-io | 0.3.34 | MIT OR Apache-2.0 | <https://github.com/rust-lang/futures-rs> |
| futures-lite | 2.6.1 | Apache-2.0 OR MIT | <https://github.com/smol-rs/futures-lite> |
| futures-macro | 0.3.34 | MIT OR Apache-2.0 | <https://github.com/rust-lang/futures-rs> |
| futures-sink | 0.3.34 | MIT OR Apache-2.0 | <https://github.com/rust-lang/futures-rs> |
| futures-task | 0.3.34 | MIT OR Apache-2.0 | <https://github.com/rust-lang/futures-rs> |
| futures-util | 0.3.34 | MIT OR Apache-2.0 | <https://github.com/rust-lang/futures-rs> |
| generic-array | 0.14.7 | MIT | <https://github.com/fizyk20/generic-array.git> |
| getrandom | 0.2.17 | MIT OR Apache-2.0 | <https://github.com/rust-random/getrandom> |
| getrandom | 0.3.4 | MIT OR Apache-2.0 | <https://github.com/rust-random/getrandom> |
| getrandom | 0.4.3 | MIT OR Apache-2.0 | <https://github.com/rust-random/getrandom> |
| glob | 0.3.4 | MIT OR Apache-2.0 | <https://github.com/rust-lang/glob> |
| hashbrown | 0.14.5 | MIT OR Apache-2.0 | <https://github.com/rust-lang/hashbrown> |
| hashbrown | 0.17.1 | MIT OR Apache-2.0 | <https://github.com/rust-lang/hashbrown> |
| hashlink | 0.9.1 | MIT OR Apache-2.0 | <https://github.com/kyren/hashlink> |
| hex | 0.4.3 | MIT OR Apache-2.0 | <https://github.com/KokaKiwi/rust-hex> |
| hmac | 0.12.1 | MIT OR Apache-2.0 | <https://github.com/RustCrypto/MACs> |
| http | 1.5.0 | MIT OR Apache-2.0 | <https://github.com/hyperium/http> |
| http-body | 1.1.0 | MIT | <https://github.com/hyperium/http-body> |
| http-body-util | 0.1.5 | MIT | <https://github.com/hyperium/http-body> |
| httparse | 1.10.1 | MIT OR Apache-2.0 | <https://github.com/seanmonstar/httparse> |
| httpdate | 1.0.3 | MIT OR Apache-2.0 | <https://github.com/pyfisch/httpdate> |
| hyper | 1.12.0 | MIT | <https://github.com/hyperium/hyper> |
| hyper-rustls | 0.27.10 | Apache-2.0 OR ISC OR MIT | <https://github.com/rustls/hyper-rustls> |
| hyper-tungstenite | 0.17.0 | BSD-2-Clause | <https://github.com/de-vri-es/hyper-tungstenite-rs> |
| hyper-util | 0.1.21 | MIT | <https://github.com/hyperium/hyper-util> |
| iana-time-zone | 0.1.65 | MIT OR Apache-2.0 | <https://github.com/strawlab/iana-time-zone> |
| icu_collections | 2.3.0 | Unicode-3.0 | <https://github.com/unicode-org/icu4x> |
| icu_locale_core | 2.3.0 | Unicode-3.0 | <https://github.com/unicode-org/icu4x> |
| icu_normalizer | 2.3.0 | Unicode-3.0 | <https://github.com/unicode-org/icu4x> |
| icu_normalizer_data | 2.3.0 | Unicode-3.0 | <https://github.com/unicode-org/icu4x> |
| icu_properties | 2.3.0 | Unicode-3.0 | <https://github.com/unicode-org/icu4x> |
| icu_properties_data | 2.3.0 | Unicode-3.0 | <https://github.com/unicode-org/icu4x> |
| icu_provider | 2.3.1 | Unicode-3.0 | <https://github.com/unicode-org/icu4x> |
| idna | 1.1.0 | MIT OR Apache-2.0 | <https://github.com/servo/rust-url/> |
| idna_adapter | 1.2.2 | Apache-2.0 OR MIT | <https://github.com/hsivonen/idna_adapter> |
| if-addrs | 0.15.0 | MIT OR BSD-3-Clause | <https://github.com/messense/if-addrs> |
| image | 0.25.10 | MIT OR Apache-2.0 | <https://github.com/image-rs/image> |
| indexmap | 2.14.2 | Apache-2.0 OR MIT | <https://github.com/indexmap-rs/indexmap> |
| inotify | 0.11.5 | ISC | <https://github.com/hannobraun/inotify-rs> |
| inotify-sys | 0.1.8 | ISC | <https://github.com/hannobraun/inotify-sys> |
| ipnet | 2.12.2 | MIT OR Apache-2.0 | <https://github.com/krisprice/ipnet> |
| itoa | 1.0.18 | MIT OR Apache-2.0 | <https://github.com/dtolnay/itoa> |
| lazy_static | 1.5.1 | MIT OR Apache-2.0 | <https://github.com/rust-lang-nursery/lazy-static.rs> |
| lber | 0.4.2 | MIT | <https://github.com/inejge/ldap3> |
| ldap3 | 0.11.5 | MIT/Apache-2.0 | <https://github.com/inejge/ldap3> |
| libc | 0.2.191 | MIT OR Apache-2.0 | <https://github.com/rust-lang/libc> |
| libsqlite3-sys | 0.30.1 | MIT | <https://github.com/rusqlite/rusqlite> |
| linux-raw-sys | 0.12.1 | Apache-2.0 WITH LLVM-exception OR Apache-2.0 OR MIT | <https://github.com/sunfishcode/linux-raw-sys> |
| litemap | 0.8.3 | Unicode-3.0 | <https://github.com/unicode-org/icu4x> |
| lock_api | 0.4.14 | MIT OR Apache-2.0 | <https://github.com/Amanieu/parking_lot> |
| log | 0.4.34 | MIT OR Apache-2.0 | <https://github.com/rust-lang/log> |
| mdns-sd | 0.21.6 | Apache-2.0 OR MIT | <https://github.com/keepsimple1/mdns-sd> |
| memchr | 2.8.3 | Unlicense OR MIT | <https://github.com/BurntSushi/memchr> |
| memo-map | 0.3.4 | Apache-2.0 | <https://github.com/mitsuhiko/memo-map> |
| mime | 0.3.17 | MIT OR Apache-2.0 | <https://github.com/hyperium/mime> |
| minijinja | 2.24.0 | Apache-2.0 | <https://github.com/mitsuhiko/minijinja> |
| minijinja-contrib | 2.24.0 | Apache-2.0 | <https://github.com/mitsuhiko/minijinja> |
| minimal-lexical | 0.2.1 | MIT/Apache-2.0 | <https://github.com/Alexhuszagh/minimal-lexical> |
| miniz_oxide | 0.8.9 | MIT OR Zlib OR Apache-2.0 | <https://github.com/Frommi/miniz_oxide/tree/master/miniz_oxide> |
| miniz_oxide | 0.9.1 | MIT OR Zlib OR Apache-2.0 | <https://github.com/Frommi/miniz_oxide/tree/master/miniz_oxide> |
| mio | 1.2.4 | MIT | <https://github.com/tokio-rs/mio> |
| moxcms | 0.8.1 | BSD-3-Clause OR Apache-2.0 | <https://github.com/awxkee/moxcms.git> |
| multer | 3.1.0 | MIT | <https://github.com/rwf2/multer> |
| multiversion_no_op | 1.0.0 | Apache-2.0 OR MIT | <https://github.com/hsivonen/multiversion_no_op> |
| nom | 7.1.3 | MIT | <https://github.com/Geal/nom> |
| num-bigint | 0.4.8 | MIT OR Apache-2.0 | <https://github.com/rust-num/num-bigint> |
| num-conv | 0.2.2 | MIT OR Apache-2.0 | <https://github.com/jhpratt/num-conv> |
| num-integer | 0.1.47 | MIT OR Apache-2.0 | <https://github.com/rust-num/num-integer> |
| num-traits | 0.2.19 | MIT OR Apache-2.0 | <https://github.com/rust-num/num-traits> |
| oid-registry | 0.6.1 | MIT/Apache-2.0 | <https://github.com/rusticata/oid-registry.git> |
| once_cell | 1.21.4 | MIT OR Apache-2.0 | <https://github.com/matklad/once_cell> |
| openssl-probe | 0.1.6 | MIT/Apache-2.0 | <https://github.com/alexcrichton/openssl-probe> |
| openssl-probe | 0.2.1 | MIT OR Apache-2.0 | <https://github.com/rustls/openssl-probe> |
| ordered-stream | 0.2.0 | MIT OR Apache-2.0 | <https://github.com/danieldg/ordered-stream> |
| parking | 2.2.1 | Apache-2.0 OR MIT | <https://github.com/smol-rs/parking> |
| pbkdf2 | 0.12.2 | MIT OR Apache-2.0 | <https://github.com/RustCrypto/password-hashes/tree/master/pbkdf2> |
| percent-encoding | 2.3.2 | MIT OR Apache-2.0 | <https://github.com/servo/rust-url/> |
| pin-project-lite | 0.2.17 | Apache-2.0 OR MIT | <https://github.com/taiki-e/pin-project-lite> |
| png | 0.18.1 | MIT OR Apache-2.0 | <https://github.com/image-rs/image-png> |
| potential_utf | 0.1.6 | Unicode-3.0 | <https://github.com/unicode-org/icu4x> |
| powerfmt | 0.2.1 | MIT OR Apache-2.0 | <https://github.com/jhpratt/powerfmt> |
| ppv-lite86 | 0.2.21 | MIT OR Apache-2.0 | <https://github.com/cryptocorrosion/cryptocorrosion> |
| proc-macro-crate | 3.5.0 | MIT OR Apache-2.0 | <https://github.com/bkchr/proc-macro-crate> |
| proc-macro2 | 1.0.107 | MIT OR Apache-2.0 | <https://github.com/dtolnay/proc-macro2> |
| pxfm | 0.1.30 | BSD-3-Clause OR Apache-2.0 | <https://github.com/awxkee/pxfm> |
| qoi | 0.4.1 | MIT/Apache-2.0 | <https://github.com/aldanor/qoi-rust> |
| quote | 1.0.47 | MIT OR Apache-2.0 | <https://github.com/dtolnay/quote> |
| rand | 0.8.8 | MIT OR Apache-2.0 | <https://github.com/rust-random/rand> |
| rand | 0.9.5 | MIT OR Apache-2.0 | <https://github.com/rust-random/rand> |
| rand_chacha | 0.3.1 | MIT OR Apache-2.0 | <https://github.com/rust-random/rand> |
| rand_chacha | 0.9.0 | MIT OR Apache-2.0 | <https://github.com/rust-random/rand> |
| rand_core | 0.6.4 | MIT OR Apache-2.0 | <https://github.com/rust-random/rand> |
| rand_core | 0.9.5 | MIT OR Apache-2.0 | <https://github.com/rust-random/rand> |
| regex | 1.13.1 | MIT OR Apache-2.0 | <https://github.com/rust-lang/regex> |
| regex-automata | 0.4.18 | MIT OR Apache-2.0 | <https://github.com/rust-lang/regex> |
| regex-syntax | 0.8.11 | MIT OR Apache-2.0 | <https://github.com/rust-lang/regex> |
| reqwest | 0.12.28 | MIT OR Apache-2.0 | <https://github.com/seanmonstar/reqwest> |
| ring | 0.16.20 | see its license text | <https://github.com/briansmith/ring> |
| ring | 0.17.14 | Apache-2.0 AND ISC | <https://github.com/briansmith/ring> |
| roxmltree | 0.20.0 | MIT OR Apache-2.0 | <https://github.com/RazrFalcon/roxmltree> |
| rusqlite | 0.32.1 | MIT | <https://github.com/rusqlite/rusqlite> |
| rusticata-macros | 4.1.0 | MIT/Apache-2.0 | <https://github.com/rusticata/rusticata-macros.git> |
| rustix | 1.1.5 | Apache-2.0 WITH LLVM-exception OR Apache-2.0 OR MIT | <https://github.com/bytecodealliance/rustix> |
| rustls | 0.21.12 | Apache-2.0 OR ISC OR MIT | <https://github.com/rustls/rustls> |
| rustls | 0.23.46 | Apache-2.0 OR ISC OR MIT | <https://github.com/rustls/rustls> |
| rustls-native-certs | 0.6.3 | Apache-2.0 OR ISC OR MIT | <https://github.com/ctz/rustls-native-certs> |
| rustls-native-certs | 0.8.5 | Apache-2.0 OR ISC OR MIT | <https://github.com/rustls/rustls-native-certs> |
| rustls-pemfile | 1.0.4 | Apache-2.0 OR ISC OR MIT | <https://github.com/rustls/pemfile> |
| rustls-pemfile | 2.2.0 | Apache-2.0 OR ISC OR MIT | <https://github.com/rustls/pemfile> |
| rustls-pki-types | 1.15.1 | MIT OR Apache-2.0 | <https://github.com/rustls/pki-types> |
| rustls-webpki | 0.101.7 | ISC | <https://github.com/rustls/webpki> |
| rustls-webpki | 0.103.16 | ISC | <https://github.com/rustls/webpki> |
| ryu | 1.0.23 | Apache-2.0 OR BSL-1.0 | <https://github.com/dtolnay/ryu> |
| scopeguard | 1.2.0 | MIT OR Apache-2.0 | <https://github.com/bluss/scopeguard> |
| sct | 0.7.1 | Apache-2.0 OR ISC OR MIT | <https://github.com/rustls/sct.rs> |
| serde | 1.0.229 | MIT OR Apache-2.0 | <https://github.com/serde-rs/serde> |
| serde_core | 1.0.229 | MIT OR Apache-2.0 | <https://github.com/serde-rs/serde> |
| serde_derive | 1.0.229 | MIT OR Apache-2.0 | <https://github.com/serde-rs/serde> |
| serde_json | 1.0.154 | MIT OR Apache-2.0 | <https://github.com/serde-rs/json> |
| serde_repr | 0.1.21 | MIT OR Apache-2.0 | <https://github.com/dtolnay/serde-repr> |
| serde_urlencoded | 0.7.1 | MIT/Apache-2.0 | <https://github.com/nox/serde_urlencoded> |
| sha1 | 0.10.7 | MIT OR Apache-2.0 | <https://github.com/RustCrypto/hashes> |
| sha1_smol | 1.0.1 | BSD-3-Clause | <https://github.com/mitsuhiko/sha1-smol> |
| sha2 | 0.10.9 | MIT OR Apache-2.0 | <https://github.com/RustCrypto/hashes> |
| signal-hook-registry | 1.4.8 | MIT OR Apache-2.0 | <https://github.com/vorner/signal-hook> |
| signature | 2.2.0 | Apache-2.0 OR MIT | <https://github.com/RustCrypto/traits/tree/master/signature> |
| simd-adler32 | 0.3.10 | MIT | <https://github.com/mcountryman/simd-adler32> |
| simdutf8 | 0.1.5 | MIT OR Apache-2.0 | <https://github.com/rusticstuff/simdutf8> |
| slab | 0.4.12 | MIT | <https://github.com/tokio-rs/slab> |
| smallvec | 1.16.3 | MIT OR Apache-2.0 | <https://github.com/servo/rust-smallvec> |
| socket-pktinfo | 0.4.1 | MIT | <https://github.com/pixsper/socket-pktinfo> |
| socket2 | 0.6.5 | MIT OR Apache-2.0 | <https://github.com/rust-lang/socket2> |
| spin | 0.5.2 | MIT | <https://github.com/mvdnes/spin-rs.git> |
| spin | 0.9.9 | MIT | <https://github.com/mvdnes/spin-rs.git> |
| stable_deref_trait | 1.2.1 | MIT OR Apache-2.0 | <https://github.com/storyyeller/stable_deref_trait> |
| subtle | 2.6.1 | BSD-3-Clause | <https://github.com/dalek-cryptography/subtle> |
| syn | 1.0.109 | MIT OR Apache-2.0 | <https://github.com/dtolnay/syn> |
| syn | 2.0.119 | MIT OR Apache-2.0 | <https://github.com/dtolnay/syn> |
| syn | 3.0.9 | MIT OR Apache-2.0 | <https://github.com/dtolnay/syn> |
| sync_wrapper | 1.0.2 | Apache-2.0 | <https://github.com/Actyx/sync_wrapper> |
| synstructure | 0.12.6 | MIT | <https://github.com/mystor/synstructure> |
| synstructure | 0.14.0 | MIT | <https://github.com/mystor/synstructure> |
| thiserror | 1.0.69 | MIT OR Apache-2.0 | <https://github.com/dtolnay/thiserror> |
| thiserror | 2.0.21 | MIT OR Apache-2.0 | <https://github.com/dtolnay/thiserror> |
| thiserror-impl | 1.0.69 | MIT OR Apache-2.0 | <https://github.com/dtolnay/thiserror> |
| thiserror-impl | 2.0.21 | MIT OR Apache-2.0 | <https://github.com/dtolnay/thiserror> |
| time | 0.3.55 | MIT OR Apache-2.0 | <https://github.com/time-rs/time> |
| time-core | 0.1.9 | MIT OR Apache-2.0 | <https://github.com/time-rs/time> |
| time-macros | 0.2.32 | MIT OR Apache-2.0 | <https://github.com/time-rs/time> |
| tinystr | 0.8.4 | Unicode-3.0 | <https://github.com/unicode-org/icu4x> |
| tokio | 1.54.1 | MIT | <https://github.com/tokio-rs/tokio> |
| tokio-macros | 2.7.2 | MIT | <https://github.com/tokio-rs/tokio> |
| tokio-rustls | 0.24.1 | MIT/Apache-2.0 | <https://github.com/rustls/tokio-rustls> |
| tokio-rustls | 0.26.6 | MIT OR Apache-2.0 | <https://github.com/rustls/tokio-rustls> |
| tokio-stream | 0.1.19 | MIT | <https://github.com/tokio-rs/tokio> |
| tokio-tungstenite | 0.26.2 | MIT | <https://github.com/snapview/tokio-tungstenite> |
| tokio-util | 0.7.20 | MIT | <https://github.com/tokio-rs/tokio> |
| toml_datetime | 1.1.2+spec-1.1.0 | MIT OR Apache-2.0 | <https://github.com/toml-rs/toml> |
| toml_edit | 0.25.17+spec-1.1.0 | MIT OR Apache-2.0 | <https://github.com/toml-rs/toml> |
| toml_parser | 1.1.5+spec-1.1.0 | MIT OR Apache-2.0 | <https://github.com/toml-rs/toml> |
| tower | 0.5.3 | MIT | <https://github.com/tower-rs/tower> |
| tower-http | 0.6.11 | MIT | <https://github.com/tower-rs/tower-http> |
| tower-layer | 0.3.3 | MIT | <https://github.com/tower-rs/tower> |
| tower-service | 0.3.3 | MIT | <https://github.com/tower-rs/tower> |
| tracing | 0.1.44 | MIT | <https://github.com/tokio-rs/tracing> |
| tracing-attributes | 0.1.31 | MIT | <https://github.com/tokio-rs/tracing> |
| tracing-core | 0.1.36 | MIT | <https://github.com/tokio-rs/tracing> |
| try-lock | 0.2.5 | MIT | <https://github.com/seanmonstar/try-lock> |
| tungstenite | 0.26.2 | MIT OR Apache-2.0 | <https://github.com/snapview/tungstenite-rs> |
| typenum | 1.20.1 | MIT OR Apache-2.0 | <https://github.com/paholg/typenum> |
| unicode-ident | 1.0.27 | (MIT OR Apache-2.0) AND Unicode-3.0 | <https://github.com/dtolnay/unicode-ident> |
| unicode-xid | 0.2.6 | MIT OR Apache-2.0 | <https://github.com/unicode-rs/unicode-xid> |
| untrusted | 0.7.1 | ISC | <https://github.com/briansmith/untrusted> |
| untrusted | 0.9.0 | ISC | <https://github.com/briansmith/untrusted> |
| url | 2.5.8 | MIT OR Apache-2.0 | <https://github.com/servo/rust-url> |
| utf-8 | 0.7.6 | MIT OR Apache-2.0 | <https://github.com/SimonSapin/rust-utf8> |
| utf8_iter | 1.0.4 | Apache-2.0 OR MIT | <https://github.com/hsivonen/utf8_iter> |
| uuid | 1.28.0 | Apache-2.0 OR MIT | <https://github.com/uuid-rs/uuid> |
| want | 0.3.2 | MIT | <https://github.com/seanmonstar/want> |
| winnow | 1.0.4 | MIT | <https://github.com/winnow-rs/winnow> |
| writeable | 0.6.4 | Unicode-3.0 | <https://github.com/unicode-org/icu4x> |
| x509-parser | 0.15.1 | MIT OR Apache-2.0 | <https://github.com/rusticata/x509-parser.git> |
| yoke | 0.8.3 | Unicode-3.0 | <https://github.com/unicode-org/icu4x> |
| yoke-derive | 0.8.4 | Unicode-3.0 | <https://github.com/unicode-org/icu4x> |
| zbus | 5.19.0 | MIT | <https://github.com/z-galaxy/zbus/> |
| zbus_macros | 5.19.0 | MIT | <https://github.com/z-galaxy/zbus/> |
| zbus_names | 4.3.5 | MIT | <https://github.com/z-galaxy/zbus/> |
| zcheapstr | 1.1.0 | MIT | <https://github.com/z-galaxy/zcheapstr/> |
| zerocopy | 0.8.63 | BSD-2-Clause OR Apache-2.0 OR MIT | <https://github.com/google/zerocopy> |
| zerofrom | 0.1.8 | Unicode-3.0 | <https://github.com/unicode-org/icu4x> |
| zerofrom-derive | 0.1.8 | Unicode-3.0 | <https://github.com/unicode-org/icu4x> |
| zeroize | 1.9.1 | Apache-2.0 OR MIT | <https://github.com/RustCrypto/utils> |
| zerotrie | 0.2.5 | Unicode-3.0 | <https://github.com/unicode-org/icu4x> |
| zerovec | 0.11.8 | Unicode-3.0 | <https://github.com/unicode-org/icu4x> |
| zerovec-derive | 0.11.6 | Unicode-3.0 | <https://github.com/unicode-org/icu4x> |
| zip | 2.6.1 | MIT | <https://github.com/zip-rs/zip2.git> |
| zmij | 1.0.23 | MIT | <https://github.com/dtolnay/zmij> |
| zopfli | 0.8.4 | Apache-2.0 | <https://github.com/zopfli-rs/zopfli> |
| zune-core | 0.5.3 | MIT OR Apache-2.0 OR Zlib | <https://github.com/etemesi254/zune-image> |
| zune-jpeg | 0.5.15 | MIT OR Apache-2.0 OR Zlib | <https://github.com/etemesi254/zune-image/tree/dev/crates/zune-jpeg> |
| zvariant | 5.15.1 | MIT | <https://github.com/z-galaxy/zbus/> |
| zvariant_derive | 5.15.1 | MIT | <https://github.com/z-galaxy/zbus/> |
| zvariant_utils | 4.2.0 | MIT | <https://github.com/z-galaxy/zbus/> |
<!-- moonruster-crates:end -->

## Add-on files in release bundles

Release bundles carry unmodified copies of the add-on files pinned under `addons:` in [`installer/package.yaml`](installer/package.yaml). The bundle builder downloads them; they are not part of this repository.

- OctoEverywhere: the release source archive from <https://github.com/QuinnDamerell/OctoPrint-OctoEverywhere>, licensed under the GNU Affero General Public License version 3. The archive includes its `LICENSE`.
- Obico (moonraker-obico): the release source archive from <https://github.com/TheSpaghettiDetective/moonraker-obico>, licensed under the GNU Affero General Public License version 3. The archive includes its `LICENSE` and the prebuilt Janus WebRTC server it ships. On the printer, Valve Oil adds its own launcher, `installer/system/vo_obico.py`, beside the unmodified source.
- Python source archives from PyPI, which the printer builds into packages: each carries its own license.
- Python wheels from PyPI, including pip: each wheel carries its own license in its `.dist-info` directory.

Tailscale is not carried in release bundles. When the operator installs the Tailscale add-on, the printer downloads Tailscale's own unmodified build for arm64 from <https://pkgs.tailscale.com>, pinned by sha256 under `addons:`. Tailscale is licensed under the BSD 3-Clause License; its source is at <https://github.com/tailscale/tailscale>.

ZeroTier is not carried in release bundles either. When the operator installs the ZeroTier add-on, the printer downloads ZeroTier's own unmodified Debian 11 package for arm64 from <https://download.zerotier.com>, pinned by sha256 under `addons:`, and keeps only its `zerotier-one` program. ZeroTier's agent is licensed under the Mozilla Public License 2.0, and the other components in ZeroTier's build under the ZeroTier Source-Available License for Non-Commercial Use; its source and both licences are at <https://github.com/zerotier/ZeroTierOne>.

## Apprise in release bundles

Release bundles carry unmodified Python wheels from PyPI of [Apprise](https://github.com/caronc/apprise), licensed under the BSD 2-Clause License, and of the packages it needs, pinned under `system_optimizations.apprise` in [`installer/package.yaml`](installer/package.yaml). The bundle builder downloads them; they are not part of this repository. Each wheel carries its own license in its `.dist-info` directory.

## libsmb2 and libnfs

- Source: <https://github.com/sahlberg/libsmb2> (`libsmb2-7.0.0`, commit `62a861a043fadb69ee375464efb17e94099f8f76`) and <https://github.com/sahlberg/libnfs> (`libnfs-8.1.0`, commit `5c48d277783073a1be5aa3ce8ff1ca9a690c20a0`), by Ronnie Sahlberg and contributors
- License: GNU Lesser General Public License 2.1 or later. libnfs's NFS protocol definitions and the files made from them are under the simplified BSD license.
- License texts: [`LICENSES/LGPL-2.1.txt`](LICENSES/LGPL-2.1.txt) and [`LICENSES/libnfs-BSD.txt`](LICENSES/libnfs-BSD.txt), also beside the sources with each project's `COPYING`
- Paths:
  - `rust/crates/vo-share/vendor/` (the client libraries' sources, unmodified)
  - `installer/system/vo_services/vo-services`, which has them linked in for the network share

## Montserrat

- Source: <https://github.com/google/fonts/tree/main/ofl/montserrat> (`Montserrat[wght].ttf` at commit `76fca9fd0bb4ea46583f92e978660f3984ab9442`, font version 9.000), from <https://github.com/JulietaUla/Montserrat>
- Copyright 2024 The Montserrat.Git Project Authors
- License: SIL Open Font License 1.1
- License text: [`LICENSES/Montserrat-OFL-1.1.txt`](LICENSES/Montserrat-OFL-1.1.txt), also beside the font as `scripts/fonts/OFL.txt`
- Paths:
  - `scripts/fonts/Montserrat-VF.ttf` (unmodified, renamed; used to build, not shipped)
  - `installer/system/touchscreen/touch-ui.bin`, `installer/system/touchscreen/installing.png`, and `installer/system/touchscreen/updating.png`, which carry glyphs that [`scripts/render_touchscreen_images.py`](scripts/render_touchscreen_images.py) rasterizes from it
  - `installer/system/vo_services/vo-services`, whose VO screen carries the font unmodified and draws text from it

## Noto Sans SC

- Source: <https://github.com/google/fonts/tree/main/ofl/notosanssc> (`NotoSansSC[wght].ttf` at commit `2894aab31764f10f29c421bdfd2340d3b382d384`, font version 2.004)
- Copyright 2014-2021 Adobe (http://www.adobe.com/), with Reserved Font Name 'Source'
- License: SIL Open Font License 1.1
- License text: [`LICENSES/NotoSansSC-OFL-1.1.txt`](LICENSES/NotoSansSC-OFL-1.1.txt), also beside the subset as `scripts/fonts/OFL-NotoSansSC.txt`
- Paths:
  - `scripts/fonts/NotoSansSC-VF.ttf`, a subset made with fontTools 4.61.1 `pyftsubset` and its default options, variable `wght` kept, to build, not shipped on its own. It holds GB2312's symbols (rows 1 to 9) and level 1 hanzi (rows 16 to 55), U+3000 to U+303F, U+FF00 to U+FFEF, and every other CJK character in `rust/crates/vo-screen/src/`, `rust/crates/vo-screen/locales/`, and the VO UI messages the VO screen shows. Montserrat draws the Latin text.
  - `installer/system/vo_services/vo-services`, whose VO screen carries the subset and draws Chinese text from it

## M PLUS 1

- Source: <https://github.com/google/fonts/tree/main/ofl/mplus1> (`MPLUS1[wght].ttf` at commit `badb95c58fccad31fa1c5c29c5dcbced87d695ec`), from <https://github.com/coz-m/MPLUS_FONTS>
- Copyright 2021 The M+ FONTS Project Authors (https://github.com/coz-m/MPLUS_FONTS)
- License: SIL Open Font License 1.1
- License text: [`LICENSES/MPLUS1-OFL-1.1.txt`](LICENSES/MPLUS1-OFL-1.1.txt), also beside the subset as `scripts/fonts/OFL-MPLUS1.txt`
- Paths:
  - `scripts/fonts/MPLUS1-VF.ttf`, a subset made with fontTools 4.61.1 `pyftsubset` and its default options, variable `wght` kept, to build, not shipped on its own. It holds U+3000 to U+30FF, U+FF00 to U+FFEF, and every other CJK character that M PLUS 1 has in `rust/crates/vo-screen/src/`, `rust/crates/vo-screen/locales/ja.json`, and the messages in `ui/src/i18n/locales/ja/` the VO screen shows.
  - `installer/system/vo_services/vo-services`, whose VO screen carries the subset and draws Japanese text from it while the screen is in Japanese

## VO screen

- Source: [`rust/crates/vo-screen/`](rust/crates/vo-screen/), built into `installer/system/vo_services/vo-services` (see "Rust crates in vo-services" above for the crates it links)
- It carries Montserrat (above), Noto Sans SC (above), M PLUS 1 (above), and the path data of the lucide icons in [`rust/crates/vo-screen/src/gfx/icons.rs`](rust/crates/vo-screen/src/gfx/icons.rs), from lucide-react 1.71.0 under the ISC license (some icons MIT, from Feather), with the license text in [`LICENSES/lucide-ISC.txt`](LICENSES/lucide-ISC.txt).

## Valve Oil UI

`ui/` is repository-authored and covered by the repository license, except as follows.

- `ui/src/qidi/` and `ui/src/workers/` port logic from this project's Fluidd fork, <https://github.com/thelegendtubaguy/fluidd> (GPL-3.0-only), as credited in each file's header: the QIDI Box, printer warnings, Valve Oil status and add-ons, bed soak, and the G-code preview parser.
- `ui/src/styles.css` keeps component styles adapted from Beautiful UI, <https://github.com/slev12397/beautiful-ui>, Copyright (c) 2026 Shane Levine, under the MIT License, with Valve Oil's own colors. The full text is in [`LICENSES/Beautiful-UI-MIT.txt`](LICENSES/Beautiful-UI-MIT.txt).
- The build bundles npm packages, chiefly React and React DOM (MIT), lucide-react (ISC), CodeMirror (MIT), xterm.js with its fit, search, and web-links addons (`@xterm/*`, MIT), and the Montserrat typeface from `@fontsource-variable/montserrat` (SIL Open Font License 1.1). Their versions are pinned in `ui/package-lock.json`, and each build writes their license texts to `licenses.md`, which the installer ships with the build.

## OpenSpec-generated workflow files

- Source: <https://github.com/Fission-AI/OpenSpec>
- License: MIT
- License text: [`LICENSES/OpenSpec-MIT.txt`](LICENSES/OpenSpec-MIT.txt)
- Paths:
  - `.agents/skills/.openspec-target`
  - `.agents/skills/openspec/`
  - `.agents/skills/openspec-*/SKILL.md`

## Additional project license

`.agents/skills/qidi-firmware-release-update/SKILL.md` is licensed under the MIT License declared in that file. The full text is available in [`LICENSES/QIDI-firmware-release-update-MIT.txt`](LICENSES/QIDI-firmware-release-update-MIT.txt).

## QIDI stock material

The following paths contain QIDI firmware configuration material:

- `config/`, excluding project-authored additions and the separately identified third-party components above.
- `installer/stock/qidi-max4-defaults/firmwares/*/config/`, excluding the separately identified third-party components above.

Snapshot source: <https://github.com/thelegendtubaguy/Qidi-Max4-Defaults>

No standalone license for the remaining QIDI-authored configuration material was found in the source snapshots. The repository license does not replace or override any QIDI rights in that material. Embedded copyright and license notices remain in effect.
