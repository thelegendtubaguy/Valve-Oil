// The fitted hotend, on a button that opens the choice: one tap for a type and a nozzle size, and Add for one that isn't
// listed. No printer can tell which hotend is fitted.
import { useMemo, useState } from 'react'
import { ChevronRight, Plus, Trash2 } from 'lucide-react'
import { CancelButton, confirm, Dialog, Field, SectionLabel, Stepper } from '../ui'
import { attempt } from '../toast'
import { useBusy } from '../../lib/browser'
import { optionalText } from '../../lib/json'
import { runGcode, useKlippyReady, usePrinter } from '../../state/printer'
import { t } from '../../i18n'
import { addHotend, chooseHotend, hotendName, hotendTypes, NAME_LENGTH, NOZZLE, readHotends, removeHotends, type Hotend } from './hotend'

export function useHotends(): { all: Hotend[]; fitted: Hotend | null } {
  const { raw, chosen } = usePrinter((s) => ({ raw: s.status.vo_pressure_curve?.hotends, chosen: optionalText(s.status.vo_pressure_curve?.hotend) }))
  return useMemo(() => {
    const all = readHotends(raw)
    return { all, fitted: all.find((h) => h.id === chosen) ?? null }
  }, [raw, chosen])
}

export function HotendButton({ className = '' }: { className?: string }) {
  const { fitted } = useHotends()
  const off = useHotendOff()
  const [open, setOpen] = useState(false)
  if (!fitted) return null
  return (
    <>
      <button type="button" className={`btn justify-between ${className}`} disabled={off} onClick={() => setOpen(true)}>
        {/* The size stays after a name that's too long. */}
        <span className="flex min-w-0 gap-1">
          <span className="truncate">{fitted.name}</span>
          <span className="flex-none">{fitted.size} mm</span>
        </span>
        <ChevronRight size={15} className="flex-none text-ink-3" />
      </button>
      {open && <HotendDialog onClose={() => setOpen(false)} />}
    </>
  )
}

/** Klipper takes no choice now: it's stopped, or it measures a filament with this hotend. */
function useHotendOff() {
  const ready = useKlippyReady()
  const measuring = usePrinter((s) => s.status.vo_pressure_curve?.running === true)
  return !ready || measuring
}

// The sizes QIDI sells line up under each other. A type with any other size, or one twice, shows its own in order.
const COLUMN: Record<number, string> = { 0.2: 'sm:col-start-1', 0.4: 'sm:col-start-2', 0.6: 'sm:col-start-3', 0.8: 'sm:col-start-4' }

/** `size` is the nozzle size to offer for a hotend that's added. */
export function HotendDialog({ onClose, size = 0.4 }: { onClose: () => void; size?: number }) {
  const { all, fitted } = useHotends()
  const off = useHotendOff()
  const [adding, setAdding] = useState(false)
  const [busy, whileBusy] = useBusy()
  const run = (command: string) => whileBusy(() => attempt(() => runGcode(command).then(() => true)))
  const choose = async (h: Hotend) => {
    if (h.id === fitted?.id || (await run(chooseHotend(h)))) onClose()
  }
  const remove = async (name: string, hotends: Hotend[]) => {
    if (await confirm({ title: t('common.remove_named', { name }), body: t('tune.hotend.remove_body'), confirm: t('common.remove'), danger: true })) void run(removeHotends(hotends))
  }
  if (adding) return <AddHotend size={size} onBack={() => setAdding(false)} onAdded={onClose} />
  return (
    <Dialog
      open
      onClose={onClose}
      title={t('tune.hotend.title')}
      footer={
        <>
          <button type="button" className="btn mr-auto" disabled={off} onClick={() => setAdding(true)}>
            <Plus size={15} /> {t('tune.hotend.add')}
          </button>
          <button type="button" className="btn" onClick={onClose}>
            {t('common.close')}
          </button>
        </>
      }
    >
      <div className="grid divide-y divide-line">
        {hotendTypes(all).map(({ name, hotends }) => {
          const lined = hotends.every((h) => COLUMN[h.size]) && new Set(hotends.map((h) => h.size)).size === hotends.length
          const own = hotends.filter((h) => h.own)
          return (
            <div key={name} role="group" aria-label={name} className="flex flex-wrap items-center gap-x-4 gap-y-2 py-3 first:pt-0 last:pb-0">
              <span className="flex min-w-[130px] flex-1 items-center gap-1 font-semibold">
                <span className="min-w-0 [overflow-wrap:anywhere]">{name}</span>
                {own.length > 0 && !own.some((h) => h.id === fitted?.id) && (
                  <button type="button" className="iconbtn -my-1" disabled={off || busy} title={t('common.remove_named', { name })} aria-label={t('common.remove_named', { name })} onClick={() => void remove(name, own)}>
                    <Trash2 size={14} />
                  </button>
                )}
              </span>
              <span className="grid grid-cols-[repeat(4,62px)] gap-1.5">
                {hotends.map((h) => (
                  <button key={h.id} type="button" className={`choice num px-0! ${lined ? COLUMN[h.size] : ''} ${h.id === fitted?.id ? 'on' : ''}`} disabled={off || busy} aria-pressed={h.id === fitted?.id} aria-label={hotendName(h)} onClick={() => void choose(h)}>
                    {h.size}
                  </button>
                ))}
              </span>
            </div>
          )
        })}
      </div>
    </Dialog>
  )
}

function AddHotend({ size: offered, onBack, onAdded }: { size: number; onBack: () => void; onAdded: () => void }) {
  const [name, setName] = useState('')
  const [size, setSize] = useState(offered)
  const { all } = useHotends()
  const off = useHotendOff()
  const [busy, whileBusy] = useBusy()
  const cant = off || busy || !name.trim()
  const add = async () => {
    if (!cant && (await whileBusy(() => attempt(() => runGcode(addHotend(all, name, size)).then(() => true))))) onAdded()
  }
  return (
    <Dialog
      open
      onClose={onBack}
      title={t('tune.hotend.add')}
      footer={
        <>
          <CancelButton onClick={onBack} />
          <button type="button" className="btn btn-primary" disabled={cant} onClick={() => void add()}>
            {t('common.add')}
          </button>
        </>
      }
    >
      {/* The dialog can be opened from inside another one, whose form a submit here must not reach. */}
      <form className="grid grid-cols-1 gap-4" onSubmit={(e) => (e.preventDefault(), e.stopPropagation(), void add())}>
        <Field label={t('common.name')}>
          <input className="field" autoFocus autoComplete="off" maxLength={NAME_LENGTH} value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <div className="grid w-[190px] gap-1.5">
          <SectionLabel>{t('tune.hotend.size')}</SectionLabel>
          <Stepper value={size} onChange={setSize} min={NOZZLE.min} max={NOZZLE.max} step={0.1} digits={2} unit="mm" label={t('tune.hotend.size')} />
        </div>
        {/* Enter adds it. */}
        <button type="submit" hidden />
      </form>
    </Dialog>
  )
}
