import { useRef, useState, type ReactNode } from 'react'
import { Archive, Download, Ellipsis, Film, Image as ImageIcon, ListChecks, Pencil, Play, Settings2, Trash2, Video } from 'lucide-react'
import { Card, Dialog, Empty, Loading, MenuButton, Spinner, Toggle, confirmDelete } from '../ui'
import { href } from '../../lib/router'
import { useBusy } from '../../lib/browser'
import { fmtDateTime, fmtSize } from '../../lib/format'
import { attempt, attemptShowing, toast } from '../toast'
import { client } from '../../state/printer'
import { deleteItem, downloadFile, downloadZip, hideDeleted } from '../../state/files'
import { CardCheck } from '../FileCard'
import { baseName } from '../files/fs'
import { PickedAction, SelectionBar, useSelection } from '../files/selection'
import { postTimelapseSettings, renderTimelapse, saveTimelapseFrames, useTimelapse, useTimelapseFiles } from '../../state/history'
import { frameFile, isBlocked, lastFrame, renderLength, TIMELAPSE_DEFAULTS, timelapseItems, type TimelapseItem, type TimelapseSettings } from './logic'
import { usePageVisible } from '../visibility'
import { t } from '../../i18n'

/** Fluidd's Timelapse page: the rendered videos, the current print's frames and render, and the settings. */
export function TimelapseTab() {
  const [render, setRender] = useState<null | { renderable: boolean }>(null)
  const active = useStatusShows()
  return (
    <div className="grid grid-cols-1 items-start gap-3.5 lg:grid-cols-[minmax(0,1fr)_minmax(320px,400px)]">
      {/* Beside the videos on a wide page. In one column the videos come first, unless this print has frames. */}
      <div className="contents lg:order-2 lg:grid lg:gap-3.5">
        <div className={active ? 'order-first' : 'max-lg:order-1'}>
          <StatusCard onRender={() => setRender({ renderable: true })} />
        </div>
        <div className="max-lg:order-2">
          <SettingsCard onRenderSettings={() => setRender({ renderable: false })} />
        </div>
      </div>
      <FilesCard />
      {render && <RenderSettingsDialog renderable={render.renderable} onClose={() => setRender(null)} />}
    </div>
  )
}

const isRendering = (render: { status: string } | null) => !!render && render.status !== 'success'

/** Whether the status card has frames, or a render under way, to show. */
const useStatusShows = () => useTimelapse((s) => !!lastFrame(s.lastFrame)?.uniqueCount || isRendering(s.render))

const settingsOrDefaults = (s: TimelapseSettings | null) => s ?? (TIMELAPSE_DEFAULTS as TimelapseSettings)

// ---------------------------------------------------------------------------------------------------------------

/** Fluidd's Timelapse Status card: the frames taken so far, a frame slider, Save frames, and Render. */
function StatusCard({ onRender }: { onRender: () => void }) {
  const info = useTimelapse((s) => s.lastFrame)
  const render = useTimelapse((s) => s.render)
  const frame = lastFrame(info)
  const count = frame?.uniqueCount ?? 0
  const [picked, setPicked] = useState(0)
  const [saving, whileSaving] = useBusy()
  const selected = picked && picked <= count ? picked : count
  const rendering = isRendering(render)
  const shows = useStatusShows()
  const progress = render?.status === 'running' ? render.progress : 0
  const latest = frame?.file && selected ? client.fileUrl('timelapse_frames', frameFile(frame.file, selected)) : null
  // A hidden page keeps the frame it showed rather than downloading each new one; it catches up when shown.
  const hidden = !usePageVisible()
  const shown = useRef(latest)
  if (!hidden || !latest || !shown.current) shown.current = latest
  const url = shown.current

  const save = async () => {
    const r = await whileSaving(() => attempt(saveTimelapseFrames))
    if (r?.status === 'finished' && r.zipfile) toast(t('history.timelapse.saved_frames', { file: r.zipfile.split('/').pop() }))
    else if (r?.status === 'skipped') toast(t('history.timelapse.no_frames_to_save'), 'error')
  }

  return (
    <Card title={t('history.timelapse.status_title')} icon={<Film size={14} />} aside={count ? t('history.timelapse.frames', { count }) : undefined}>
      {!shows ? (
        <div className="text-ink-3">{t('history.timelapse.no_frames')}</div>
      ) : (
        <>
          <div className="relative grid aspect-video place-items-center overflow-hidden rounded-xl well">
            {url && <img src={url} alt={t('history.timelapse.frame_n', { n: selected })} className="h-full w-full object-contain" style={{ filter: rendering ? `saturate(${progress}%)` : undefined }} />}
            {rendering && (
              <span className="absolute inset-0 grid place-items-center bg-black/35">
                <Ring value={progress} />
              </span>
            )}
          </div>
          <div className="mt-3 flex items-center gap-3">
            <span className="lbl w-[52px]">{t('history.timelapse.frame')}</span>
            <input
              type="range"
              className="min-w-0 flex-1 accent-[var(--accent)]"
              min={1}
              max={Math.max(1, count)}
              value={selected || 1}
              disabled={!count || rendering}
              onChange={(e) => setPicked(Number(e.target.value) === count ? 0 : Number(e.target.value))}
              aria-label={t('history.timelapse.frame')}
            />
            <span className="num w-[78px] text-right text-[12.5px] font-semibold text-ink-2">
              {selected || 0} / {count}
            </span>
          </div>
          {render?.status === 'started' && <div className="mt-2 text-[12.5px] text-ink-3">{render.msg}</div>}
          <div className="mt-3 flex flex-wrap justify-end gap-2">
            <button className="btn" disabled={!count || saving} onClick={save}>
              {saving ? <Spinner size={14} /> : <Archive size={15} />} {t('history.timelapse.save_frames')}
            </button>
            <button className="btn btn-primary" disabled={!count || rendering} onClick={onRender}>
              <Play size={15} /> {t('history.timelapse.render')}
            </button>
          </div>
        </>
      )}
    </Card>
  )
}

