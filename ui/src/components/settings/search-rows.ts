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
  reset: ['settings.general.reset'],
} as const satisfies Record<string, SettingSearchRow>

export const TOOLHEAD_ROWS = {
  invertZ: ['settings.toolhead.invert_z'],
  zAdjust: ['settings.toolhead.z_adjust', 'settings.toolhead.z_adjust_sub'],
  manualProbe: ['settings.toolhead.manual_probe', 'settings.toolhead.manual_probe_sub'],
  forceMove: ['settings.toolhead.force_move'],
  bedScrews: ['settings.toolhead.bed_screws', 'settings.toolhead.bed_screws_sub'],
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

// By the camera service's names for its controls (state/camera-model.ts).
export const CAMERA_ROWS = {
  zoom: ['settings.cameras.picture.zoom'],
  brightness: ['settings.cameras.picture.brightness'],
  contrast: ['settings.cameras.picture.contrast'],
  saturation: ['settings.cameras.picture.saturation'],
  sharpness: ['settings.cameras.picture.sharpness'],
  hue: ['settings.cameras.picture.hue'],
  white_balance_auto: ['settings.cameras.picture.white_balance_auto'],
  white_balance: ['settings.cameras.picture.white_balance'],
  exposure_auto: ['settings.cameras.picture.exposure_auto'],
  exposure: ['settings.cameras.picture.exposure'],
  gain: ['settings.cameras.picture.gain'],
  gamma: ['settings.cameras.picture.gamma'],
  backlight: ['settings.cameras.picture.backlight'],
  power_line: ['settings.cameras.picture.power_line'],
  resolution: ['settings.cameras.picture.resolution'],
  rate: ['settings.cameras.picture.rate'],
} as const satisfies Record<string, SettingSearchRow>

export const PASSWORD_ROWS = {
  current: ['settings.password.current'],
  next: ['settings.password.new'],
  confirm: ['settings.password.confirm'],
} as const satisfies Record<string, SettingSearchRow>

export function searchRowProps([key, sub]: SettingSearchRow) {
  return { id: settingAnchor(key), title: t(key), sub: sub && t(sub) }
}

export const hasRgbLight = (s: PrinterState) => s.objects.includes('neopixel RGB')

export const toolheadAvailability = (s: PrinterState) => ({
  bedScrews: !!s.settings.bed_screws,
  forceMove: !!s.settings.force_move?.enable_force_move,
})

export const timelapseAvailability = (s: TimelapseSettings) => ({
  on: s.enabled === true,
  hyperlapse: s.mode === 'hyperlapse',
  park: s.parkhead === true,
  customPark: s.parkpos === 'custom',
  manualRetract: s.fw_retract !== true,
  variableFps: s.variable_fps === true,
})
