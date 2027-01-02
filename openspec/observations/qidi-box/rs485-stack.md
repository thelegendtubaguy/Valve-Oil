# QIDI RS-485 device stack

Evidence qualifiers are defined in `openspec/observations/README.md`. Sources: the `01.01.07.01` Klipper extras (`box485.py`, `box485_multicolor.so`, `box_protocol.so`, `box485_buffer.so`, `box485_rack.so`, `box2base.so`) and the firmware manifest. No RS-485 device has been observed on a printer.

## Hardware and firmware

- **Runtime-confirmed:** the `01.01.07.01` firmware manifest lists `BOX485` `02.04.01.01` and `BUFFER` `02.05.01.01` alongside the USB Box's `BOX` `02.03.01.21`.
- **Config-confirmed:** the Plus 5 `01.01.02.01` manifest lists the same three versions with byte-identical images, and its `box485.py`, `box485_multicolor.so`, `box_protocol.so`, `box485_buffer.so`, `box485_rack.so`, `box2base.so`, and `[box485]` configuration match `01.01.07.01`. Plus 5 `01.01.01.06` and `01.01.01.07` ship no BOX485 or BUFFER image.
- **Static-recovered:** the RS-485 Box image is a polled STM32F103 application with no USB peripheral and no Klipper protocol (see `mcu-firmware.md`). An RS-485 Box is a different device from the USB Box, not a USB Box on a different link.
- **Config-confirmed:** `[box485]` opens `/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0` (a CH340 USB serial adapter) at 115200 baud. On a printer with only USB Boxes no such device exists, and `/dev/serial/by-id` lists only the Klipper MCUs.
- **Static-recovered:** `box2base` strings describe a brushless feed motor with an encoder, a five-way hub, a buffer with Hall sensors, RFID reads at power-on, drying, and a factory test mode (`BOX_TEST_MODE`). One error string names its Bambu Lab counterpart.

## Host module

- **Harness-recovered:** `box485.load_config` returns `box485_multicolor.Box485Manager`, a plain Python class. It reads `serial_port`, `baud`, `serial_timeout`, `hall_value`, `extrude_timeout`, `extrude_length`, `address_start`, `address_end` (default 247), `detect_pin`, and `rack_uuid`, and registers `klippy:ready` (`connect`), `klippy:disconnect`, and `klippy:shutdown` handlers.
- **Harness-recovered:** `connect` opens the port with pyserial `serial.Serial(port, baud, timeout=0.0)`. When the open fails it logs `【通信-串口】无法打开串口 <port>: <error>, 稍后重试...` once and `Can not find 485 device` from a reconnect timer every 2 s. Once open, receive and transmit run on reactor timers in Klipper's main thread (receive poll 0.5 s, transmit poll 0.1 s, 0.2 s gap between frames), with a 3 s heartbeat and 10 s discovery.
- **Harness-recovered:** registered commands: `BOX_ADDR_ASSIGN`, `BOX_ADDR_RELEASE`, `BOX_CLEAR_MCU_IDS`, `BOX_LIST`, `BOX_RESET_DEVICE`, `BOX_SAVE`, `GET_BUFFER_HALL`, `GET_MATERIAL_RACK_STATUS`, `GET_MATERIAL_RACK_STEPPER_DRIVER_CONFIG`, `GET_MATERIAL_RACK_STEPPER_MOTOR_CONFIG`, `GET_UUID`, `GET_VERSION`, `MATERIAL_RACK_LED_CONTROL`, `MATERIAL_RACK_SET_HALL_THRESHOLD`, `MATERIAL_RACK_STEPPER_MOTOR_CONTROL`, `QUERY_CURRENT_BOX_CHANNEL_FILAMENT`, `RACK_LIST`, `RACK_STEPPER_MOTOR_STOP`, the `SET_BUFFER_SINGLE_HALL_*` family, `SET_HALL_THRESHOLD`, `SET_MATERIAL_RACK_STEPPER_DRIVER_CONFIG`, `SET_MATERIAL_RACK_STEPPER_MOTOR_CONFIG`, `START_HALL_LOG`, `STOP_HALL_LOG`, and `TEST_HALL`.
- **Harness-recovered:** with no device, `get_status` returns `{"box_count": 0, "boxes": [], "buffer": {}}`.
- **Harness-recovered:** QIDI's log lines from these modules carry no module attribution: Cython creates no Python frames, so a `LogRecord` names whatever Python code called into them.

## Frame format