function Ring({ value }: { value: number }) {
  const r = 26
  const c = 2 * Math.PI * r
  return (
    <svg width={68} height={68} viewBox="0 0 68 68" role="img" aria-label={t('history.timelapse.rendering', { pct: Math.round(value) })}>
      <circle cx={34} cy={34} r={r} fill="none" stroke="rgb(255 255 255 / 0.25)" strokeWidth={5} />
      <circle cx={34} cy={34} r={r} fill="none" stroke="var(--accent)" strokeWidth={5} strokeLinecap="round" strokeDasharray={`${(value / 100) * c} ${c}`} transform="rotate(-90 34 34)" />
      <text x={34} y={39} textAnchor="middle" fill="#fff" fontSize={14} fontWeight={700}>
        {Math.round(value)}%
      </text>
    </svg>
  )
}

// ---------------------------------------------------------------------------------------------------------------

function Row({ title, sub, blocked, children }: { title: ReactNode; sub?: ReactNode; blocked?: boolean; children: ReactNode }) {
  return (
    <div className="flex min-h-[46px] items-center gap-3 border-b border-line py-2 last:border-b-0">
      <div className="min-w-0 flex-1">
        <div className="font-semibold">{title}</div>
        {(blocked || sub) && <div className="text-[12px] text-ink-3">{blocked ? t('history.timelapse.managed') : sub}</div>}
      </div>
      <div className="flex flex-none items-center">{children}</div>
    </div>
  )
}

function post(settings: Partial<TimelapseSettings>) {
  return attempt(() => postTimelapseSettings(settings))
}

/** Fluidd's Timelapse Settings card. Camera, mode, and parking are on the Settings screen, as in Fluidd. */
function SettingsCard({ onRenderSettings }: { onRenderSettings: () => void }) {
  const raw = useTimelapse((s) => s.settings)
  const s = settingsOrDefaults(raw)
  return (
    <Card title={t('history.timelapse.settings_title')} icon={<Settings2 size={14} />}>
      <Row title={t('history.timelapse.enabled')} blocked={isBlocked(raw, 'enabled') && !!raw}>
        <Toggle checked={s.enabled} disabled={isBlocked(raw, 'enabled')} onChange={(v) => post({ enabled: v })} label={t('history.timelapse.enabled')} />
      </Row>
      <Row title={t('history.timelapse.auto_render')} blocked={isBlocked(raw, 'autorender') && !!raw}>
        <Toggle checked={s.autorender} disabled={isBlocked(raw, 'autorender')} onChange={(v) => post({ autorender: v })} label={t('history.timelapse.auto_render')} />
      </Row>
      <Row title={t('history.timelapse.render_settings')}>
        <button className="btn btn-sm" onClick={onRenderSettings} disabled={!raw}>
          <Pencil size={13} /> {t('common.edit')}
        </button>
      </Row>
      <Row title={t('history.timelapse.camera_mode_parking')}>
        <a className="btn btn-sm" href={href('settings', 'camera')}>
          <Settings2 size={13} /> {t('history.timelapse.settings')}
        </a>
      </Row>
    </Card>
  )
}

