import { useEffect, useRef, useState } from 'react'
import { Camera, Pencil, Plus, SlidersHorizontal, Trash2, VideoOff } from 'lucide-react'
import { Choices, confirm, Dialog, DialogActions, Empty, Loading, Spinner } from '../ui'
import { attempt } from '../toast'
import { useBusy } from '../../lib/browser'
import { resolveAddress } from '../../lib/page'
import { client, useConnected } from '../../state/printer'
import { useCamera } from '../../state/camera'
import { CameraPicture, isPrinterCamera } from './CameraPicture'
import { InputRow, Row, SettingsCard, TextField, ToggleRow } from './common'
import { stillEveryMs, useCameraSource, useSnapshots } from '../camera-stills'
import { stopOnRemove, useOnScreen, usePageVisible, useReconnectKey } from '../visibility'
import { withCacheBust } from './snapshots'
import { t } from '../../i18n'

// Moonraker's webcams (server.webcams.*), the same list Fluidd and the slicers use, with Fluidd's camera form.
export type Webcam = {
  uid?: string
  name: string
  enabled: boolean
  service: string
  location?: string
  icon?: string
  target_fps: number
  target_fps_idle: number
  stream_url: string
  snapshot_url: string
  flip_horizontal: boolean
  flip_vertical: boolean
  rotation: number
  aspect_ratio?: string
  source?: string
  extra_data?: Record<string, unknown>
}

// Fluidd's stream types (app.setting.camera_type_options).
const services = (): { value: string; label: string }[] => [
  { value: 'mjpegstreamer-adaptive', label: t('settings.cameras.service.mjpeg_adaptive') },
  { value: 'mjpegstreamer', label: t('settings.cameras.service.mjpeg') },
  { value: 'uv4l-mjpeg', label: t('settings.cameras.service.uv4l') },
  { value: 'hlsstream', label: t('settings.cameras.service.hls') },
  // Names of the streaming programs.
  { value: 'webrtc-camerastreamer', label: 'WebRTC (camera-streamer)' }, // i18n-ignore
  { value: 'webrtc-go2rtc', label: 'WebRTC (go2rtc)' }, // i18n-ignore
  { value: 'webrtc-mediamtx', label: 'WebRTC (MediaMTX)' }, // i18n-ignore
  { value: 'ipstream', label: t('settings.cameras.service.ip') },
  { value: 'iframe', label: t('settings.cameras.service.iframe') },
]
const serviceLabel = (s: string) => services().find((x) => x.value === s)?.label ?? s

// Fluidd's defaults for a new camera (Globals.DEFAULTS), the stream QIDI's printers serve.
export const NEW_CAMERA: Webcam = {
  name: '',
  enabled: true,
  service: 'mjpegstreamer-adaptive',
  target_fps: 15,
  target_fps_idle: 5,
  stream_url: '/webcam/?action=stream',
  snapshot_url: '/webcam/?action=snapshot',
  flip_horizontal: false,
  flip_vertical: false,
  rotation: 0,
  aspect_ratio: '4:3',
}

export function useWebcams(): Webcam[] | null {
  const [cams, setCams] = useState<Webcam[] | null>(null)
  const open = useConnected()
  useEffect(() => {
    if (!open) return
    client
      .call<{ webcams: Webcam[] }>('server.webcams.list')
      .then((r) => setCams(r.webcams))
      .catch(() => setCams([]))
    const off = client.on('notify_webcams_changed', (p) => {
      const list = (p[0] as { webcams?: Webcam[] } | undefined)?.webcams
      if (Array.isArray(list)) setCams(list)
    })
    return () => void off()
  }, [open])
  return cams
}

/** A webcam's address as this page reaches it: relative ones are on the printer's web server. */
export const camUrl = (url: string) => {
  try {
    return resolveAddress(url, client.httpBase)
  } catch {
    return url
  }
}

