# Реестр локализованных поверхностей vo-screen

Этот реестр фиксирует полный набор штатных native-fixture состояний, используемый для проверки английского и русского интерфейса. Каждый идентификатор ниже отрисовывается в обоих языках штатной командой `vo-services screen render` в PNG 800×480. Имена fixture — идентификаторы проверки, а не текст интерфейса.

## Автоматические границы перевода

- Каталог содержит 411 английских ключей.
- В production-исходниках найдено 356 вызовов `ui.tr("…")`/`i18n::text(…, "…")` с литеральным ключом; ключей без русского соответствия — 0.
- Динамические вызовы получают только конечные app-owned перечисления либо специальные helpers (`heater_label`, этапы запуска, состояния, кнопки). Неизвестные имена нагревателей, этапов и внешние ошибки возвращаются дословно.
- Тесты отдельно закрепляют неизменность пользовательского имени профиля `Settings`, неизвестного объекта Klipper `Settings`, пользовательских файлов/SSID и неизвестных внешних сообщений.

## Оставшийся латинский текст в русских рендерах

Оставшийся латинский текст классифицирован как не принадлежащий переводу:

| Класс | Примеры | Почему остаётся дословно |
|---|---|---|
| Названия продуктов и компонентов | Valve Oil, QIDI, QIDI Box, Box, Klipper, Moonraker, Fluidd, Spoolman, Bambu Lab, MIFARE, NTAG, RGB, USB, Wi‑Fi | Собственные имена и технические стандарты. Box и QIDI Box пишутся так же, как в английском тексте |
| Пользовательские данные | QIDI Max 4, Workshop, Workshop-2G, имена файлов и папок, QIDI PLA Matte, Polymaker PolyLite PETG | Имя принтера, SSID, файл, папка, материал или профиль должны сохраняться дословно |
| Внешняя диагностика | `Moonraker request timed out`, `MCU … shutdown`, `Internal error on command: G28`, ответы status service | Неизвестный текст Klipper/Moonraker/status service не переводится и показывается после русского app-owned пояснения |
| Идентификаторы и обозначения | X, Y, Z, XYZ, THR, G-code, API, QD_Update, версии, IP-адреса | Команды, коды и идентификаторы не локализуются |
| Тестовые expected-English литералы | Английские ветви unit/integration tests | Проверяют английский default/fallback и не являются русским display output |

## Native fixture states (124)

### QIDI Box, RFID и филамент (10)

- `box`
- `box-external`
- `box-failed`
- `box-heat`
- `box-heating`
- `box-off`
- `box-slot-at-box`
- `box-slot-edit`
- `box-tag-failed`
- `box-tag-write`

### Главный экран и состояние системы (12)

- `emergency-stop-confirm`
- `home`
- `home-heating`
- `home-ready`
- `home-ru`
- `klipper-disconnected`
- `klipper-error`
- `klipper-shutdown`
- `klipper-startup`
- `klipper-stopped`
- `klipper-stopped-ru`
- `toast`

### Заставки и ожидание (11)

- `saver-clock`
- `saver-clock-12-hour`
- `saver-clock-ru`
- `saver-gallery`
- `saver-logo`
- `saver-off`
- `saver-rain`
- `saver-spools`
- `saver-stats`
- `standby`
- `standby-12-hour`

### Настройки, сеть и обновления (40)

- `name-edit`
- `settings-about`
- `settings-about-12-hour`
- `settings-network`
- `settings-network-empty`
- `settings-network-error`
- `settings-network-loading`
- `settings-network-no-adapter`
- `settings-network-scanning`
- `settings-printer`
- `settings-screen`
- `settings-screen-confirm-qidi`
- `settings-screen-confirm-retry`
- `settings-screen-confirm-vo`
- `settings-screen-failed`
- `settings-screen-ru`
- `settings-screen-switching`
- `settings-screensaver`
- `settings-updates`
- `settings-updates-confirm-uninstall`
- `settings-updates-confirm-update`
- `settings-updates-loading`
- `settings-updates-progress`
- `settings-updates-reconnecting`
- `settings-updates-running`
- `settings-updates-unavailable`
- `settings-updates-uninstall-failed`
- `settings-updates-uninstall-running`
- `settings-updates-usb-busy`
- `settings-updates-usb-checking`
- `settings-updates-usb-confirm`
- `settings-updates-usb-failed`
- `settings-updates-usb-mixed`
- `settings-updates-usb-newer`
- `settings-updates-usb-older`
- `settings-updates-usb-same`
- `settings-updates-usb-starting`
- `time-zone`
- `time-zone-nested`
- `wifi-join`

### Печать, пауза, завершение и предупреждения (25)

- `cancel-ask`
- `finished`
- `objects`
- `objects-ask`
- `pause-at-layer`
- `preheat`
- `preheat-empty`
- `print-start`
- `printing`
- `printing-paused-box-step`
- `printing-paused-external`
- `printing-ru`
- `probe-notice`
- `probe-notice-refused`
- `probe-notice-unknown`
- `probe-offset-notice-error`
- `probe-offset-notice-sending`
- `runout`
- `runout-external`
- `runout-to-external`
- `spool-choice`
- `temps-chart`
- `tune`
- `tune-keypad`
- `tune-temp-step`

### Управление движением, нагревом, вентиляторами и светом (13)

- `control-fans`
- `control-fans-empty`
- `control-heat`
- `control-heat-keypad`
- `control-lights`
- `control-lights-empty`
- `control-lights-picker`
- `control-move`
- `control-move-extrude-cold`
- `control-move-speed-keypad`
- `control-move-unhomed`
- `control-move-unhomed-ask`
- `control-move-unhomed-on`

### Файлы и подготовка печати (13)

- `files-empty`
- `files-error`
- `files-folder-empty`
- `files-folders`
- `files-folders-empty`
- `files-grid`
- `files-in-folder`
- `files-list`
- `files-loading`
- `mesh-picker`
- `print-setup`
- `print-setup-box-off`
- `print-setup-external`
