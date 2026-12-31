// The printer's camera's own picture: its zoom, light and color, resolution, and frame rate. Each change shows at once.
import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react'
import { ChevronDown, SlidersHorizontal } from 'lucide-react'
import { Dialog, Spinner } from '../ui'
import { toast } from '../toast'
import { errorText } from '../../lib/browser'
import { usePrinter } from '../../state/printer'
import { cameraStore, postControl, postReset, postStream, postZoom, readCamera, useCamera } from '../../state/camera'
import { ADVANCED_CONTROLS, clamped, dragged, MOST_ZOOM, PICTURE_CONTROLS, ratesFor, shownControls, type CameraControl, type CameraState, type Zoom } from '../../state/camera-model'
import { CameraPreview, NEW_CAMERA, camUrl, useWebcams, type Webcam } from './Cameras'
import { Row, SettingsRowTarget, ToggleRow } from './common'
import { CAMERA_ROWS, searchRowProps } from './search-rows'
import { t } from '../../i18n'

/** Whether a camera is the printer's own, which this sets, rather than one the operator added. */
export const isPrinterCamera = (cam: Pick<Webcam, 'stream_url'>) => camUrl(cam.stream_url).split('?')[0] === camUrl('/webcam/')

type Draft = Zoom | number | boolean

/**
 * Changes on their way to the camera. A slider moves faster than the camera takes values, so one goes at a time and only
 * the newest of each waits. `drafts` has what was asked for until the camera has it.
 */
function useChanges() {
  const [drafts, setDrafts] = useState<Record<string, Draft>>({})
  const waiting = useRef(new Map<string, () => Promise<CameraState>>())
  const sending = useRef(false)
  const pump = async () => {
    if (sending.current) return
    sending.current = true
    for (let next; (next = waiting.current.entries().next().value); ) {
      const [key, send] = next
      waiting.current.delete(key)
      try {
        cameraStore.set(await send())
      } catch (e) {
        toast(errorText(e), 'error')
      }
      if (!waiting.current.has(key)) setDrafts(({ [key]: _sent, ...rest }) => rest)
    }
    sending.current = false
  }
  const change = (key: string, draft: Draft, send: () => Promise<CameraState>) => {
    setDrafts((d) => ({ ...d, [key]: draft }))
    waiting.current.set(key, send)
    void pump()
  }
  return { drafts, change }
}