/** A number setting that saves on Enter or leaving the field, when it's valid (0 or more). */
function NumField({ value, onSave, unit, disabled }: { value: number; onSave: (v: number) => void; unit?: string; disabled?: boolean }) {
  const [draft, setDraft] = useState<string | null>(null)
  const text = draft ?? String(value)
  const n = Number(text)
  const valid = text.trim() !== '' && Number.isFinite(n) && n >= 0
  const commit = () => {
    if (draft != null && valid && n !== value) onSave(n)
    setDraft(null)
  }
  return (
    <span className="relative inline-block w-[132px]">
      <input
        className="field num text-right"
        inputMode="decimal"
        value={text}
        disabled={disabled}
        aria-invalid={!valid}
        style={{ paddingRight: unit ? 16 + unit.length * 7.5 : undefined, ...(valid ? {} : { boxShadow: 'inset 0 0 0 1.5px var(--crimson)' }) }}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={commit}
        onKeyDown={(e) => {
          if (e.key === 'Enter') (e.target as HTMLInputElement).blur()
          if (e.key === 'Escape') setDraft(null)
        }}
      />
      {unit && <span className="pointer-events-none absolute top-1/2 right-2.5 -translate-y-1/2 text-[12px] font-semibold text-ink-3">{unit}</span>}
    </span>
  )
}

/** Fluidd's Render Settings dialog; opened from Render, it ends with Render and the estimated length. */
function RenderSettingsDialog({ renderable, onClose }: { renderable: boolean; onClose: () => void }) {
  const raw = useTimelapse((s) => s.settings)
  const info = useTimelapse((s) => s.lastFrame)
  const s = settingsOrDefaults(raw)
  const b = (k: string) => isBlocked(raw, k)
  const frames = lastFrame(info)?.count ?? 0
  const go = async () => {
    onClose()
    await attempt(renderTimelapse)
  }
  const toggle = (k: 'variable_fps' | 'saveframes' | 'previewimage', title: string) => (
    <Row title={title} blocked={b(k)}>
      <Toggle checked={s[k]} disabled={b(k)} onChange={(v) => post({ [k]: v })} label={title} />
    </Row>
  )
  const number = (k: 'output_framerate' | 'targetlength' | 'variable_fps_min' | 'variable_fps_max' | 'duplicatelastframe', title: string, unit: string) => (
    <Row title={title} blocked={b(k)}>
      <NumField value={s[k]} unit={unit} disabled={b(k)} onSave={(v) => post({ [k]: v })} />
    </Row>
  )
  return (
    <Dialog
      open
      onClose={onClose}
      title={t('history.timelapse.render_settings')}
      footer={
        renderable ? (
          <>
            <span className="mr-auto text-[12.5px] text-ink-3">{t('history.timelapse.estimated_length', { length: renderLength(frames, s) })}</span>
            <button className="btn btn-primary" onClick={go}>
              <Play size={15} /> {t('history.timelapse.render')}
            </button>
          </>
        ) : undefined
      }
    >
      {toggle('variable_fps', t('history.timelapse.variable_fps'))}
      {!s.variable_fps ? (
        number('output_framerate', t('history.timelapse.output_framerate'), 'fps')
      ) : (
        <>
          {number('targetlength', t('history.timelapse.target_length'), 's')}
          {number('variable_fps_min', t('history.timelapse.min_framerate'), 'fps')}
          {number('variable_fps_max', t('history.timelapse.max_framerate'), 'fps')}
        </>
      )}
      {toggle('saveframes', t('history.timelapse.save_frames'))}
      {number('duplicatelastframe', t('history.timelapse.duplicate_last_frames'), t('history.timelapse.frames_unit', { count: s.duplicatelastframe }))}
      <Row
        title={
          <span className="flex items-center gap-2">
            {t('history.timelapse.crf')}
            {s.constant_rate_factor !== TIMELAPSE_DEFAULTS.constant_rate_factor && !b('constant_rate_factor') && (
              <button className="btn btn-sm btn-ghost !px-1.5 !py-0 text-[12px]" onClick={() => post({ constant_rate_factor: TIMELAPSE_DEFAULTS.constant_rate_factor })}>
                {t('common.reset')}
              </button>
            )}
          </span>
        }
        sub={t('history.timelapse.crf_sub')}
        blocked={b('constant_rate_factor')}
      >
        <CrfSlider value={s.constant_rate_factor} disabled={b('constant_rate_factor')} />
      </Row>
      {toggle('previewimage', t('history.timelapse.thumbnail'))}
    </Dialog>
  )
}