export function CameraSettings() {
  const cams = useWebcams()
  const [editing, setEditing] = useState<Webcam | null>(null)
  const settable = useCamera() != null
  const [picture, setPicture] = useState(false)

  const remove = async (cam: Webcam) => {
    if (!cam.uid) return
    const ok = await confirm({ title: t('common.remove_named', { name: cam.name }), body: t('settings.cameras.remove_confirm', { name: cam.name }), confirm: t('common.remove'), danger: true })
    if (ok) await attempt(() => client.call('server.webcams.delete_item', { uid: cam.uid }))
  }

  return (
    <SettingsCard
      title={t('settings.sections.cameras.label')}
      icon={<Camera size={14} />}
      aside={
        <button className="btn btn-sm" onClick={() => setEditing({ ...NEW_CAMERA })}>
          <Plus size={13} /> {t('settings.cameras.add')}
        </button>
      }
    >
      {cams == null ? (
        <Loading className="py-4" size={16} />
      ) : cams.length === 0 ? (
        <Empty>{t('settings.cameras.empty')}</Empty>
      ) : (
        cams.map((cam) => (
          <div key={cam.uid ?? cam.name} className="flex flex-wrap items-center gap-3 py-3 first:pt-0 last:pb-0">
            <div className="h-[54px] w-[96px] flex-none overflow-hidden rounded-lg bg-[#14161b]">
              <Snapshot cam={cam} />
            </div>
            {/* The picture has a line of its own where the name and buttons don't fit beside it. */}
            <div className="flex min-w-[210px] flex-1 flex-wrap items-center gap-x-3 gap-y-2">
              <div className="min-w-[120px] flex-1">
                <div className="flex flex-wrap items-center gap-2 font-medium [overflow-wrap:anywhere]">
                  {cam.name}
                  {!cam.enabled && <span className="pill tone-muted pill-sm">{t('common.off')}</span>}
                </div>
                <div className="text-[12.5px] text-ink-3 [overflow-wrap:anywhere]">
                  {serviceLabel(cam.service)} · <span className="code text-[12px]">{cam.stream_url}</span>
                </div>
                {cam.source === 'config' && <div className="text-[12px] text-ink-3">{t('settings.common.managed_by_config')}</div>}
              </div>
              <div className="ml-auto flex flex-none items-center gap-1">
                {settable && isPrinterCamera(cam) && (
                  <button className="btn btn-sm mr-1" onClick={() => setPicture(true)}>
                    <SlidersHorizontal size={13} /> {t('settings.cameras.picture.open')}
                  </button>
                )}
                {cam.source !== 'config' && (
                  <>
                    <button className="iconbtn" onClick={() => setEditing({ ...NEW_CAMERA, ...cam })} aria-label={t('common.edit_named', { name: cam.name })} title={t('settings.cameras.edit')}>
                      <Pencil size={16} />
                    </button>
                    <button className="iconbtn" onClick={() => remove(cam)} aria-label={t('common.remove_named', { name: cam.name })} title={t('settings.cameras.remove')}>
                      <Trash2 size={16} />
                    </button>
                  </>
                )}
              </div>
            </div>
          </div>
        ))
      )}
      {editing && <CameraDialog camera={editing} names={(cams ?? []).filter((c) => c.uid !== editing.uid).map((c) => c.name)} onClose={() => setEditing(null)} />}
      {picture && <CameraPicture onClose={() => setPicture(false)} />}
    </SettingsCard>
  )
}

/** How often a camera's tile in the list shows a new still. */
export const TILE_REFRESH_MS = 10_000
/** A small still from the camera's snapshot address, refreshed now and then while the tab is shown. */
function Snapshot({ cam }: { cam: Webcam }) {
  const off = !cam.enabled || !cam.snapshot_url || cam.service === 'iframe'
  const { src, failed } = useSnapshots(off ? null : camUrl(cam.snapshot_url), TILE_REFRESH_MS)
  if (off || failed || !src)
    return (
      <div className="grid h-full place-items-center text-[#9aa1ad]">
        {(off || failed) && <VideoOff size={16} />}
      </div>
    )
  return <img src={src} alt="" className="h-full w-full object-cover" style={{ transform: camTransform(cam) }} />
}

const camTransform = (c: Pick<Webcam, 'flip_horizontal' | 'flip_vertical' | 'rotation'>) =>
  [c.flip_horizontal ? 'scaleX(-1)' : '', c.flip_vertical ? 'scaleY(-1)' : '', c.rotation ? `rotate(${c.rotation}deg)` : ''].join(' ') || undefined

const ASPECT = /^\d+(\.\d+)?:\d+(\.\d+)?$/

