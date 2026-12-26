import { useEffect, useId, useLayoutEffect, useRef, useState, type CSSProperties, type InputHTMLAttributes, type KeyboardEvent as ReactKeyboardEvent, type ReactNode, type RefObject } from 'react'
import { flushSync } from 'react-dom'
import { ArrowDown, ArrowUp, CircleAlert, CircleCheck, Info, Search, TriangleAlert, X } from 'lucide-react'
import { t } from '../i18n'
import { PhoneFoldTitle, type PhoneFold } from './home-deck/fold'
import { useStepBurst } from './control/step-burst'

const dialogStack: HTMLElement[] = []
// Everything Tab can land on inside a dialog, for keeping Tab within it.
const FOCUSABLE = 'a[href], area[href], button, input, select, textarea, summary, iframe, audio[controls], video[controls], [contenteditable]:not([contenteditable="false"]), [tabindex]'

/**
 * A card with a title. With `fold` (a Home card's usePhoneFold), the title folds it on a phone. `grouped`, for a Home
 * card shown as a tab of a group, leaves out the title, which the tab shows, and keeps the card open.
 */
export function Card({ title, icon, aside, asideClassName = '', help, children, className = '', fold, grouped }: { title?: ReactNode; icon?: ReactNode; aside?: ReactNode; asideClassName?: string; help?: ReactNode; children: ReactNode; className?: string; fold?: PhoneFold; grouped?: boolean }) {
  const open = grouped || (fold?.open ?? true)
  const heading = (
    <>
      {icon}
      {title}
    </>
  )
  const Heading = grouped ? 'div' : 'h3'
  return (
    <section className={`card ${open ? '' : 'folded'} ${className}`}>
      {(title || grouped) && (
        <Heading className="card-title">
          {!grouped && (fold ? <PhoneFoldTitle fold={fold}>{heading}</PhoneFoldTitle> : heading)}
          {help}
          {aside && open && <span className={`aside ${asideClassName}`}>{aside}</span>}
        </Heading>
      )}
      {open && children}
    </section>
  )
}

/**
 * A finished hold often changes what's under the pointer, as Cancel turning into Print again, and letting go would
 * click that. Drops the click that comes with the pointer's release.
 */
function swallowReleaseClick() {
  const swallow = (e: Event) => (e.stopPropagation(), e.preventDefault())
  const done = () => {
    window.removeEventListener('pointerup', done, true)
    window.removeEventListener('pointercancel', done, true)
    // The click follows the pointerup in the same task.
    setTimeout(() => window.removeEventListener('click', swallow, true), 0)
  }
  window.addEventListener('click', swallow, true)
  window.addEventListener('pointerup', done, true)
  window.addEventListener('pointercancel', done, true)
}

const HOLD_MS = 1200
/**
 * A button that acts when held for HOLD_MS, for actions that are hard to undo, with mouse, touch, or Space or Enter.
 * With `onTap`, letting go before then (a tap or click, or Enter or Space) calls it instead, for a confirm dialog, so a
 * press that doesn't know about holding still does something.
 */
export function HoldButton({ onHold, onTap, children, className = '', disabled }: { onHold: () => void; onTap?: () => void; children: ReactNode; className?: string; disabled?: boolean }) {
  const [holding, setHolding] = useState(false)
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const start = (pointer: boolean) => {
    if (disabled || timer.current) return
    setHolding(true)
    timer.current = setTimeout(() => {
      timer.current = null
      setHolding(false)
      if (pointer) swallowReleaseClick()
      onHold()
    }, HOLD_MS)
  }
  const stop = () => {
    if (timer.current) clearTimeout(timer.current)
    timer.current = null
    setHolding(false)
  }
  // Let go on the button: a tap if the hold hadn't finished. Leaving the button or a cancelled pointer is neither.
  const release = () => {
    const early = timer.current != null
    stop()
    if (early) onTap?.()
  }
  useEffect(() => stop, [])
  return (
    <button
      type="button"
      disabled={disabled}
      className={`btn hold btn-danger ${holding ? 'holding' : ''} ${className}`}
      style={{ ['--hold-ms' as string]: `${HOLD_MS}ms` }}
      onPointerDown={() => start(true)}
      onPointerUp={release}
      onPointerLeave={stop}
      onPointerCancel={stop}
      onBlur={stop}
      onContextMenu={(e) => e.preventDefault()}
      onKeyDown={(e) => (e.key === ' ' || e.key === 'Enter') && !e.repeat && (e.preventDefault(), start(false))}
      onKeyUp={(e) => (e.key === ' ' || e.key === 'Enter') && release()}
    >
      <span className="hold-fill" />
      <span>{children}</span>
    </button>
  )
}

