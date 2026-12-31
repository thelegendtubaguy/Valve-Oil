// The printer's camera (vo-services camera at /vo-camera/api): what the service answers, and what the UI makes of it.
import { t, type MessageKey } from '../i18n'
import { isRecord, text } from '../lib/json'

/** The controls the dialog shows, by the service's names, in its order. A camera has some of them. */
export const PICTURE_CONTROLS = ['brightness', 'contrast', 'saturation', 'sharpness', 'hue', 'white_balance_auto', 'white_balance'] as const
export const ADVANCED_CONTROLS = ['exposure_auto', 'exposure', 'gain', 'gamma', 'backlight', 'power_line'] as const
export type ControlId = (typeof PICTURE_CONTROLS)[number] | (typeof ADVANCED_CONTROLS)[number]

export type CameraControl = { id: ControlId } & (
  | { kind: 'range'; value: number; min: number; max: number; step: number }
  | { kind: 'switch'; value: boolean }
  | { kind: 'choice'; value: number; choices: number[] }
)
/** The middle of what is shown runs from 0 at the picture's left and top to 1. A factor of 1 shows it whole. */
export type Zoom = { factor: number; x: number; y: number }
export type CameraState = {
  /** Null while the printer's camera isn't connected. */
  camera: { size: string | null; fps: number | null; sizes: { size: string; fps: number }[]; rates: number[] } | null
  controls: CameraControl[]
  /** Whether a control was set here, so Reset has something to put back. */
  changed: boolean
  zoom: Zoom
  busy: boolean
  zoom_locked: boolean
}

export const MOST_ZOOM = 4

/** The controls that apply now: a manual value only while its automatic one is off. */
export function shownControls(controls: CameraControl[], ids: readonly ControlId[]): CameraControl[] {
  const automatic = (id: ControlId) => controls.find((c) => c.id === id)?.value === true
  return ids.flatMap((id) => controls.filter((c) => c.id === id && !((id === 'white_balance' || id === 'exposure') && automatic(`${id}_auto`))))
}

/** The frame rates to pick from at a size, with the one set now. */
export function ratesFor(camera: NonNullable<CameraState['camera']>): number[] {
  const most = camera.sizes.find((s) => s.size === camera.size)?.fps ?? Math.max(...camera.rates)
  return [...new Set([...camera.rates.filter((fps) => fps <= most), ...(camera.fps ? [camera.fps] : [])])].sort((a, b) => a - b)
}

type Turned = { flip_horizontal: boolean; flip_vertical: boolean; rotation: number }

/**
 * The zoom after the picture was dragged by `dx` and `dy` pixels. `width` and `height` are the picture's as the camera
 * sends it, before the page turns it (`cam`), so the drag is turned back first.
 */
export function dragged(zoom: Zoom, dx: number, dy: number, width: number, height: number, cam: Turned): Zoom {
  const angle = (-cam.rotation * Math.PI) / 180
  const [fx, fy] = [cam.flip_horizontal ? -dx : dx, cam.flip_vertical ? -dy : dy]
  const [px, py] = [fx * Math.cos(angle) - fy * Math.sin(angle), fx * Math.sin(angle) + fy * Math.cos(angle)]
  return clamped({ ...zoom, x: zoom.x - px / width / zoom.factor, y: zoom.y - py / height / zoom.factor })
}

/** With the middle where the picture still fills what is shown. */
export function clamped(zoom: Zoom): Zoom {
  const half = 0.5 / zoom.factor
  const inside = (v: number) => Math.min(1 - half, Math.max(half, v))
  return { factor: zoom.factor, x: inside(zoom.x), y: inside(zoom.y) }
}

// The service's codes, each with its own message (settings.cameras.picture.error.<code>).
const CODES = ['camera', 'value', 'save', 'refused', 'busy', 'timelapse', 'restart']
const NO_SERVICE = 'service'

export class CameraError extends Error {
  constructor(code: string) {
    super(t(`settings.cameras.picture.error.${CODES.includes(code) ? code : NO_SERVICE}` as MessageKey))
    this.name = 'CameraError'
  }
}
export const noCameraService = () => new CameraError(NO_SERVICE)
export const cameraRefusal = (answer: unknown) => new CameraError(isRecord(answer) ? text(answer.code) : NO_SERVICE)
