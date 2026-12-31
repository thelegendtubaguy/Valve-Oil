// Active spool and, when vo_spool_library is available, the spools assigned to Box slots.
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { CircleAlert, Disc3, ExternalLink, Info } from 'lucide-react'
import { Card, SectionLabel, Notice } from '../ui'
import { fmtWeight } from '../../lib/format'
import { usePrinter, useKlippyReady } from '../../state/printer'
import { QIDI_BOX_EXTERNAL_SLOT, qidiBoxSlotLabel, useBox } from '../../state/box'
import { refreshAssignments, startSpoolman, useSpoolman } from './store'
import { Left } from './Left'
import { SpoolDetails } from './SpoolDetails'
import { SpoolIcon } from './SpoolIcon'
import { SpoolSelectionDialog, type SlotChoice } from './SpoolSelectionDialog'
import { assignmentKey, slotSpools, spoolPageUrl, toSpool, type Spool } from './spoolman'
import { t } from '../../i18n'
import { usePhoneFold } from '../home-deck/fold'

const sentence = (parts: (string | null)[]) => {
  const text = parts.filter(Boolean).join(' · ')
  return text.charAt(0).toUpperCase() + text.slice(1)
}
const slotTarget = (slot: number) => (slot === QIDI_BOX_EXTERNAL_SLOT ? t('spoolman.target_external') : t('spoolman.target_slot', { slot: qidiBoxSlotLabel(slot) }))

/**
 * Shown only while Moonraker has its Spoolman component loaded (LazySpoolmanCard), with each Box slot's spool when
 * Valve Oil's vo_spool_library module reports them.
 */
export function SpoolmanCard({ grouped = false }: { grouped?: boolean }) {
  const connected = useSpoolman((s) => s.connected)
  const error = useSpoolman((s) => s.error)
  const raw = useSpoolman((s) => s.spools)
  const activeId = useSpoolman((s) => s.activeSpool)
  const url = useSpoolman((s) => s.url)
  const spoolmanModule = usePrinter((s) => s.status.vo_spool_library)
  const klippyReady = useKlippyReady()
  const box = useBox()
  const perSlot = useMemo(() => slotSpools(spoolmanModule, 'spoolman'), [spoolmanModule])
  const spools = useMemo(() => new Map(raw.map((s) => [s.id, toSpool(s)])), [raw])
  const active = connected && activeId != null ? spools.get(activeId) : undefined
  // The selection opens while Spoolman can't be read, to say why and try again, as the VO screen's spool page does.
  const [open, setOpen] = useState(false)
  // Set when a slot's row opened the selection, for that slot's spool rather than the active one.
  const [choice, setChoice] = useState<SlotChoice | null>(null)
  const fold = usePhoneFold('spoolman')

  const assignments = assignmentKey(perSlot)
  useEffect(refreshAssignments, [assignments])
  useEffect(startSpoolman, [])

  // With vo_spool_library, Change spool sets the loaded slot's spool (Valve Oil's Moonraker patch passes it on).
  const target = klippyReady && perSlot?.loadedSlot != null ? slotTarget(perSlot.loadedSlot) : null
  // The module counts the external spool as loaded whenever no Box slot is, also with nothing at the toolhead. Change
  // spool would then take a Box slot's spool for it, so with a Box each slot's row chooses instead.
  const nothingLoaded = perSlot?.loadedSlot === QIDI_BOX_EXTERNAL_SLOT && box.toolheadFilament === false
  const boxOn = box.boxCount > 0 && box.enabled
  // Slots with filament and no spool are listed too, or nothing here could give them one until they load.
  const filled = perSlot && boxOn ? box.slots.filter((s) => s.present && s.index !== QIDI_BOX_EXTERNAL_SLOT).map((s) => s.index) : []
  // With no slot spools set the active spool doesn't follow the loaded slot, so there's nothing per slot to show unless
  // the rows are the only way to choose. A slot whose spool tag belongs to no spool yet is listed to be given one.
  const slotRows =
    perSlot && (perSlot.spools.size || perSlot.needsSpool.size || (nothingLoaded && filled.length))
      ? [...new Set([...perSlot.spools.keys(), ...perSlot.needsSpool, ...filled, ...(perSlot.loadedSlot != null ? [perSlot.loadedSlot] : [])])].sort((a, b) => a - b)
      : []
  const canChange = !(nothingLoaded && boxOn && slotRows.length > 0)
  const choose = (slot: SlotChoice | null) => (setChoice(slot), setOpen(true))

  return (
    <Card
      fold={grouped ? undefined : fold}
      title={grouped ? undefined : 'Spoolman'}
      icon={<Disc3 size={14} />}
      aside={
        canChange && (
          <button className="btn btn-sm" onClick={() => choose(null)}>
            {t('spoolman.change_spool')}
          </button>
        )
      }
    >
      {grouped && canChange && <button className="btn btn-sm mb-2" disabled={!connected} onClick={() => choose(null)}>{t('spoolman.change_spool')}</button>}
      {active ? (
        <ActiveSpool spool={active} url={url} />
      ) : connected ? (
        <Note tone="tip">{t('spoolman.inactive')}</Note>
      ) : (
        <Note tone="warn">
          {t('spoolman.unavailable')}
          {error && <span className="mt-0.5 block text-[12px] opacity-80">{error}</span>}
        </Note>
      )}
      {connected && slotRows.length > 0 && (
        <div className="mt-3.5">
          <SectionLabel className="mb-1.5">{t('spoolman.box_slots')}</SectionLabel>
          <div className="grid gap-0.5">
            {slotRows.map((slot) => (
              <SlotRow
                key={slot}
                slot={slot}
                spoolId={perSlot!.spools.get(slot) ?? null}
                spool={spools.get(perSlot!.spools.get(slot) ?? -1)}
                loaded={perSlot!.loadedSlot === slot && !nothingLoaded}
                newTag={perSlot!.needsSpool.has(slot)}
                onPick={klippyReady ? () => choose({ slot, spool: perSlot?.spools.get(slot) ?? null, loaded: perSlot?.loadedSlot === slot }) : undefined}
              />
            ))}
          </div>
        </div>
      )}
      {open && <SpoolSelectionDialog onClose={() => setOpen(false)} target={choice ? slotTarget(choice.slot) : target} slot={choice} />}
    </Card>
  )
}

