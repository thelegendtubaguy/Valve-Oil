// Sets what a slot holds, as the fork's filament dialog does. It saves what QIDI's touchscreen saves: a QF filament ID
// from Valve Oil's filament library, which also carries the vendor, and its colors as an RGB list. The picker
// leaves out filaments beyond this printer's nozzle. A slot set to an ID the library lacks, such as an earlier
// firmware's numeric one, starts with no filament chosen. Same as copies another slot's choice across the top,
// filament choices go on the left, and colors on the right.
import { useMemo, useState } from 'react'
import { Nfc } from 'lucide-react'
import { Dialog, DialogActions, SectionLabel } from '../ui'
import { Spool } from '../Spool'
import { DrawnSlotSpool } from '../spoolman/DrawnSlotSpool'
import { useStore } from '../../lib/store'
import { boxCommands, filamentLists, slotActions, QIDI_BOX_EXTERNAL_SLOT, type BoxState, type QidiBoxSlot } from '../../state/box'
import { useNozzleFilaments } from '../../state/filament-library'
import { FilamentColors } from './FilamentColors'
import { FilamentPicker } from './FilamentPicker'
import { inUseColors, libraryFilament, lookLabel, sameAsSlots, sameLook, slotSaveLines, slotTitle } from './filament-choices'
import { send } from '../control/common'
import type { FilamentLook } from '../../qidi/qidi-box'
import { t } from '../../i18n'

export function FilamentDialog({ box, slot, onClose }: { box: BoxState; slot: QidiBoxSlot; onClose: () => void }) {
  const lists = useStore(filamentLists, (l) => l)
  const database = useMemo(() => lists.database ?? [], [lists.database])
  const pickable = useNozzleFilaments()
  const [filament, setFilament] = useState<string | null>(() => libraryFilament(database, slot.filamentId)?.id ?? null)
  const [look, setLook] = useState<FilamentLook>({ colors: slot.colors, gradient: slot.gradient })

  const sources = sameAsSlots(box.slots, slot.index)
  const inUse = inUseColors(box.slots, slot.index)
  const nameOf = (id: string | null, fallback?: string | null) => libraryFilament(database, id)?.name ?? fallback ?? t('box.filament_dialog.choose')
  const copy = (source: QidiBoxSlot) => {
    setFilament(libraryFilament(database, source.filamentId)?.id ?? null)
    setLook({ colors: source.colors, gradient: source.gradient })
  }

  // A slot the printing print doesn't use can be edited while it prints.
  const busy = box.busy && !box.spareSlots.includes(slot.index)
  const a = slotActions(box, slot)
  const save = async () => {
    if (filament == null || busy) return
    const lines = slotSaveLines(slot.index, { filament, look }, { filament: slot.filamentId, look: slot })
    if (lines.length) await send(lines.join('\n'))
    onClose()
  }

  return (
    <Dialog
      open
      onClose={onClose}
      size="wide"
      title={slotTitle(slot)}
      footer={
        <>
          {a.rfidHint ? (
            <span role="status" className="basis-full text-[12.5px] text-ink-2">{a.rfidHint}</span>
          ) : slot.index !== QIDI_BOX_EXTERNAL_SLOT && slot.present && !a.leftOut && (
            <button className="btn mr-auto" disabled={!a.rfid} title={t('box.filament_dialog.read_tag_title')} onClick={() => (send(boxCommands.rfid(box, slot.index)), onClose())}>
              <Nfc size={15} /> {t('box.filament_dialog.read_tag')}
            </button>
          )}
          <DialogActions onCancel={onClose} onConfirm={save} disabled={busy || filament == null} label={t('common.save')} />
        </>
      }
    >
      <div className="mb-4 flex items-center gap-3">
        <Spool slot={{ label: slot.label, present: true, ...look, reading: false }} size={44} label={false} />
        <div className="min-w-0">
          <div className="text-[15px] font-semibold">{nameOf(filament)}</div>
          <div className="text-ink-3">{lookLabel(look)}</div>
        </div>
      </div>
      <div className="grid gap-4">
        {sources.length > 0 && (
          <div className="grid gap-2">
            <SectionLabel>{t('box.picker.same_as')}</SectionLabel>
            <div className="-mx-5 flex gap-1.5 overflow-x-auto px-5 pb-1">
              {sources.map((s) => {
                const on = s.filamentId === filament && sameLook(s, look)
                return (
                  <button key={s.index} type="button" disabled={busy} aria-pressed={on} onClick={() => copy(s)} className={`btn h-auto! flex-none justify-start! gap-2.5! py-2! pr-4! pl-2! text-left ${on ? 'tool-on' : ''}`}>
                    <DrawnSlotSpool index={s.index} slot={{ ...s, present: true, reading: false }} size={34} label />
                    <span className="grid leading-tight">
                      <span className="text-[13px] font-semibold whitespace-nowrap">{nameOf(s.filamentId, s.name ?? s.filamentId)}</span>
                      <span className="text-[12px] whitespace-nowrap text-ink-3">{lookLabel(s)}</span>
                    </span>
                  </button>
                )
              })}
            </div>
          </div>
        )}
        <div className="grid gap-6 border-t border-line pt-4 md:grid-cols-[minmax(0,1fr)_auto]">
          <div className="grid min-w-0 content-start gap-3.5">
            <FilamentPicker database={pickable} value={filament} onChange={setFilament} disabled={busy} />
          </div>
          <div className="md:w-[358px] md:border-l md:border-line md:pl-6">
            <FilamentColors look={look} onChange={setLook} inUse={inUse} cols={9} disabled={busy} />
          </div>
        </div>
      </div>
    </Dialog>
  )
}