/**
 * Makes an open surface modal for the keyboard: focus moves into it, Tab stays inside, Escape closes it, and focus
 * goes back to what opened it. Only the topmost of stacked surfaces takes keys. `opener` names what opened it when
 * that isn't the focused element, as after a mouse press in Safari, which doesn't focus buttons.
 */
export function useModalFocus(open: boolean, surfaceRef: RefObject<HTMLElement | null>, onClose: () => void, opener?: RefObject<HTMLElement | null>) {
  const triggerRef = useRef<HTMLElement | null>(null)
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose
  // Capture the opener before React commits an autoFocus field inside the surface.
  if (open && !triggerRef.current) triggerRef.current = opener?.current ?? (document.activeElement instanceof HTMLElement ? document.activeElement : null)

  useEffect(() => {
    if (!open) return
    const surface = surfaceRef.current
    if (!surface) return
    dialogStack.push(surface)
    const focusable = () => Array.from(surface.querySelectorAll<HTMLElement>(FOCUSABLE)).filter((el) => !el.matches(':disabled') && el.getAttribute('tabindex') !== '-1' && !el.hasAttribute('hidden') && el.getClientRects().length > 0)
    if (!surface.contains(document.activeElement)) (focusable()[0] ?? surface).focus()
    const onKey = (e: KeyboardEvent) => {
      if (dialogStack[dialogStack.length - 1] !== surface) return
      if (e.key === 'Escape') {
        e.preventDefault()
        onCloseRef.current()
        return
      }
      // A control that uses Tab itself (the code editor's indent) has already handled it.
      if (e.key !== 'Tab' || e.defaultPrevented) return
      const controls = focusable()
      if (!controls.length) {
        e.preventDefault()
        surface.focus()
        return
      }
      const first = controls[0]
      const last = controls[controls.length - 1]
      if (!surface.contains(document.activeElement) || (e.shiftKey ? document.activeElement === first : document.activeElement === last)) {
        e.preventDefault()
        const target = e.shiftKey ? last : first
        target.focus()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => {
      window.removeEventListener('keydown', onKey)
      dialogStack.splice(dialogStack.lastIndexOf(surface), 1)
      // StrictMode re-runs this effect with the surface still on the page; only a real close returns focus to the opener.
      queueMicrotask(() => {
        if (surface.isConnected) return
        const trigger = triggerRef.current
        triggerRef.current = null
        if (trigger?.isConnected) trigger.focus()
      })
    }
  }, [open, surfaceRef])
}

/**
 * A modal surface over a dimmed page, kept modal for the keyboard by useModalFocus. Mount it only while it's open.
 * `onClose` runs on Escape, and with `backdropClose` on a press outside it. Dialog is one.
 */
export function Modal({ onClose, backdropClose, className, backdropClassName = '', role = 'dialog', labelledBy, children }: { onClose: () => void; backdropClose?: boolean; className: string; backdropClassName?: string; role?: 'dialog' | 'alertdialog'; labelledBy?: string; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null)
  useModalFocus(true, ref, onClose)
  return (
    <div className={`dialog-backdrop ${backdropClassName}`} onMouseDown={backdropClose ? (e) => { if (e.target === e.currentTarget) { e.preventDefault(); onClose() } } : undefined}>
      <div
        ref={ref}
        className={className}
        role={role}
        aria-modal="true"
        aria-labelledby={labelledBy}
        tabIndex={-1}
        // A field that acts on Enter can close the dialog, and focus goes back to its opener before the browser
        // delivers the same Enter to it as a click, so a still-open menu's "Add directory" opened a fresh prompt.
        // Fields in a form keep Enter, which submits the form.
        onKeyDown={(e) => {
          if (e.key === 'Enter' && e.target instanceof HTMLInputElement && !e.target.form) e.preventDefault()
        }}
      >
        {children}
      </div>
    </div>
  )
}

export function Dialog({ open, onClose, title, children, footer, size }: { open: boolean; onClose: () => void; title: ReactNode; children: ReactNode; footer?: ReactNode; size?: 'wide' | 'full' }) {
  const titleId = useId()
  if (!open) return null
  return (
    <Modal onClose={onClose} backdropClose className={`dialog ${size ?? ''}`} labelledBy={titleId}>
      <div className="flex items-center gap-3 border-b border-line px-5 py-4">
        <div id={titleId} className="min-w-0 flex-1 text-[15px] font-semibold">{title}</div>
        <button className="iconbtn" onClick={onClose} aria-label={t('common.close')}>
          <X size={17} />
        </button>
      </div>
      <div className={size === 'full' ? 'min-h-0 flex-1 overflow-auto px-5 py-4' : 'px-5 py-4'}>{children}</div>
      {footer && <div className="flex flex-wrap items-center justify-end gap-2 border-t border-line px-5 py-3">{footer}</div>}
    </Modal>
  )
}

export function Toggle({ checked, onChange, disabled, label }: { checked: boolean; onChange: (v: boolean) => void; disabled?: boolean; label?: string }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className="relative inline-block h-6 w-[34px] flex-none rounded-full border-0 transition-colors disabled:opacity-45"
      style={{ background: checked ? 'var(--accent)' : 'var(--line-strong)' }}
    >
      <i className="absolute top-1 h-4 w-4 rounded-full bg-white transition-all" style={{ left: checked ? 16 : 2 }} />
    </button>
  )
}

/**
 * A tinted message with its tone's icon (none with `icon={false}`), an `action` such as a link after the text, and a
 * dismiss button when it can be closed. `tip` is the blue of a side note, `info` the accent.
 */
export function Notice({ tone, icon, action, onClose, role, children, className = '' }: { tone: 'info' | 'tip' | 'warn' | 'bad' | 'good'; icon?: ReactNode; action?: ReactNode; onClose?: () => void; role?: 'alert'; children: ReactNode; className?: string }) {
  const cls = { info: 'tone-accent', tip: 'tone-info', warn: 'tone-warn', bad: 'tone-bad', good: 'tone-good' }[tone]
  const Icon = { info: Info, tip: Info, warn: TriangleAlert, bad: CircleAlert, good: CircleCheck }[tone]
  return (
    <div className={`${cls} flex items-start gap-2.5 rounded-lg px-3 py-2 ${className}`} role={role}>
      {icon !== false && <span className="mt-0.5 flex-none">{icon ?? <Icon size={15} />}</span>}
      <div className="min-w-0 flex-1 text-ink [overflow-wrap:anywhere]">{children}</div>
      {action}
      {onClose && (
        <button className="iconbtn -my-1.5 -mr-2 h-7 w-7 flex-none" onClick={onClose} aria-label={t('common.dismiss')}>
          <X size={15} />
        </button>
      )}
    </div>
  )
}

/** A key and its value on one line, as Fluidd's status labels, with any notes under them in `after`. */
export function KV({ k, children, kClassName = '', vClassName = '', title, after }: { k: ReactNode; children: ReactNode; kClassName?: string; vClassName?: string; title?: string; after?: ReactNode }) {
  return (
    <div className="row-k" title={title}>
      <span className={`k ${kClassName}`}>{k}</span>
      <span className={`v ${vClassName}`}>{children}</span>
      {after}
    </div>
  )
}

/** A table column's heading that sorts the table by it, with an arrow on the column it's sorted by. */
export function SortHeader({ label, on, desc, onSort }: { label: ReactNode; on: boolean; desc: boolean; onSort: () => void }) {
  return (
    <th aria-sort={on ? (desc ? 'descending' : 'ascending') : undefined}>
      <button className={`inline-flex items-center gap-1 border-0 bg-transparent p-0 text-[11px] font-bold tracking-[0.06em] uppercase ${on ? 'text-accent-ink' : 'text-ink-3 hover:text-ink'}`} onClick={onSort}>
        {label}
        {on && (desc ? <ArrowDown size={12} /> : <ArrowUp size={12} />)}
      </button>
    </th>
  )
}

/** A label over its field. */
export function Field({ label, children, className = 'gap-1.5' }: { label: ReactNode; children: ReactNode; className?: string }) {
  return (
    <label className={`grid ${className}`}>
      <span className="lbl">{label}</span>
      {children}
    </label>
  )
}

/** A dialog's Cancel button. */
export function CancelButton({ onClick }: { onClick: () => void }) {
  return (
    <button className="btn btn-ghost" onClick={onClick}>
      {t('common.cancel')}
    </button>
  )
}

/** A spinner in the middle of the space a list or panel will fill. */
export function Loading({ className = 'py-10', size = 20 }: { className?: string; size?: number }) {
  return (
    <div className={`grid place-items-center ${className}`}>
      <Spinner size={size} />
    </div>
  )
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="rounded-lg border border-dashed border-line-strong p-5 text-center text-ink-3">{children}</div>
}

/** A row of color swatches. */
export function Swatches({ colors }: { colors: string[] }) {
  return (
    <span className="inline-flex flex-wrap items-center gap-1">
      {colors.map((c, i) => (
        <i key={i} className="swatch" style={{ background: c }} title={c} />
      ))}
    </span>
  )
}

// ---------------------------------------------------------------------------------------------------------------
// Shared controls in the touchscreen's language. Screens build on these so the whole app looks and behaves alike.

/** The title at the top of a screen, with tabs or actions after it. */
export function PageHeader({ title, children }: { title: ReactNode; children?: ReactNode }) {
  return (
    <div className="page-head">
      <h1>{title}</h1>
      {children && <div className="flex min-w-0 flex-1 flex-wrap items-center justify-end gap-2">{children}</div>}
    </div>
  )
}

/** Small uppercase heading over a group of controls. */
export function SectionLabel({ children, className = '' }: { children: ReactNode; className?: string }) {
  return <div className={`section-label ${className}`}>{children}</div>
}

/** Segmented control. Options with an href render as links (screen navigation); the rest as buttons. */
export function Segmented<T extends string>({ value, options, onChange, label }: { value: T; options: { value: T; label: ReactNode; href?: string; disabled?: boolean }[]; onChange?: (v: T) => void; label?: string }) {
  const isNavigation = options.length > 0 && options.every((o) => o.href)
  const nav = useRef<HTMLElement>(null)
  // Tabs that don't fit a phone scroll sideways, so the open one is brought into view.
  useEffect(() => {
    const open = nav.current?.querySelector<HTMLElement>('.on')
    if (nav.current && open) nav.current.scrollLeft += open.getBoundingClientRect().left - nav.current.getBoundingClientRect().left - (nav.current.clientWidth - open.offsetWidth) / 2
  }, [value])
  const controls = options.map((o) =>
    o.href ? (
      <a key={o.value} href={o.href} aria-current={o.value === value ? 'page' : undefined} className={o.value === value ? 'on' : ''}>
        {o.label}
      </a>
    ) : (
      <button key={o.value} type="button" aria-pressed={o.value === value} disabled={o.disabled} className={o.value === value ? 'on' : ''} onClick={() => onChange?.(o.value)}>
        {o.label}
      </button>
    ),
  )
  return isNavigation ? <nav ref={nav} className="seg" aria-label={label}>{controls}</nav> : <div className="seg" role="group" aria-label={label}>{controls}</div>
}

/** A row of pills where one (or, with multi, several) is picked. */
export function Choices<T extends string | number>({ value, options, onChange, disabled }: { value: T | null; options: { value: T; label: ReactNode }[]; onChange: (v: T) => void; disabled?: boolean }) {
  return (
    <div className="flex flex-wrap gap-1.5">
      {options.map((o) => (
        <button key={String(o.value)} type="button" disabled={disabled} className={`choice ${o.value === value ? 'on' : ''}`} aria-pressed={o.value === value} onClick={() => onChange(o.value)}>
          {o.label}
        </button>
      ))}
    </div>
  )
}

export function draftField(target: string, setDraft: (draft: null) => void, commit: () => void) {
  return {
    'data-home-control-target': target,
    onBlur(event: React.FocusEvent<HTMLInputElement>) {
      if (!(event.relatedTarget instanceof Element && event.relatedTarget.closest('[data-home-edit-entry]'))) commit()
    },
    onKeyDown(event: ReactKeyboardEvent<HTMLInputElement>) {
      // Blur commits synchronously, so Escape must discard the draft first.
      if (event.key === 'Escape') flushSync(() => setDraft(null))
      if (event.key === 'Enter' || event.key === 'Escape') event.currentTarget.blur()
    },
  }
}

/**
 * − value + with the value editable in place. onChange gets the new value, clamped; the screen sends it to the
 * printer. Format and parse handle units and decimals.
 */
export function Stepper({
  value,
  onChange,
  step = 1,
  min = -Infinity,
  max = Infinity,
  digits = 0,
  unit,
  disabled,
  label,
  relative,
}: {
  value: number
  /** `from` is the value the clicks stepped from, given for clicks and not for a typed value. */
  onChange: (v: number, from?: number) => void
  step?: number
  min?: number
  max?: number
  digits?: number
  unit?: string
  disabled?: boolean
  label?: string
  /** For a value the printer changes by a difference, such as the Z offset (see stepBurst). */
  relative?: boolean
}) {
  const [draft, setDraft] = useState<string | null>(null)
  const clamp = (v: number) => Math.min(max, Math.max(min, Number(v.toFixed(Math.max(digits, 4)))))
  // Quick clicks each count, and go to the printer as one change once they stop.
  const { burst, shown, waiting } = useStepBurst(value, onChange, (a, b) => a.toFixed(digits) === b.toFixed(digits), relative)
  const commit = () => {
    if (draft == null) return
    const v = Number(draft)
    setDraft(null)
    if (draft.trim() !== '' && Number.isFinite(v)) {
      burst.cancel()
      onChange(clamp(v))
    }
  }
  const stepBy = (d: number) => burst.click(clamp(burst.base(value) + d))
  return (
    <div className="flex items-center gap-1.5" data-home-control-pending={waiting || undefined}>
      <button type="button" className="pm" disabled={disabled || shown <= min} onClick={() => stepBy(-step)} aria-label={label ? t('common.lower_named', { name: label }) : t('common.lower')}>
        −
      </button>
      <div className="relative min-w-0 flex-1">
        <input
          className="field num h-[34px] text-center text-[16px] font-bold"
          inputMode="decimal"
          aria-label={label}
          disabled={disabled}
          value={draft ?? shown.toFixed(digits)}
          onFocus={(e) => (setDraft(shown.toFixed(digits)), e.target.select())}
          onChange={(e) => setDraft(e.target.value)}
          {...draftField(shown.toFixed(digits), setDraft, commit)}
        />
        {unit && <span className="pointer-events-none absolute top-1/2 right-2.5 -translate-y-1/2 text-[12px] font-semibold text-ink-3">{unit}</span>}
      </div>
      <button type="button" className="pm" disabled={disabled || shown >= max} onClick={() => stepBy(step)} aria-label={label ? t('common.raise_named', { name: label }) : t('common.raise')}>
        +
      </button>
    </div>
  )
}

/** A chart's reading under the pointer, over the chart, placed by `className` and `style`. */
export function ChartTip({ className = '', style, children }: { className?: string; style?: CSSProperties; children: ReactNode }) {
  return (
    <div className={`pointer-events-none absolute z-10 rounded-lg bg-surface px-2.5 py-1.5 text-[12px] leading-snug ${className}`} style={{ boxShadow: 'var(--shadow-overlay)', ...style }}>
      {children}
    </div>
  )
}

/** A field with a search icon. With `clearLabel`, a button empties it while it has text. */
export function SearchField({ value, onChange, clearLabel, className = '', inputClassName = '', ...input }: { value: string; onChange: (v: string) => void; clearLabel?: string; className?: string; inputClassName?: string } & Omit<InputHTMLAttributes<HTMLInputElement>, 'value' | 'onChange' | 'className'>) {
  return (
    <label className={`relative ${className}`}>
      <Search size={15} className="pointer-events-none absolute top-1/2 left-2.5 -translate-y-1/2 text-ink-3" />
      <input {...input} className={`field pl-8 ${clearLabel ? 'pr-8' : ''} ${inputClassName}`} value={value} onChange={(e) => onChange(e.target.value)} />
      {clearLabel && value && (
        <button className="iconbtn absolute top-1/2 right-1 h-6 w-6 -translate-y-1/2" onClick={() => onChange('')} aria-label={clearLabel}>
          <X size={14} />
        </button>
      )}
    </label>
  )
}

export function Spinner({ size = 16, className = '' }: { size?: number; className?: string }) {
  return (
    <span
      className={`spin inline-block flex-none rounded-full ${className}`}
      style={{ width: size, height: size, border: `${Math.max(2, size / 7)}px solid var(--line-strong)`, borderTopColor: 'var(--accent)' }}
      aria-hidden
    />
  )
}

/**
 * The part of the window the page scrolls in: the nearest scrolling ancestor that fills most of the window (the screen
 * under the top bar, or a dialog's body), not a short box that scrolls sideways. Else the window itself.
 */
function scrollBounds(el: HTMLElement): { top: number; bottom: number } {
  for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
    const overflow = getComputedStyle(p).overflowY
    if ((overflow === 'auto' || overflow === 'scroll') && p.clientHeight > innerHeight / 2) {
      const r = p.getBoundingClientRect()
      return { top: Math.max(0, r.top), bottom: Math.min(innerHeight, r.bottom) }
    }
  }
  return { top: 0, bottom: innerHeight }
}

