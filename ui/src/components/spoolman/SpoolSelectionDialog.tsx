// Fluidd's SpoolSelectionDialog: search, sort, and filter the unarchived spools, then make one the active spool. With
// Valve Oil's Moonraker patch the active spool also becomes the loaded Box slot's spool. Opened for a slot, it gives that
// slot its spool through vo_spool_library instead, loaded or not. Either way the slot also takes the spool's filament and
// color when it could be edited now.
import { useEffect, useMemo, useRef, useState } from 'react'
import { ExternalLink } from 'lucide-react'
import { Dialog, Toggle, confirm } from '../ui'
import { attempt } from '../toast'
import { useBusy } from '../../lib/browser'
import { printer, runGcode, usePrinter } from '../../state/printer'
import { fetchMeta } from '../../state/files'
import { metaOfPlate } from '../../state/plates'
import { ensureFilamentLists, filamentLists, sharedBox } from '../../state/box'
import { nozzleLimit } from '../../state/filament-library'
import { withinNozzle } from '../../state/filament-library-model'
import { spoolSlotLines } from '../box/filament-choices'
import { FLUIDD, useDbItem } from '../../state/database'
import { getSpoolman, setActiveSpool, setSlotSpool, useSpoolman, watchCatalog } from './store'
import { SpoolmanList } from './SpoolmanList'
import { CHECK_TEXT, fileFilamentTypes, registration, registrationCommand, slotSpools, spoolChecks, type Spool } from './spoolman'
import { t } from '../../i18n'
import { send } from '../control/common'

function Registration() {
  const status = usePrinter((s) => s.conn === 'open' && s.klippy === 'ready' && s.server?.components.includes('spoolman') ? s.status.vo_spool_library : undefined)
  const current = registration(status)
  if (!current) return null
  return (
    <div className="mb-3 grid gap-3 border-b border-line pb-3">
      <RegistrationRow key={`${current.on}-${current.grams}`} {...current} />
      {typeof status?.locations === 'boolean' && <LocationsRow on={status.locations} />}
    </div>
  )
}

/** Each slot's spool shows the slot as its location in Spoolman. */
function LocationsRow({ on }: { on: boolean }) {
  const [busy, whileBusy] = useBusy()
  const label = t('spoolman.select.locations')
  return (
    <label className="flex items-center gap-3 justify-self-start font-semibold">
      {label}
      <Toggle label={label} checked={on} disabled={busy} onChange={(v) => void whileBusy(() => send(`VO_SPOOL_LIBRARY LOCATIONS=${v ? 1 : 0}`))} />
    </label>
  )
}

function RegistrationRow({ on, grams }: { on: boolean; grams: number }) {
  const [entry, setEntry] = useState(grams ? String(grams) : '')
  const [busy, whileBusy] = useBusy()
  const command = registrationCommand(true, entry)
  const save = async (script: string | null) => {
    if (!script || busy) return
    await whileBusy(() => send(script))
  }
  const label = t('spoolman.select.auto_create')
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <label className="flex items-center gap-3 font-semibold">
        {label}
        <Toggle label={label} checked={on} disabled={busy} onChange={(v) => save(registrationCommand(v))} />
      </label>
      {on && (
        <form className="flex w-full flex-wrap items-center gap-2 sm:w-auto" onSubmit={(e) => { e.preventDefault(); void save(command) }}>
          {/* On a phone the label has its own line, and the field and Apply share the next. */}
          <label className="contents">
            <span className="basis-full sm:basis-auto">{t('spoolman.select.starting_weight')}</span>
            <input className="field w-32! max-sm:flex-1" inputMode="numeric" maxLength={6} placeholder={t('spoolman.select.catalog')} value={entry}
              aria-invalid={command == null} disabled={busy} onChange={(e) => setEntry(e.target.value)} onFocus={(e) => e.target.select()} />
          </label>
          <button className="btn btn-ghost" type="submit" disabled={busy || !command || command === registrationCommand(true, String(grams))}>{t('common.apply')}</button>
          {!command && <span role="alert" className="basis-full text-ink-2">{t('spoolman.select.grams_range')}</span>}
        </form>
      )}
    </div>
  )
}

export type SlotChoice = { slot: number; spool: number | null; loaded: boolean }

/**
 * The lines that give a slot the spool's filament and color, from the printer as it is when the choice is sent: for the
 * slot chosen, or for Change spool the loaded slot, which Valve Oil's Moonraker patch gives the spool.
 */
function filamentLines(slot: number | null, spool: Spool | null) {
  const state = printer.get()
  const lists = filamentLists.get()
  const target = slot ?? slotSpools(state.status.vo_spool_library, 'spoolman')?.loadedSlot ?? null
  return spoolSlotLines(sharedBox(state, lists), withinNozzle(lists.database ?? [], nozzleLimit(state)), target, spool)
}