- **Harness-recovered:** a frame is `AA 55`, the device address, the command id, the payload length, the payload, and a CRC-16/ARC (polynomial `0xA001` reflected, initial value 0) of everything before it, big-endian. `box_protocol.CMD` maps command names to ids and `REV_SLAVE_CMD` maps them back. Device types are `multicolor` 1, `buffer` 2, and `rack` 3. Addresses `1`–`127` are leased to Boxes, `128` is the rack, and `129` the buffer.
- **Harness-recovered:** discovery broadcasts `GET_UUID` (command 1) to address 0 with a 4-byte payload that changes between broadcasts. A device answers `UUID_ACK` (command 2) with its 12-byte chip id and its type, and the host offers it an address with `SET_DEVICE_ADDR` (3), which the device confirms with `DEVICE_ADDR_ACK` (4). The Max 4, Plus 5, and Q2 builds send `SET_RFID_ENABLE` (45) with 0 to address 0 before the first broadcast, and the Smart 5's finds the same device without it. `installer/tests/gcode_flow/test_rs485_box.py` runs this against a simulated Box.
- **Harness-recovered:** the host saves a chip id as `box0_mcu_id` through `box3_mcu_id` (`MAX_PERSIST_BOX_SLOTS` 4) as soon as the device answers discovery. Without a device, starting up, `BOX_SAVE`, and an adapter nothing answers on save no id. Address leases go to `box485_leases` (24 h default lease). `BOX_CLEAR_MCU_IDS` saves `0` for all four, with or without a device.
- **Runtime-confirmed:** a test Max 4 on `01.01.07.02` with two USB Boxes and no RS-485 hardware had none of these variables (2026-12-03).
- **Unresolved, user report (issue #479):** an operator Max 4 on `01.01.07.02` with one USB Box had `box0_mcu_id` through `box3_mcu_id` saved. Their values weren't recorded. All four at once fits `BOX_CLEAR_MCU_IDS`, so a value that isn't a chip id is no evidence of RS-485 hardware.
- **Harness-recovered:** `box_device.BoxDevice` pauses a print with `pause_resume.send_pause_command` and a `PAUSE` script when its Box goes away (`QDE_004_058`, `Detected BOX offline`), whether or not the print uses the Box. It does the same for a Box's error and tangle reports.

## What the other modules use

Harness-recovered on the Max 4, Plus 5, Smart 5, and Q2 builds (2026-12-31), by leaving out `[box2base]` and `[box485]` and by blocking each import. In the string tables of every firmware `installer/package.yaml` lists, only these six and `multi_color_controller` name one of the six or `toolhead`'s `feed_move` and `unload_move` (**static-recovered**). The Q2C's six modules and `multi_color_controller.so` are the Q2's files (`installer/package.yaml`).

- `multi_color_controller`, `box_extras`, `box_stepper`, `box_autofeed`, and `box_rfid` import none of the six modules. `box485_multicolor` imports `box_device`, `box_protocol`, `box485_rack`, and `box485_buffer`, and `box_device` imports `box_protocol`. `box2base` imports none of them and looks up `box485`.
- With a USB Box, `multi_color_controller` uses its first adapter (`box_v1`) and never looks up `box2base` or `box485`. Its status and every other command answer the same without them.
- Without one it uses its second (`box_v2`). It looks up `box2base` for its status, which gives `loaded_slot` and the `box0_…` to `box3_…` fields, all empty with no Box. Without `box2base` these fields are missing and `loaded_slot` is null. Its `SET_ENABLE_RFID_READ` looks up `box485`, and without it Klipper shuts down.

## Misconfigured port

- **Unresolved, user report:** owners on firmware `1.1.3.x` reported that pointing `[box485] serial_port` at the USB Box id from `box.cfg` stops the `Can not find 485 device` lines, and that Box `bytes_retransmit` then climbs and the Box restarts mid-print. This fits the harness behavior, since box485 then reads that Klipper MCU's port every 0.5 s and takes bytes meant for Klipper, but it has not been reproduced here.

## Main MCU RS-485 diagnostics

- **Runtime-confirmed:** the main MCU (`QIDI_MAIN_V2_1.0.12`, firmware `02.01.01.12`) emits `#output: rs485_diag rb_drop=… uart_ore=… checksum_err=… resync=… discard=… frame_too_long=… tx_overflow=…` into `klippy.log` on a printer with only USB Boxes. Eleven lines appeared on 2026-10-30, with `checksum_err` between 1 and 9 and `resync` up to 4 while idle.
- **Static-recovered (mainboard `02.01.01.12`):** the counters belong to the mainboard's UART5 at 38400 baud, the bus to the closed-loop X and Y drivers; see [Closed-loop X/Y drivers](../qidi-platform.md#closed-loop-xy-drivers-max-4). It is not the `[box485]` adapter path, which runs on the host.
