import { createContext, useContext, useEffect, useState, type ComponentProps, type ReactNode } from 'react'
import { ChevronDown, LoaderCircle, Plus, X } from 'lucide-react'
import { Card, Spinner, Stepper, Toggle } from '../ui'
import { useUiSetting, type UI_DEFAULTS, type UiSettingPath } from './fluidd'
import { t } from '../../i18n'

// Building blocks for Settings and System → Updates: a card of rows, each a title with an optional
// explanation on the left and its control on the right, stacking on phones.

export const SettingsRowTarget = createContext<string | undefined>(undefined)
export const settingAnchor = (id: string) => `setting-${id}`

export function focusSetting(id: string) {
  const row = document.getElementById(settingAnchor(id))
  if (!row) return
  row.scrollIntoView({ block: 'nearest' })
  row.focus({ preventScroll: true })
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return
  const off = { outlineColor: 'transparent', easing: 'steps(1, end)' }
  const on = { outlineColor: 'var(--accent)', easing: 'steps(1, end)' }
  // Let the destination scroll into view before the highlight peaks.
  row.animate?.([
    off,
    { ...on, offset: 0.2 },
    { ...off, offset: 0.48 },
    { ...on, offset: 0.67 },
    { outlineColor: 'var(--accent)' },
  ], { delay: 220, duration: 1300 })
}

export function SettingsCard({ title, icon, aside, children, footer }: { title: ReactNode; icon?: ReactNode; aside?: ReactNode; children: ReactNode; footer?: ReactNode }) {
  return (
    <Card title={title} icon={icon} aside={aside}>
      <div className="@container grid grid-cols-1 divide-y divide-line">{children}</div>
      {footer && <CardFooter>{footer}</CardFooter>}
    </Card>
  )
}

/** A card closed until it's asked for, for settings most people never change. Closed, it says what's inside. */
export function FoldedCard({ title, icon, about, open = false, children }: { title: string; icon?: ReactNode; about: string; open?: boolean; children: ReactNode }) {
  const [shown, setShown] = useState(open)
  return (
    <section className="card">
      <button type="button" className="flex w-full items-center gap-3 border-0 bg-transparent p-0 text-left text-ink" aria-expanded={shown} onClick={() => setShown(!shown)}>
        <span className="flex min-w-0 flex-1 flex-col gap-0.5">
          <span className="flex items-center gap-2 font-semibold">
            <span className="text-accent-ink">{icon}</span> {title}
          </span>
          {!shown && <span className="truncate text-[12.5px] text-ink-3">{about}</span>}
        </span>
        <ChevronDown size={16} className={`flex-none text-ink-3 ${shown ? 'rotate-180' : ''}`} />
      </button>
      {shown && <div className="@container mt-4 grid grid-cols-1 divide-y divide-line">{children}</div>}
    </section>
  )
}

/** A line of small print below a card's contents. */
export function CardFooter({ children }: { children: ReactNode }) {
  return <div className="mt-3 border-t border-line pt-2.5 text-[12px] text-ink-3">{children}</div>
}

/**
 * One setting. `wide` gives the control a fixed width beside the text, for fields and steppers, and the whole row where
 * the card is narrow. `beside` keeps a small control, such as a switch, beside the text at any width.
 */
export function Row({ title, sub, children, wide, beside, id, className = '' }: { title: ReactNode; sub?: ReactNode; children?: ReactNode; wide?: boolean; beside?: boolean; id?: string; className?: string }) {
  const target = useContext(SettingsRowTarget)
  const selected = !!target && id === settingAnchor(target)
  useEffect(() => {
    if (!selected) return
    // Wait for the page's scroll reset. Rows loaded after navigation take focus when they appear.
    const frame = requestAnimationFrame(() => focusSetting(target))
    return () => cancelAnimationFrame(frame)
  }, [selected, target])
  const highlight = selected ? 'rounded-md outline-2 outline-offset-2 outline-accent motion-reduce:outline-4' : ''
  return (
    <div className={`flex ${beside ? '' : 'flex-wrap'} items-center gap-x-4 gap-y-2 py-3 first:pt-0 last:pb-0 ${highlight} ${className}`} id={id} tabIndex={id ? -1 : undefined} role={id ? 'group' : undefined} aria-labelledby={id ? `${id}-label` : undefined}>
      <div className={`${beside ? 'min-w-0' : 'min-w-[min(220px,100%)]'} flex-1`}>
        <div className="font-medium" id={id ? `${id}-label` : undefined}>{title}</div>
        {sub && <div className="mt-0.5 text-[12.5px] text-ink-3">{sub}</div>}
      </div>
      {children != null && <div className={wide ? 'w-full @min-[420px]:ml-auto @min-[420px]:max-w-[280px]' : beside ? 'flex flex-none items-center gap-2' : 'ml-auto flex min-w-0 max-w-full flex-wrap items-center justify-end gap-2 *:justify-end-safe'}>{children}</div>}
    </div>
  )
}