export function CameraPicture({ row, onClose }: { row?: string; onClose: () => void }) {
  const state = useCamera()
  const webcam = useWebcams()?.find(isPrinterCamera) ?? NEW_CAMERA
  const printState = usePrinter((s) => s.status.print_stats?.state as string | undefined)
  const { drafts, change } = useChanges()
  const [working, setWorking] = useState<'stream' | 'reset' | null>(null)
  const [advanced, setAdvanced] = useState(() => ADVANCED_CONTROLS.some((id) => CAMERA_ROWS[id][0] === row))
  // What a print allows is the printer's to say.
  useEffect(() => void readCamera().catch(() => {}), [printState])
  if (!state) return null

  const { camera } = state
  // In the shape it has, whatever Moonraker was told, so a drag covers what it seems to.
  const cam = { ...webcam, aspect_ratio: camera.size?.replace('x', ':') ?? webcam.aspect_ratio }
  const zoom = (drafts.zoom as Zoom | undefined) ?? state.zoom
  const setZoom = (next: Zoom) => change('zoom', next, () => postZoom(next))
  const controls = state.controls.map((c) => (c.id in drafts ? ({ ...c, value: drafts[c.id] } as CameraControl) : c))
  const run = async (what: 'stream' | 'reset', send: () => Promise<CameraState>) => {
    setWorking(what)
    try {
      cameraStore.set(await send())
    } catch (e) {
      toast(errorText(e), 'error')
    }
    setWorking(null)
  }
  const setStream = (size: string, fps: number) => void run('stream', () => postStream(size, fps))
  const rows = (ids: Parameters<typeof shownControls>[1]) =>
    shownControls(controls, ids).map((control) => <ControlRow key={control.id} control={control} onChange={(value) => change(control.id, value, () => postControl(control.id, value))} />)
  const more = rows(ADVANCED_CONTROLS)

  return (
    <Dialog
      open
      size="wide"
      onClose={onClose}
      title={t('settings.cameras.picture.title')}
      footer={
        <>
          {state.changed && (
            <button className="btn mr-auto" disabled={working != null} onClick={() => void run('reset', postReset)}>
              {working === 'reset' && <Spinner size={13} />}
              {t('settings.cameras.picture.reset')}
            </button>
          )}
          <button className="btn btn-primary" onClick={onClose}>
            {t('common.done')}
          </button>
        </>
      }
    >
      <SettingsRowTarget.Provider value={row}>
        <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
          {/* The camera stays in view while its settings scroll by. */}
          <div className="max-md:contents md:@container md:sticky md:top-0 md:grid md:content-start md:gap-3 md:self-start">
            {/* A stream is the camera's or the zoom's from its first frame, so zooming in or out starts another. */}
            <PlacedPreview key={`${camera.size} ${state.zoom.factor > 1}`} cam={cam} zoom={zoom} working={working === 'stream'} onZoom={state.zoom_locked ? undefined : setZoom} />
            {state.zoom_locked ? (
              <Row {...searchRowProps(CAMERA_ROWS.zoom)} sub={t('settings.cameras.picture.zoom_locked')} beside>
                <span className="num">{zoomText(zoom.factor)}</span>
              </Row>
            ) : (
              <Row {...searchRowProps(CAMERA_ROWS.zoom)} sub={zoom.factor > 1 ? t('settings.cameras.picture.drag') : undefined} wide>
                <Slider label={t(CAMERA_ROWS.zoom[0])} value={zoom.factor} text={zoomText(zoom.factor)} min={1} max={MOST_ZOOM} step={0.1} onChange={(factor) => setZoom(clamped({ ...zoom, factor }))} />
              </Row>
            )}
          </div>
          <div className="@container grid grid-cols-1 content-start divide-y divide-line">
            {rows(PICTURE_CONTROLS)}
            {state.busy ? (
              <Row {...searchRowProps(CAMERA_ROWS.resolution)} sub={t('settings.cameras.picture.between_prints')} beside>
                <span className="num">{sizeText(camera.size)}</span>
              </Row>
            ) : (
              <>
                <Row {...searchRowProps(CAMERA_ROWS.resolution)} wide>
                  <select className="field" aria-label={t(CAMERA_ROWS.resolution[0])} value={camera.size ?? ''} disabled={working != null} onChange={(e) => {
                    const size = camera.sizes.find((s) => s.size === e.target.value)
                    if (size) setStream(size.size, Math.min(camera.fps ?? size.fps, size.fps))
                  }}>
                    {!camera.sizes.some((s) => s.size === camera.size) && <option value={camera.size ?? ''}>{sizeText(camera.size)}</option>}
                    {camera.sizes.map(({ size }) => <option key={size} value={size}>{sizeText(size)}</option>)}
                  </select>
                </Row>
                {camera.size && (
                  <Row {...searchRowProps(CAMERA_ROWS.rate)} wide>
                    <select className="field" aria-label={t(CAMERA_ROWS.rate[0])} value={camera.fps ?? ''} disabled={working != null} onChange={(e) => setStream(camera.size!, Number(e.target.value))}>
                      {camera.fps == null && <option value="" />}
                      {/* i18n-ignore: a unit */}
                      {ratesFor(camera).map((fps) => <option key={fps} value={fps}>{fps} fps</option>)}
                    </select>
                  </Row>
                )}
              </>
            )}
            {more.length > 0 && (
              <div className="py-3 last:pb-0">
                <button type="button" className="flex w-full items-center gap-2 border-0 bg-transparent p-0 text-left font-semibold text-ink" aria-expanded={advanced} onClick={() => setAdvanced(!advanced)}>
                  <SlidersHorizontal size={14} className="text-accent-ink" />
                  <span className="flex-1">{t('settings.cameras.picture.advanced')}</span>
                  <ChevronDown size={16} className={`flex-none text-ink-3 ${advanced ? 'rotate-180' : ''}`} />
                </button>
                {advanced && <div className="mt-3 grid grid-cols-1 divide-y divide-line">{more}</div>}
              </div>
            )}
          </div>
        </div>
      </SettingsRowTarget.Provider>
    </Dialog>
  )
}

const zoomText = (factor: number) => `${factor.toFixed(1)}×`
const sizeText = (size: string | null) => size?.replace('x', ' × ') ?? t('common.unknown')