/** The left and right edges an element can show between: the window's, narrowed by every ancestor that clips sideways. */
function clipBounds(el: HTMLElement): { left: number; right: number } {
  let left = 0
  let right = document.documentElement.clientWidth
  for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
    if (getComputedStyle(p).overflowX === 'visible') continue
    const start = p.getBoundingClientRect().left + p.clientLeft
    left = Math.max(left, start)
    right = Math.min(right, start + p.clientWidth)
  }
  return { left, right }
}

const MENU_MARGIN = 8
/**
 * How far to move a menu sideways so it doesn't run past `bounds`, ending a little inside them. One that fits stays put,
 * and one too wide to fit keeps its left edge, where its labels start.
 */
export function menuShift(menu: { left: number; right: number }, bounds: { left: number; right: number }): number {
  if (menu.left < bounds.left) return bounds.left + MENU_MARGIN - menu.left
  if (menu.right > bounds.right) return Math.min(0, Math.max(bounds.left + MENU_MARGIN - menu.left, bounds.right - MENU_MARGIN - menu.right))
  return 0
}

/** A button that opens a small menu below it. Items close the menu when picked. */
export function MenuButton({ button, items, align = 'right', className = 'iconbtn', menuClassName = '', label, title }: { button: ReactNode; items: ({ label: ReactNode; icon?: ReactNode; onSelect: () => void; danger?: boolean; disabled?: boolean } | null | false)[]; align?: 'left' | 'right'; className?: string; menuClassName?: string; label?: string; title?: string }) {
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  // An item's dialog takes its opener from the focused element, and the item itself goes when the menu closes.
  const buttonRef = useRef<HTMLButtonElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  const focusEdge = useRef<'first' | 'last'>('first')
  // Opens downward when it fits there, else upward when it fits there, else downward and scrolling. The room is the
  // part of the window the page scrolls in, so an upward menu can't slide under the top bar.
  const [up, setUp] = useState(false)
  const [maxHeight, setMaxHeight] = useState<number | undefined>()
  // Moved sideways when lining up with the button would run it past an edge, as in a narrow Home card.
  const [shift, setShift] = useState(0)
  useLayoutEffect(() => {
    if (!open || !menuRef.current || !buttonRef.current) return setUp(false), setMaxHeight(undefined), setShift(0)
    const anchor = buttonRef.current.getBoundingClientRect()
    const bounds = scrollBounds(buttonRef.current)
    const height = menuRef.current.scrollHeight
    const below = bounds.bottom - anchor.bottom - 12
    const above = anchor.top - bounds.top - 12
    const flip = height > below && (height <= above || below < 160 && above > below)
    setUp(flip)
    const room = flip ? above : below
    setMaxHeight(height > room ? Math.max(120, room) : undefined)
    setShift(menuShift(menuRef.current.getBoundingClientRect(), clipBounds(buttonRef.current)))
  }, [open])
  const buttons = () => Array.from(menuRef.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not(:disabled)') ?? [])
  const openMenu = (edge: 'first' | 'last' = 'first') => {
    focusEdge.current = edge
    setOpen(true)
  }
  const closeMenu = (restoreFocus = true) => {
    setOpen(false)
    if (restoreFocus) queueMicrotask(() => buttonRef.current?.focus())
  }
  useEffect(() => {
    if (!open) return
    const close = (e: Event) => ref.current && !ref.current.contains(e.target as Node) && setOpen(false)
    const esc = (e: globalThis.KeyboardEvent) => e.key === 'Escape' && closeMenu()
    window.addEventListener('pointerdown', close)
    window.addEventListener('keydown', esc)
    return () => (window.removeEventListener('pointerdown', close), window.removeEventListener('keydown', esc))
  }, [open])
  useEffect(() => {
    if (!open) return
    const items = buttons()
    items[focusEdge.current === 'last' ? items.length - 1 : 0]?.focus()
  }, [open])
  const onMenuKeyDown = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    const items = buttons()
    if (!items.length) return
    const current = items.indexOf(document.activeElement as HTMLButtonElement)
    let next: number | null = null
    if (e.key === 'ArrowDown') next = (current + 1) % items.length
    else if (e.key === 'ArrowUp') next = (current - 1 + items.length) % items.length
    else if (e.key === 'Home') next = 0
    else if (e.key === 'End') next = items.length - 1
    if (next !== null) {
      e.preventDefault()
      items[next]?.focus()
    }
  }
  return (
    <div
      className="relative inline-flex"
      ref={ref}
      // Close when focus moves on to something else (Tab). Safari and Firefox on macOS drop focus to the page when an
      // item is pressed, before its click lands, so a blur to nothing leaves closing to the outside pointerdown.
      onBlur={(e) => {
        const next = e.relatedTarget
        if (next instanceof Node && !ref.current?.contains(next)) setOpen(false)
      }}
    >
      <button
        ref={buttonRef}
        type="button"
        className={className}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={label}
        title={title}
        onClick={() => (open ? closeMenu(false) : openMenu())}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
            e.preventDefault()
            openMenu(e.key === 'ArrowUp' ? 'last' : 'first')
          }
        }}
      >
        {button}
      </button>
      {open && (
        <div
          ref={menuRef}
          className={`menu ${up ? 'bottom-[calc(100%+4px)]' : 'top-[calc(100%+4px)]'} ${menuClassName}`}
          style={{ ...(align === 'right' ? { right: -shift } : { left: shift }), ...(maxHeight ? { maxHeight, overflowY: 'auto' } : {}) }}
          role="menu"
          aria-label={label}
          onKeyDown={onMenuKeyDown}
        >
          {items.filter(Boolean).map((it, i) => {
            const item = it as Exclude<typeof it, null | false>
            return (
              <button
                key={i}
                type="button"
                role="menuitem"
                disabled={item.disabled}
                className={item.danger ? 'danger' : ''}
                onClick={() => {
                  buttonRef.current?.focus()
                  setOpen(false)
                  item.onSelect()
                }}
              >
                {item.icon}
                {item.label}
              </button>
            )
          })}
        </div>
      )}
    </div>
  )
}