export function ToggleRow({ title, sub, checked, onChange, disabled, id }: { title: ReactNode; sub?: ReactNode; checked: boolean; onChange: (v: boolean) => void; disabled?: boolean; id?: string }) {
  return (
    <Row id={id} title={title} sub={sub} beside>
      <Toggle checked={checked} onChange={onChange} disabled={disabled} label={typeof title === 'string' ? title : undefined} />
    </Row>
  )
}

/** A setting that is a text field, which its title names. */
export function InputRow({ title, sub, rowId, className = '', ...input }: { title: string; sub?: ReactNode; rowId?: string } & Omit<ComponentProps<'input'>, 'title'>) {
  return (
    <Row id={rowId} title={title} sub={sub} wide>
      <input className={`field ${className}`} aria-label={title} {...input} />
    </Row>
  )
}

/** A setting that is a number, which its title names. */
export function StepperRow({ title, sub, id, ...stepper }: { title: string; sub?: ReactNode; id?: string } & Omit<ComponentProps<typeof Stepper>, 'label'>) {
  return (
    <Row id={id} title={title} sub={sub} wide>
      <Stepper label={title} {...stepper} />
    </Row>
  )
}

const HOURS = Array.from({ length: 24 }, (_, hour) => hour)

/** A picker for a whole hour of the day, worded by `format`. */
export function HourSelect({ value, label, disabled, format, onChange }: { value: number; label: string; disabled: boolean; format: (hour: number) => string; onChange: (hour: number) => void }) {
  return (
    <select className="field w-auto" aria-label={label} value={value} disabled={disabled} onChange={(e) => onChange(Number(e.target.value))}>
      {HOURS.map((hour) => (
        <option key={hour} value={hour}>
          {format(hour)}
        </option>
      ))}
    </select>
  )
}

type UiSwitchPath = { [P in UiSettingPath]: (typeof UI_DEFAULTS)[P] extends boolean ? P : never }[UiSettingPath]

/** A switch for one of Fluidd's settings, read and saved by its path. */
export function UiToggleRow({ path, title, sub, id }: { path: UiSwitchPath; title: string; sub?: string; id?: string }) {
  const [checked, set] = useUiSetting(path)
  return <ToggleRow id={id} title={title} sub={sub} checked={checked} onChange={set} />
}

/** A switch whose change the printer is still saving: it shows a spinner, and `checked` is the value asked for. */
export function PendingToggleRow({ title, checked, pending, disabled, onChange }: { title: string; checked: boolean; pending: boolean; disabled: boolean; onChange: (v: boolean) => void }) {
  return (
    <label className="flex items-center gap-3 py-1">
      <div className="min-w-0 flex-1 font-medium">{title}</div>
      {pending && <LoaderCircle size={15} className="spin flex-none text-ink-3" />}
      <Toggle checked={checked} disabled={disabled} label={title} onChange={onChange} />
    </label>
  )
}

/** A card with only a line saying why there's nothing to show yet, with a spinner while it's on its way. */
export function WaitingCard({ title, icon, waiting, children }: { title: string; icon: ReactNode; waiting: boolean; children: ReactNode }) {
  return (
    <Card title={title} icon={icon}>
      <div className="flex items-center gap-2.5 text-ink-2">
        {waiting && <Spinner size={14} />}
        {children}
      </div>
    </Card>
  )
}

/** A card whose contents are on their way, or why they didn't come with a button to try again. */
export function RetryCard({ title, icon, error, onRetry }: { title: string; icon: ReactNode; error: string; onRetry: () => void }) {
  return (
    <WaitingCard title={title} icon={icon} waiting={!error}>
      {error || t('common.loading')}
      {error && (
        <button className="btn btn-sm" onClick={onRetry}>
          {t('common.try_again')}
        </button>
      )}
    </WaitingCard>
  )
}