function CrfSlider({ value, disabled }: { value: number; disabled: boolean }) {
  const [v, setV] = useState(value)
  // The printer's value replaces the slider's when it changes.
  const [saved, setSaved] = useState(value)
  if (value !== saved) {
    setSaved(value)
    setV(value)
  }
  return (
    <span className="flex items-center gap-2.5">
      <input type="range" min={0} max={51} value={v} disabled={disabled} className="w-[120px] accent-[var(--accent)] sm:w-[160px]" aria-label={t('history.timelapse.crf')} onChange={(e) => setV(Number(e.target.value))} onPointerUp={() => v !== value && post({ constant_rate_factor: v })} onKeyUp={() => v !== value && post({ constant_rate_factor: v })} />
      <span className="num w-6 text-right font-semibold">{v}</span>
    </span>
  )
}

// ---------------------------------------------------------------------------------------------------------------

/** The timelapse folder: each video with its thumbnail, to play, download, or delete. */
function FilesCard() {
  const files = useTimelapseFiles()
  const [open, setOpen] = useState<TimelapseItem | null>(null)
  const items = files ? timelapseItems(files) : null
  const videos = items?.filter((i) => i.kind === 'video').length ?? 0
  const { selected, select, selectAll, clear } = useSelection(items?.map((i) => i.key) ?? [])
  const picked = items?.filter((i) => selected.has(i.key)) ?? []
  return (
    <Card title={t('history.timelapse.files_title')} icon={<Video size={14} />} aside={items ? t('history.timelapse.videos', { count: videos }) : undefined}>
      {!items ? (
        <Loading size={22} />
      ) : items.length === 0 ? (
        <Empty>{t('history.timelapse.empty')}</Empty>
      ) : (
        <div className="grid gap-3">
          {picked.length ? (
            <SelectionBar count={picked.length} onClear={clear}>
              {picked.length < items.length && <PickedAction icon={<ListChecks size={14} />} label={t('files.browser.select_all')} onClick={selectAll} />}
              <PickedAction icon={<Download size={14} />} label={t('common.download')} onClick={() => download(picked)} />
              <PickedAction icon={<Trash2 size={14} />} label={t('common.delete')} danger onClick={() => remove(picked)} />
            </SelectionBar>
          ) : (
            // As tall as the selection's toolbar, so the videos stay put when it takes this row.
            <div className="flex min-h-12 items-center">
              <button className="btn btn-sm" onClick={selectAll}>
                <ListChecks size={14} /> {t('files.browser.select_all')}
              </button>
            </div>
          )}
          <div className="grid grid-cols-1 gap-3 min-[480px]:grid-cols-2 xl:grid-cols-3 wide:grid-cols-[repeat(auto-fill,minmax(300px,1fr))]">
            {items.map((it) => (
              <FileTile key={it.key} item={it} selected={selected.has(it.key)} onSelect={(on, shift) => select(it.key, on, shift)} onOpen={() => (it.kind === 'archive' || it.kind === 'other' ? downloadFile('timelapse', it.file.path) : setOpen(it))} />
            ))}
          </div>
        </div>
      )}
      {open && <PlayerDialog item={open} onClose={() => setOpen(null)} />}
    </Card>
  )
}

const fileUrl = (path: string) => client.fileUrl('timelapse', path)

/** One item downloads as it is, several as a zip. A video's preview image stays out of both. */
function download(items: TimelapseItem[]) {
  if (items.length === 1) return downloadFile('timelapse', items[0].file.path)
  attemptShowing(t('files.browser.preparing_zip'), () => downloadZip('timelapse', '', items.map(({ file }) => ({ kind: 'file', name: baseName(file.path), path: file.path, size: file.size }))))
}