// ---- confirm and prompt, as promises: `if (await confirm({...})) ...` ----
type Ask = {
  title: ReactNode
  body?: ReactNode
  confirm?: string
  /** The dismiss button's label, when "Cancel" would be unclear, as beside "Cancel print". */
  dismiss?: string
  danger?: boolean
  input?: { label: string; value: string; placeholder?: string }
  /** Recheck live state immediately before resolving a consequential action. */
  validate?: () => string | null
}
type Pending = Ask & { resolve: (v: string | boolean | null) => void }
let openAsk: ((p: Pending | null) => void) | null = null

function ask(a: Ask) {
  return new Promise<string | boolean | null>((resolve) => {
    if (!openAsk) return resolve(a.input ? null : false)
    openAsk({ ...a, resolve })
  })
}
/** Asks before doing something; resolves true when confirmed. */
export const confirm = (a: Omit<Ask, 'input'>) => ask(a) as Promise<boolean>
/** Asks before deleting something, with a red Delete. */
export const confirmDelete = (title: ReactNode, body: ReactNode) => confirm({ title, body, confirm: t('common.delete'), danger: true })
/** Asks for a line of text; resolves null when cancelled. */
export const prompt = (a: Omit<Ask, 'input'> & { input: Ask['input'] }) => ask(a) as Promise<string | null>