/** Which program runs, such as Klipper or the touchscreen's app, with a spinner while it changes. */
export function ProgramState({ busy, children }: { busy: boolean; children: ReactNode }) {
  return (
    <div className="flex items-center gap-2 font-semibold">
      {busy && <Spinner size={14} />}
      {children}
    </div>
  )
}

/** A text field that saves when it loses focus or Enter is pressed. Escape puts it back. */
export function TextField({ value, onSave, placeholder, label }: { value: string; onSave: (v: string) => void; placeholder?: string; label?: string }) {
  const [draft, setDraft] = useState(value)
  // A new saved value replaces what's typed.
  const [saved, setSaved] = useState(value)
  if (value !== saved) {
    setSaved(value)
    setDraft(value)
  }
  const commit = () => {
    const v = draft.trim()
    if (v === value) return setDraft(value)
    onSave(v)
  }
  return (
    <input
      className="field"
      aria-label={label}
      value={draft}
      placeholder={placeholder}
      spellCheck={false}
      onChange={(e) => setDraft(e.target.value)}
      onBlur={commit}
      onKeyDown={(e) => {
        if (e.key === 'Enter') (e.target as HTMLInputElement).blur()
        if (e.key === 'Escape') (setDraft(value), (e.target as HTMLInputElement).blur())
      }}
    />
  )
}

/**
 * A short list of numbers, such as jog distances: each a chip that can be removed, and a field to add one. Kept sorted
 * and without repeats, between `min` and `max` entries long.
 */
export function NumberList({ value, onChange, min = 1, max = 6, label }: { value: number[]; onChange: (v: number[]) => void; min?: number; max?: number; label: string }) {
  const parse = (draft: string) => (draft.trim() !== '' && Number.isFinite(Number(draft)) && Number(draft) > 0 ? Number(draft) : null)
  return <ChipList kind="num" value={value} onChange={onChange} parse={parse} min={min} max={max} placeholder={t('settings.common.add_value')} label={t('settings.common.add_to', { label })} />
}

/**
 * Chips that can each be removed, and a field to add one: numbers (kept sorted, `min` to `max` of them) or codes such as
 * file extensions. `parse` turns the field's text into the entry it adds, or null.
 */
export function ChipList<T extends string | number>({ kind, value, onChange, parse, min = 0, max = Infinity, placeholder, label }: { kind: 'num' | 'code'; value: T[]; onChange: (v: T[]) => void; parse: (draft: string) => T | null; min?: number; max?: number; placeholder: string; label: string }) {
  const [draft, setDraft] = useState('')
  const next = parse(draft)
  const valid = next != null && !value.includes(next)
  const add = () => {
    if (!valid || value.length >= max) return
    onChange(kind === 'num' ? [...value, next].sort((a, b) => Number(a) - Number(b)) : [...value, next])
    setDraft('')
  }
  return (
    <div className="grid gap-2">
      <div className="flex flex-wrap gap-1.5">
        {value.map((v) => (
          <span key={v} className={`chip ${kind} pr-1!`}>
            {v}
            <button type="button" className={`iconbtn ${kind === 'num' ? 'h-5! w-5!' : 'h-6! w-6!'}`} disabled={value.length <= min} onClick={() => onChange(value.filter((x) => x !== v))} aria-label={t('common.remove_named', { name: v })}>
              <X size={12} />
            </button>
          </span>
        ))}
      </div>
      {value.length < max && (
        <div className="flex gap-1.5">
          <input className={`field ${kind} h-[30px] py-1`} inputMode={kind === 'num' ? 'decimal' : undefined} placeholder={placeholder} aria-label={label} value={draft} onChange={(e) => setDraft(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && add()} />
          <button type="button" className="btn btn-sm" disabled={!valid} onClick={add}>
            <Plus size={13} /> {t('common.add')}
          </button>
        </div>
      )}
    </div>
  )
}

/** A swatch that opens the browser's color picker. */
export function ColorInput(props: Omit<ComponentProps<'input'>, 'type' | 'className'>) {
  return <input type="color" className="h-[34px] w-14 cursor-pointer rounded-lg border-0 bg-transparent p-0" {...props} />
}

/** A label and a value on one line, inside a panel. */
export function KV({ k, children }: { k: ReactNode; children: ReactNode }) {
  return (
    <div className="flex min-h-[28px] flex-wrap items-center justify-between gap-x-4 py-0.5">
      <span className="text-ink-2">{k}</span>
      <span className="ml-auto min-w-0 text-right [overflow-wrap:anywhere]">{children}</span>
    </div>
  )
}