/** Mount it only while it's open, so each opening starts afresh. */
export function SpoolSelectionDialog({ onClose, target, slot = null }: { onClose: () => void; target: string | null; slot?: SlotChoice | null }) {
  const { activeSpool: active, url, version, catalogReady: ready, failed } = useSpoolman((s) => s)
  const slotStatus = usePrinter((s) => s.status.vo_spool_library)
  const perSlot = useMemo(() => slotSpools(slotStatus, 'spoolman'), [slotStatus])
  const picker = useRef<(() => void) | null>(null)
  useEffect(() => {
    ensureFilamentLists()
    const stop = watchCatalog()
    picker.current = stop
    return () => {
      picker.current = null
      stop()
    }
  }, [])
  const [warnNotEnough] = useDbItem(FLUIDD, 'uiSettings.spoolman.warnOnNotEnoughFilament', true)
  const [warnMismatch] = useDbItem(FLUIDD, 'uiSettings.spoolman.warnOnFilamentTypeMismatch', true)
  const [busy, setBusy] = useState(false)

  // The slot's spool now, or the active spool. A slot chosen without vo_spool_library's status keeps what the card saw.
  const current = slot ? (perSlot ? (perSlot.spools.get(slot.slot) ?? null) : slot.spool) : active
  const loaded = slot ? (perSlot ? perSlot.loadedSlot === slot.slot : slot.loaded) : true
  // The VO screen's no_spool_action: a slot with neither a spool nor a new tag waiting for one has nothing to clear.
  const clearLabel = !ready || failed ? null : current != null ? t('spoolman.select.unassign') : slot && perSlot?.needsSpool.has(slot.slot) ? t('spoolman.select.without_tracking') : null

  // One click gives the slot that spool, or none, after Fluidd's questions, as one tap does on the VO screen.
  const choose = async (spool: Spool | null) => {
    const opened = picker.current
    if (busy || !ready || !opened) return
    if (!spool) {
      if (!(await confirm({ title: t('spoolman.select.confirm'), body: t(CHECK_TEXT.no_spool), confirm: t('spoolman.select.continue') }))) return
    } else if (loaded && !(await checksPass(spool, { mismatch: warnMismatch, notEnough: warnNotEnough }))) return
    // A confirmation can outlive the catalog or the chosen spool.
    const now = getSpoolman()
    if (opened !== picker.current || !now.catalogReady || (spool && !now.spools.some((s) => s.id === spool.id && !s.archived))) return
    setBusy(true)
    const filament = filamentLines(slot?.slot ?? null, spool)
    const give = async () => {
      if (slot) return setSlotSpool(slot.slot, spool?.id ?? null, filament)
      await setActiveSpool(spool?.id ?? null)
      if (filament.length) await runGcode(filament.join('\n'))
    }
    const ok = await attempt(() => give().then(() => true))
    if (opened !== picker.current) return
    setBusy(false)
    if (ok) onClose()
  }

  return (
    <Dialog
      open
      onClose={onClose}
      size="wide"
      title={t('spoolman.select.title')}
      footer={
        url || clearLabel ? (
          <>
            {url && (
              <a className="btn btn-ghost mr-auto" href={url} target="_blank" rel="noopener noreferrer" title={version ? `Spoolman ${version}` : undefined}>
                {t('spoolman.select.manage')} <ExternalLink size={14} />
              </a>
            )}
            {clearLabel && (
              <button className="btn" disabled={busy} onClick={() => void choose(null)}>
                {clearLabel}
              </button>
            )}
          </>
        ) : undefined
      }
    >
      <Registration />
      {target && <p className="mt-0 mb-3 text-ink-2">{target}</p>}
      <SpoolmanList current={current} disabled={busy} onPick={(spool) => void choose(spool)} toolsClassName="-mx-5 px-5 [@media(height>=36rem)]:-top-4" />
    </Dialog>
  )
}

/** Fluidd's checks while a print is under way, each confirmed before the spool changes. */
async function checksPass(spool: Spool, warn: { mismatch: boolean; notEnough: boolean }) {
  const ps = printer.get().status.print_stats ?? {}
  const filename = typeof ps.filename === 'string' ? ps.filename : ''
  if (!filename || (!warn.mismatch && !warn.notEnough)) return true
  const meta = metaOfPlate(await fetchMeta(filename), ps.plateindex)
  if (!meta) return true
  const checks = spoolChecks(
    spool,
    { state: String(ps.state ?? ''), filamentUsed: Number(ps.filament_used ?? 0), filamentTotal: meta.filament_total, filamentTypes: fileFilamentTypes(meta.filament_type) },
    warn,
  )
  for (const check of checks) {
    if (!(await confirm({ title: t('spoolman.select.confirm'), body: t(CHECK_TEXT[check]), confirm: t('spoolman.select.continue') }))) return false
  }
  return true
}