/** Mounted once by the app shell; renders confirm() and prompt() dialogs. */
export function AskHost() {
  const [p, setP] = useState<Pending | null>(null)
  const [text, setText] = useState('')
  const [validationError, setValidationError] = useState<string | null>(null)
  useEffect(() => {
    openAsk = (next) => (setP(next), setText(next?.input?.value ?? ''), setValidationError(null))
    return () => {
      openAsk = null
    }
  }, [])
  if (!p) return null
  const done = (v: string | boolean | null) => (p.resolve(v), setP(null))
  const cancel = () => done(p.input ? null : false)
  const submit = () => {
    const error = p.validate?.() ?? null
    if (error) return setValidationError(error)
    done(p.input ? text.trim() : true)
  }
  return (
    <Dialog
      open
      onClose={cancel}
      title={p.title}
      footer={
        <>
          <button className="btn btn-ghost" onClick={cancel}>
            {p.dismiss ?? t('common.cancel')}
          </button>
          <button className={`btn ${p.danger ? 'btn-danger' : 'btn-primary'}`} disabled={!!p.input && !text.trim()} onClick={submit}>
            {p.confirm ?? t('common.ok')}
          </button>
        </>
      }
    >
      {p.body && <div className="text-ink-2">{p.body}</div>}
      {p.input && (
        <label className={`grid gap-1.5 ${p.body ? 'mt-3' : ''}`}>
          <span className="lbl">{p.input.label}</span>
          <input
            className="field"
            autoFocus
            value={text}
            placeholder={p.input.placeholder}
            onChange={(e) => {
              setText(e.target.value)
              setValidationError(null)
            }}
            onKeyDown={(e) => e.key === 'Enter' && text.trim() && submit()}
          />
        </label>
      )}
      {validationError && (
        <div role="alert" className="mt-3 rounded-md border border-bad/30 bg-bad/10 px-3 py-2 text-sm text-bad">
          {validationError}
        </div>
      )}
    </Dialog>
  )
}
