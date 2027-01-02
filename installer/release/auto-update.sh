#!/bin/sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cd "$SCRIPT_DIR"
if [ ! -f installer/runtime/bootstrap.py ]; then
  cd "$(dirname -- "$(dirname -- "$SCRIPT_DIR")")"
fi
# vo-auto-update.service sets VO_CHECK_IF_DUE for its hourly run. Whether the update check is due is read here, from what
# the last one left (installer/runtime/update_due.py), as starting Python to find that it isn't takes seconds of CPU.
check_due() {
  home=$(dirname -- "$SCRIPT_DIR")
  data=$home/printer_data
  last=$home/.cache/valve-oil/next-check
  read -r boot enrolled experimental began due left start end 2>/dev/null < "$last" || return 0
  this_boot=
  read -r this_boot 2>/dev/null < "${VO_BOOT_ID_PATH:-/proc/sys/kernel/random/boot_id}" || return 0
  [ "$boot" = "$this_boot" ] || return 0
  now=$(date +%s)
  # A clock set back counts as due, too.
  { [ "$now" -ge "$began" ] && [ "$now" -lt "$due" ]; } 2>/dev/null || return 0
  is_enrolled=0 is_experimental=0
  [ ! -f "$data/.vo_auto_update_enrolled" ] || is_enrolled=1
  [ ! -f "$data/.vo_experimental_updates" ] || is_experimental=1
  [ "$enrolled$experimental" = "$is_enrolled$is_experimental" ] || return 0
  [ -f "$data/config/vo_state.yaml" ] || return 0
  for file in .vo_auto_update_settings.json config/vo_state.yaml config/vo_state.json; do
    [ ! "$data/$file" -nt "$last" ] || return 0
  done
  # A motor driver an install or update left without its firmware (closed_loop_firmware.py), which waits for an idle
  # printer at any hour. Not one that was sent it in this boot already.
  if [ -f "$data/.vo_motor_driver_firmware.json" ] \
    && ! grep -qF "\"boot\": \"$boot\"" "$data/.vo_motor_driver_firmware.json" 2>/dev/null; then
    left=1 start=any
  fi
  [ "$left" = 1 ] || return 1
  if [ "$start" != any ]; then
    hour=$(date +%H)
    hour=${hour#0}
    if [ "$start" -lt "$end" ]; then
      [ "$hour" -ge "$start" ] && [ "$hour" -lt "$end" ] || return 1
    else
      [ "$hour" -ge "$start" ] || [ "$hour" -lt "$end" ] || return 1
    fi
  fi
  case $(wget -q -T 5 -t 1 -O - "http://127.0.0.1:7125/printer/objects/query?print_stats=state" 2>/dev/null) in
    *'"printing"'* | *'"paused"'*) return 1 ;;
  esac
  return 0
}
if [ -n "${VO_CHECK_IF_DUE:-}" ] && ! check_due; then
  exit 0
fi
unset VO_CHECK_IF_DUE

command -v python3 >/dev/null 2>&1 || {
  echo "Missing required tool: python3" >&2
  exit 1
}
if [ "$#" -eq 1 ] && { [ "$1" = "--version" ] || [ "$1" = "-v" ]; }; then
  exec python3 -I -S installer/runtime/bootstrap.py "$1"
fi
exec python3 -I -S installer/runtime/bootstrap.py auto-update --plain "$@"