function CameraDialog({ camera, names, onClose }: { camera: Webcam; names: string[]; onClose: () => void }) {
  const [c, setC] = useState<Webcam>(camera)
  const [saving, whileSaving] = useBusy()
  const set = <K extends keyof Webcam>(k: K, v: Webcam[K]) => setC((x) => ({ ...x, [k]: v }))
  const serviceList = services()
  const name = c.name.trim()
  const errors = [
    !name && t('settings.cameras.error.name_required'),
    names.includes(name) && t('settings.cameras.error.name_taken'),
    !c.stream_url.trim() && t('settings.cameras.error.stream_required'),
    !c.snapshot_url.trim() && t('settings.cameras.error.snapshot_required'),
    c.service === 'mjpegstreamer-adaptive' && !(c.target_fps > 0) && t('settings.cameras.error.fps_required'),
    c.service === 'iframe' && !ASPECT.test(c.aspect_ratio ?? '') && t('settings.cameras.error.aspect_invalid'),
  ].filter(Boolean) as string[]

  const save = async () => {
    const { source: _source, ...entry } = { ...c, name, stream_url: c.stream_url.trim(), snapshot_url: c.snapshot_url.trim() }
    const ok = await whileSaving(() => attempt(() => client.call('server.webcams.post_item', entry as unknown as Record<string, unknown>)))
    if (ok !== undefined) onClose()
  }

  return (
    <Dialog
      open
      size="wide"
      onClose={onClose}
      title={camera.uid ? t('settings.cameras.edit') : t('settings.cameras.add')}
      footer={
        <>
          {errors.length > 0 && <span className="mr-auto text-[12.5px] text-ink-3">{errors[0]}</span>}
          <DialogActions onCancel={onClose} onConfirm={save} disabled={errors.length > 0 || saving} label={<>{saving && <Spinner size={13} />}{camera.uid ? t('common.save') : t('common.add')}</>} />
        </>
      }
    >
      <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
        <div className="@container grid grid-cols-1 content-start divide-y divide-line">
          <ToggleRow title={t('common.enable')} checked={c.enabled} onChange={(v) => set('enabled', v)} />
          <InputRow title={t('common.name')} value={c.name} onChange={(e) => set('name', e.target.value)} autoFocus={!camera.uid} />
          <Row title={t('settings.cameras.stream_type')} wide>
            <select className="field" value={c.service} onChange={(e) => set('service', e.target.value)} aria-label={t('settings.cameras.stream_type')}>
              {serviceList.map((s) => (
                <option key={s.value} value={s.value}>
                  {s.label}
                </option>
              ))}
              {!serviceList.some((s) => s.value === c.service) && <option value={c.service}>{c.service}</option>}
            </select>
          </Row>
          <InputRow title={t('settings.cameras.stream_url')} className="code" type="url" spellCheck={false} value={c.stream_url} onChange={(e) => set('stream_url', e.target.value)} />
          <InputRow title={t('settings.cameras.snapshot_url')} className="code" type="url" spellCheck={false} value={c.snapshot_url} onChange={(e) => set('snapshot_url', e.target.value)} />
          {c.service === 'mjpegstreamer-adaptive' && (
            <>
              <Row title={t('settings.cameras.fps')} wide>
                <NumberInput value={c.target_fps} onChange={(v) => set('target_fps', v)} label={t('settings.cameras.fps')} />
              </Row>
              <Row title={t('settings.cameras.fps_idle')} wide>
                <NumberInput value={c.target_fps_idle} onChange={(v) => set('target_fps_idle', v)} label={t('settings.cameras.fps_idle')} />
              </Row>
            </>
          )}
          {c.service === 'iframe' && (
            <Row title={t('settings.cameras.aspect')} sub={t('settings.cameras.aspect_sub')} wide>
              <TextField value={c.aspect_ratio ?? ''} onSave={(v) => set('aspect_ratio', v)} placeholder="16:9" label={t('settings.cameras.aspect')} />
            </Row>
          )}
          <Row title={t('settings.cameras.rotate')}>
            <Choices value={c.rotation} onChange={(v) => set('rotation', v)} options={[0, 90, 180, 270].map((r) => ({ value: r, label: r ? `${r}°` : t('settings.cameras.rotate_none') }))} />
          </Row>
          <ToggleRow title={t('settings.cameras.flip_h')} checked={c.flip_horizontal} onChange={(v) => set('flip_horizontal', v)} />
          <ToggleRow title={t('settings.cameras.flip_v')} checked={c.flip_vertical} onChange={(v) => set('flip_vertical', v)} />
        </div>
        <div className="grid content-start gap-2">
          <div className="section-label">{t('settings.cameras.preview')}</div>
          <CameraPreview cam={c} />
        </div>
      </div>
    </Dialog>
  )
}