function ActiveSpool({ spool, url }: { spool: Spool; url: string | null }) {
  const f = spool.filament
  return (
    <div>
      <div className="flex min-w-0 items-center gap-3">
        <SpoolIcon spool={spool} size={56} />
        <div className="min-w-0 flex-1">
          <div className="section-label flex items-center gap-1.5">
            {t('spoolman.active_spool')}
            {url ? (
              <a className="inline-flex items-center gap-1 text-accent-ink normal-case hover:underline" href={spoolPageUrl(url, spool.id)} target="_blank" rel="noopener noreferrer" title={t('spoolman.open_in_spoolman')}>
                #{spool.id} <ExternalLink size={11} />
              </a>
            ) : (
              <span className="normal-case">#{spool.id}</span>
            )}
          </div>
          <div className="text-[17px] font-bold [overflow-wrap:anywhere]">{f.name || spool.filament_name}</div>
          <div className="truncate text-ink-3">{[f.vendor?.name, f.material].filter(Boolean).join(' · ') || '—'}</div>
        </div>
      </div>
      <SpoolDetails spool={spool} />
    </div>
  )
}

/** A slot and its spool; tapping it chooses the slot's spool. */
function SlotRow({ slot, spoolId, spool, loaded, newTag, onPick }: { slot: number; spoolId: number | null; spool: Spool | undefined; loaded: boolean; newTag: boolean; onPick?: () => void }) {
  return (
    <button
      type="button"
      disabled={!onPick}
      onClick={onPick}
      title={t('spoolman.choose_for', { slot: qidiBoxSlotLabel(slot) })}
      className={`flex w-full min-w-0 items-center gap-2.5 rounded-lg border-0 px-2 py-1 text-left text-inherit disabled:cursor-default ${loaded ? 'bg-accent-tint' : 'bg-transparent enabled:hover:bg-hover'}`}
    >
      <span className={`w-7 flex-none text-[13px] font-bold ${loaded ? 'text-accent-ink' : 'text-ink-2'}`}>{qidiBoxSlotLabel(slot)}</span>
      <SpoolIcon spool={spool} size={32} />
      <span className="min-w-0 flex-1">
        <span className="block font-semibold [overflow-wrap:anywhere]">
          {newTag ? <span className="text-warn">{t('spoolman.new_spool')}</span> : spoolId == null ? <span className="text-ink-3">{t('spoolman.no_spool')}</span> : (spool?.filament.name || spool?.filament_name || t('spoolman.spool_n', { id: spoolId }))}
        </span>
        <span className="block text-[12px] text-ink-3 [overflow-wrap:anywhere]">
          {newTag ? t('spoolman.new_spool_hint') : sentence([slot === QIDI_BOX_EXTERNAL_SLOT ? t('box.external_spool') : null, loaded ? t('spoolman.loaded') : null, spool?.filament.name ? (spool.filament.vendor?.name ?? null) : null, spoolId != null ? `#${spoolId}` : null])}
        </span>
      </span>
      {spool && <span className="num flex-none text-[12.5px] font-semibold"><Left spool={spool}>{fmtWeight(Math.round(spool.remaining_weight ?? NaN))}</Left></span>}
    </button>
  )
}

function Note({ tone, children }: { tone: 'warn' | 'tip'; children: ReactNode }) {
  return (
    <Notice tone={tone} icon={tone === 'warn' ? <CircleAlert size={16} /> : <Info size={16} />} className="mb-2.5 text-[12.5px] leading-snug last:mb-0">
      {children}
    </Notice>
  )
}
