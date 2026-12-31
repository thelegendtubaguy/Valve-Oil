import { t, type MessageKey } from '../../i18n'
import type { PrinterState } from '../../state/printer'
import type { TimelapseSettings } from '../history/logic'
import { settingAnchor } from './common'

// A row and its search result use the same message keys and anchor.
export type SettingSearchRow = readonly [title: MessageKey, description?: MessageKey]

export const GENERAL_ROWS = {
  printerName: ['settings.general.printer_name', 'settings.general.printer_name_sub'],
  color: ['common.color', 'settings.general.color_sub'],
  icon: ['settings.general.icon'],
  language: ['settings.general.language'],
  clock: ['settings.general.clock'],
  theme: ['settings.general.theme'],
  confirmEstop: ['settings.general.confirm_estop'],
  warnCpu: ['settings.general.warn_cpu', 'settings.general.warn_cpu_sub'],
  warnDrivers: ['settings.general.warn_drivers'],
  reset: ['settings.general.reset'],
} as const satisfies Record<string, SettingSearchRow>

export const TOOLHEAD_ROWS = {
  distances: ['settings.toolhead.distances', 'settings.toolhead.distances_sub'],
  moveLength: ['settings.toolhead.move_length'],
  xySpeed: ['settings.toolhead.xy_speed'],
  zSpeed: ['settings.toolhead.z_speed'],
  gcodeCoords: ['settings.toolhead.gcode_coords', 'settings.toolhead.gcode_coords_sub'],
  invertX: ['settings.toolhead.invert_x'],
  invertY: ['settings.toolhead.invert_y'],
  invertZ: ['settings.toolhead.invert_z'],
  extrudeLength: ['settings.toolhead.extrude_length'],
  extrudeSpeed: ['settings.toolhead.extrude_speed'],
  zAdjust: ['settings.toolhead.z_adjust', 'settings.toolhead.z_adjust_sub'],
  manualProbe: ['settings.toolhead.manual_probe', 'settings.toolhead.manual_probe_sub'],
  forceMove: ['settings.toolhead.force_move'],
  bedScrews: ['settings.toolhead.bed_screws', 'settings.toolhead.bed_screws_sub'],
  screwsTilt: ['settings.toolhead.screws_tilt', 'settings.toolhead.screws_tilt_sub'],
} as const satisfies Record<string, SettingSearchRow>

export const FILES_ROWS = {
  sortOrder: ['settings.files.sort_order', 'settings.files.sort_order_sub'],
  dragDrop: ['settings.files.drag_drop', 'settings.files.drag_drop_sub'],
  confirmClose: ['settings.files.confirm_close'],
  autoEdit: ['settings.files.auto_edit'],
} as const satisfies Record<string, SettingSearchRow>

export const PREVIEW_ROWS = {
  extrusionWidth: ['settings.gcode_preview.extrusion_width'],
  moveWidth: ['settings.gcode_preview.move_width'],
  retractionIcon: ['settings.gcode_preview.retraction_icon'],
  minLayerHeight: ['settings.gcode_preview.min_layer_height'],
  flipH: ['settings.gcode_preview.flip_h'],
  flipV: ['settings.gcode_preview.flip_v'],
  drawOrigin: ['settings.gcode_preview.draw_origin'],
  drawBackground: ['settings.gcode_preview.draw_background'],
  showAnimations: ['settings.gcode_preview.show_animations'],
  autoLoad: ['settings.gcode_preview.auto_load'],
  autoLoadMobile: ['settings.gcode_preview.auto_load_mobile'],
  autoFollow: ['settings.gcode_preview.auto_follow'],
  hideBoundingBox: ['settings.gcode_preview.hide_bounding_box'],
} as const satisfies Record<string, SettingSearchRow>

export const TOUCHSCREEN_ROWS = {
  brightness: ['control.outputs.brightness'],
  sleep: ['settings.touchscreen.sleep'],
  sleepDuringPrint: ['settings.touchscreen.sleep_during_print'],
  screensaver: ['settings.touchscreen.screensaver', 'settings.touchscreen.screensaver_sub'],
  caseLightSleep: ['settings.touchscreen.caselight_sleep', 'settings.touchscreen.caselight_sleep_sub'],
  rgbSleep: ['settings.touchscreen.rgb_sleep'],
} as const satisfies Record<string, SettingSearchRow>

export const TIMELAPSE_ROWS = {
  enabled: ['settings.timelapse.enabled'],
  camera: ['home.camera.camera'],
  mode: ['settings.timelapse.mode', 'settings.timelapse.mode_sub'],
  delayCompensation: ['settings.timelapse.delay_compensation', 'settings.timelapse.delay_compensation_sub'],
  verboseGcode: ['settings.timelapse.verbose_gcode'],
  parkHead: ['settings.timelapse.park_head'],
  autorender: ['settings.timelapse.autorender', 'settings.timelapse.autorender_sub'],
  variableFps: ['settings.timelapse.variable_fps', 'settings.timelapse.variable_fps_sub'],
  crf: ['settings.timelapse.crf', 'settings.timelapse.crf_sub'],
  duplicateFrames: ['settings.timelapse.duplicate_frames'],
  thumbnail: ['settings.timelapse.thumbnail'],
  saveFrames: ['settings.timelapse.save_frames', 'settings.timelapse.save_frames_sub'],
  hyperlapseCycle: ['settings.timelapse.hyperlapse_cycle'],
  parkPosition: ['settings.timelapse.park_position'],
  parkX: ['settings.timelapse.park_x'],
  parkY: ['settings.timelapse.park_y'],
  parkZHop: ['settings.timelapse.park_z_hop'],
  parkSpeed: ['settings.timelapse.park_speed'],
  parkTime: ['settings.timelapse.park_time'],
  fwRetract: ['settings.timelapse.fw_retract'],
  retractDistance: ['settings.timelapse.retract_distance'],
  retractSpeed: ['settings.timelapse.retract_speed'],
  extrudeDistance: ['settings.timelapse.extrude_distance'],
  extrudeSpeed: ['settings.timelapse.extrude_speed'],
  targetLength: ['settings.timelapse.target_length'],
  minFps: ['settings.timelapse.min_fps'],
  maxFps: ['settings.timelapse.max_fps'],
  outputFps: ['settings.timelapse.output_fps'],
} as const satisfies Record<string, SettingSearchRow>

export const PASSWORD_ROWS = {
  current: ['settings.password.current'],
  next: ['settings.password.new'],
  confirm: ['settings.password.confirm'],
} as const satisfies Record<string, SettingSearchRow>

export function searchRowProps([key, sub]: SettingSearchRow) {
  return { id: settingAnchor(key), title: t(key), sub: sub && t(sub) }
}

// Only Trinamic drivers report overheating.
export const hasTrinamicDrivers = (s: PrinterState) => s.objects.some((object) => /^tmc\d+ /.test(object))
export const hasRgbLight = (s: PrinterState) => s.objects.includes('neopixel RGB')

export const toolheadAvailability = (s: PrinterState) => ({
  bedScrews: !!s.settings.bed_screws,
  screwsTilt: !!s.settings.screws_tilt_adjust,
  forceMove: !!s.settings.force_move?.enable_force_move,
})

export const timelapseAvailability = (s: TimelapseSettings) => ({
  hyperlapse: s.mode === 'hyperlapse',
  park: s.parkhead === true,
  customPark: s.parkpos === 'custom',
  manualRetract: s.fw_retract !== true,
  variableFps: s.variable_fps === true,
})