function NumberInput({ value, onChange, label }: { value: number; onChange: (v: number) => void; label: string }) {
  const [draft, setDraft] = useState(String(value))
  return (
    <input
      className="field num"
      inputMode="numeric"
      aria-label={label}
      value={draft}
      onChange={(e) => {
        setDraft(e.target.value)
        const n = Number(e.target.value)
        onChange(e.target.value.trim() !== '' && Number.isFinite(n) ? n : 0)
      }}
    />
  )
}

/** The camera as the form has it now: a stream, snapshots at the FPS target, a video, or the page. */
export function CameraPreview({ cam }: { cam: Webcam }) {
  const [failed, setFailed] = useState(false)
  // An MJPEG stream runs only while it can be seen, as Home's does, and ends when the form closes.
  const box = useRef<HTMLDivElement>(null)
  const pageVisible = usePageVisible()
  const onScreen = useOnScreen(box)
  const seen = pageVisible && onScreen
  const from = useCameraSource(camUrl(cam.stream_url), seen)
  const live = seen && from.known
  const adaptive = cam.service === 'mjpegstreamer-adaptive' || (['mjpegstreamer', 'uv4l-mjpeg', 'ipstream'].includes(cam.service) && from.stills)
  const address = camUrl(adaptive ? cam.snapshot_url : cam.stream_url)
  // A camera's own page keeps the address in the browser.
  const url = cam.service === 'iframe' ? address : from.at(address)
  // Another address or service tries again.
  const source = JSON.stringify([url, cam.service])
  const [tried, setTried] = useState(source)
  if (source !== tried) {
    setTried(source)
    setFailed(false)
  }
  const session = useReconnectKey(live)
  // Snapshots at the FPS target, each asked for once the last has arrived (as Fluidd's adaptive stream does). Without a
  // target, which the form refuses, one still.
  const frames = useSnapshots(adaptive && live ? url : null, stillEveryMs(from.stills ? 1 : cam.target_fps))

  const onError = () => {
    setFailed(true)
    from.check()
  }

  const ratio = ASPECT.test(cam.aspect_ratio ?? '') ? cam.aspect_ratio!.replace(':', ' / ') : '16 / 9'
  const style = { transform: camTransform(cam) }
  let body
  if (adaptive ? frames.failed : failed) body = <Unavailable text={t('settings.cameras.no_answer')} />
  else if (adaptive) body = frames.src ? <img src={frames.src} alt="" className="absolute inset-0 h-full w-full object-contain" style={style} /> : null
  else if (['mjpegstreamer', 'uv4l-mjpeg'].includes(cam.service))
    body = live ? <img ref={stopOnRemove} src={session ? withCacheBust(url, session) : url} alt="" className="absolute inset-0 h-full w-full object-contain" style={style} onError={onError} /> : null
  else if (cam.service === 'ipstream') body = <video src={url} autoPlay muted playsInline className="absolute inset-0 h-full w-full object-contain" style={style} onError={onError} />
  else if (cam.service === 'iframe') body = <iframe src={url} title={t('settings.cameras.preview_title')} className="absolute inset-0 h-full w-full border-0" style={style} />
  else body = <Unavailable text={t('settings.cameras.cant_preview')} />
  return (
    <div ref={box} className="relative w-full overflow-hidden rounded-[10px] bg-[#14161b]" style={{ aspectRatio: ratio }}>
      {body}
    </div>
  )
}

function Unavailable({ text }: { text: string }) {
  return (
    <div className="absolute inset-0 grid place-items-center p-4 text-center text-[12.5px] text-[#9aa1ad]">
      <span className="flex items-center gap-2">
        <VideoOff size={16} className="flex-none" /> {text}
      </span>
    </div>
  )
}