function Slider({ label, value, text = String(value), min, max, step, onChange }: { label: string; value: number; text?: string; min: number; max: number; step: number; onChange: (v: number) => void }) {
  return (
    <div className="flex items-center gap-3">
      <input type="range" className="h-[34px] min-w-0 flex-1 accent-[var(--accent)]" aria-label={label} aria-valuetext={text} min={min} max={max} step={step} value={value} onChange={(e) => onChange(Number(e.target.value))} />
      <span className="num w-[5ch] flex-none text-right">{text}</span>
    </div>
  )
}

function ControlRow({ control, onChange }: { control: CameraControl; onChange: (value: number | boolean) => void }) {
  const setting = searchRowProps(CAMERA_ROWS[control.id])
  if (control.kind === 'switch') return <ToggleRow {...setting} checked={control.value} onChange={onChange} />
  if (control.kind === 'choice')
    return (
      <Row {...setting} wide>
        <select className="field" aria-label={setting.title} value={control.value} onChange={(e) => onChange(Number(e.target.value))}>
          {control.choices.map((choice) => <option key={choice} value={choice}>{flickerText(choice)}</option>)}
        </select>
      </Row>
    )
  // Some cameras have a control that is only on or off as a number.
  if (control.max - control.min === control.step) return <ToggleRow {...setting} checked={control.value === control.max} onChange={(on) => onChange(on ? control.max : control.min)} />
  return (
    <Row {...setting} wide>
      <Slider label={setting.title} value={control.value} min={control.min} max={control.max} step={control.step} onChange={onChange} />
    </Row>
  )
}

/** The only choice there is: the mains frequency lights flicker at, as Video4Linux numbers it. */
const flickerText = (choice: number) => [t('common.off'), '50 Hz', '60 Hz'][choice] ?? t('settings.cameras.picture.automatic')

/** An arrow key moves the view this share of what it shows. */
const KEY_SHARE = 0.1
const KEYS: Record<string, [number, number]> = { ArrowLeft: [1, 0], ArrowRight: [-1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] }

/** The camera live. While it is zoomed in, dragging it or the arrow keys choose what it shows. */
function PlacedPreview({ cam, zoom, working, onZoom }: { cam: Webcam; zoom: Zoom; working: boolean; onZoom?: (zoom: Zoom) => void }) {
  const box = useRef<HTMLDivElement>(null)
  const drag = useRef<{ id: number; x: number; y: number; from: Zoom } | null>(null)
  const moves = zoom.factor > 1 && onZoom != null
  const move = (dx: number, dy: number, from: Zoom) => {
    const el = box.current
    if (el && onZoom) onZoom(dragged(from, dx, dy, el.clientWidth, el.clientHeight, cam))
  }
  const onPointerDown = (e: PointerEvent) => {
    if (e.button !== 0) return
    drag.current = { id: e.pointerId, x: e.clientX, y: e.clientY, from: zoom }
    box.current?.setPointerCapture(e.pointerId)
  }
  const onPointerMove = (e: PointerEvent) => {
    const d = drag.current
    if (d?.id === e.pointerId) move(e.clientX - d.x, e.clientY - d.y, d.from)
  }
  const end = () => void (drag.current = null)
  const onKeyDown = (e: KeyboardEvent) => {
    const by = KEYS[e.key]
    const el = box.current
    if (!by || !el) return
    e.preventDefault()
    move(by[0] * KEY_SHARE * el.clientWidth, by[1] * KEY_SHARE * el.clientHeight, zoom)
  }
  const handlers = moves ? { onPointerDown, onPointerMove, onPointerUp: end, onPointerCancel: end, onKeyDown, tabIndex: 0, role: 'group', 'aria-label': t('settings.cameras.picture.drag') } : {}
  return (
    <div ref={box} className={`select-none max-md:sticky max-md:top-0 max-md:z-10 md:relative ${moves ? 'cursor-grab touch-none active:cursor-grabbing' : ''}`} onDragStart={(e) => e.preventDefault()} {...handlers}>
      <CameraPreview cam={cam} />
      {working && (
        <div className="absolute inset-0 grid place-items-center rounded-[10px] bg-black/60 text-white">
          <span className="flex items-center gap-2" role="status">
            <Spinner size={14} /> {t('settings.cameras.picture.restarting')}
          </span>
        </div>
      )}
    </div>
  )
}