/** Asks, then deletes the items, each video with its preview image. False when cancelled. */
async function remove(items: TimelapseItem[]) {
  const previewOf = (i: TimelapseItem) => (i.kind === 'video' ? i.poster : null)
  const [first] = items
  const ok = await (items.length === 1
    ? confirmDelete(t('history.timelapse.delete_title'), t(previewOf(first) ? 'history.timelapse.delete_body_paired' : 'history.timelapse.delete_body', { file: first.file.path }))
    : confirmDelete(t('files.browser.delete_title_items', { count: items.length }), t('files.browser.delete_body')))
  if (!ok) return false
  // Every item leaves the page at once, though Moonraker deletes them one at a time.
  const show = hideDeleted('timelapse', items.flatMap((i) => [i.file, previewOf(i)].filter((f) => f !== null)))
  for (const i of items) {
    const preview = previewOf(i)
    await attempt(async () => {
      await deleteItem('timelapse', { kind: 'file', ...i.file })
      if (preview) await deleteItem('timelapse', { kind: 'file', ...preview }).catch(() => {})
    })
  }
  show()
  return true
}

function FileTile({ item, selected, onSelect, onOpen }: { item: TimelapseItem; selected: boolean; onSelect: (on: boolean, shift: boolean) => void; onOpen: () => void }) {
  const [broken, setBroken] = useState(false)
  const Icon = item.kind === 'archive' ? Archive : item.kind === 'image' ? ImageIcon : Film
  return (
    <div className={`relative overflow-hidden rounded-xl well ${selected ? 'shadow-[0_0_0_2px_var(--accent)]' : ''}`}>
      <button className="group/open relative grid aspect-video w-full place-items-center border-0 bg-black/20 p-0 text-ink-3" onClick={onOpen} aria-label={t(item.kind === 'video' ? 'history.timelapse.play' : 'tune.phase.open_named', { name: item.title })}>
        {item.poster && !broken ? <img src={fileUrl(item.poster.path)} alt="" loading="lazy" className="h-full w-full object-cover" onError={() => setBroken(true)} /> : <Icon size={30} />}
        {item.kind === 'video' && (
          <span className="absolute grid h-11 w-11 place-items-center rounded-full bg-black/55 text-white transition group-hover/open:scale-110 group-hover/open:bg-black/70">
            <Play size={20} className="ml-0.5" fill="currentColor" />
          </span>
        )}
      </button>
      <CardCheck checked={selected} onChange={onSelect} label={t('common.select_named', { name: item.title })} />
      <div className="flex items-start gap-2 p-2.5">
        <div className="min-w-0 flex-1">
          <div className="truncate font-semibold" title={item.file.path}>
            {item.title}
          </div>
          <div className="text-[12px] text-ink-3">
            {fmtDateTime((item.when ?? item.file.modified) * 1000)} · <span className="whitespace-nowrap">{fmtSize(item.file.size)}</span>
            {item.kind === 'archive' ? ` · ${t('history.timelapse.kind_frames')}` : item.kind === 'image' ? ` · ${t('history.timelapse.kind_image')}` : ''}
          </div>
        </div>
        <MenuButton
          button={<Ellipsis size={16} />}
          label={t('history.timelapse.actions')}
          items={[
            { label: t('common.download'), icon: <Download size={15} />, onSelect: () => downloadFile('timelapse', item.file.path) },
            { label: t('common.delete'), icon: <Trash2 size={15} />, danger: true, onSelect: () => remove([item]) },
          ]}
        />
      </div>
    </div>
  )
}

function PlayerDialog({ item, onClose }: { item: TimelapseItem; onClose: () => void }) {
  return (
    <Dialog
      open
      onClose={onClose}
      size="wide"
      title={item.title}
      footer={
        <>
          <span className="mr-auto text-[12.5px] text-ink-3 max-sm:w-full">
            {fmtDateTime((item.when ?? item.file.modified) * 1000)} · {fmtSize(item.file.size)}
          </span>
          <button className="btn btn-danger" onClick={() => remove([item]).then((gone) => gone && onClose())}>
            <Trash2 size={15} /> {t('common.delete')}
          </button>
          <a className="btn" href={fileUrl(item.file.path)} download={item.file.path.split('/').pop()}>
            <Download size={15} /> {t('common.download')}
          </a>
        </>
      }
    >
      {item.kind === 'video' ? (
        <video key={item.file.path} className="block max-h-[70dvh] w-full rounded-lg bg-black" src={fileUrl(item.file.path)} poster={item.poster ? fileUrl(item.poster.path) : undefined} controls autoPlay playsInline />
      ) : (
        <img className="block max-h-[70dvh] w-full rounded-lg bg-black object-contain" src={fileUrl(item.file.path)} alt={item.title} />
      )}
    </Dialog>
  )
}
