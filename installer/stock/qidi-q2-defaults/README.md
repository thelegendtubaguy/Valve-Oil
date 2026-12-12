# QIDI Q2 stock config snapshots

Source repository: https://github.com/thelegendtubaguy/Qidi-Q2-Defaults

Runtime restore path: `installer/runtime/legacy_manual_install.py`. Legacy manual-install reset selects the restore root by detected firmware. See [PORTING.md](PORTING.md) for how QIDI's Q2 macros map to the other printers'.

Bundled restore root:

- `installer/stock/qidi-q2-defaults/firmwares/01.01.03.04/config/`

Firmware `01.01.03.04` files use defaults commit `3bc54e2c31fe43ead9a0c1f14b2e07d06875fbdb`, release archive `QD_Q2_01.01.03.04_20261123_Release.zip` with SHA-256 `fef2290a30f7d19cb725f182829b05698a7c15c9e08ad0d762ccc69f610507bd`, firmware-manifest SHA-256 `1157fccdf014bdf1e02a4007bb64defdd768b2822637b5e1fa4f2475238ba7f9`, and SOC payload `QD_Q2_SOC_01.01.03.04_20261123_Release_NA` with SHA-256 `a76610fbe07f1c2b04e5b12d018fc6ce8805e73e89ee46a46a90200741692a09`.

The snapshot keeps QIDI's line endings (CRLF in `printer.cfg`, `timelapse.cfg` and the `klipper-macros-qd/` files); only copyright e-mail addresses are redacted.

Excluded runtime files: `config/MCU_ID.cfg`, `config/box.cfg`, `config/fluidd.cfg`, `config/saved_variables.cfg`, and `config/saved_variables.cfg.bak`.
