// Sets what a slot holds, as the fork's filament dialog does. Firmware 01.01.07.01 saves what the touchscreen saves: a
// QF filament ID from its filament database, which also carries the vendor, and any color as a one-element RGB list.
// Earlier firmware saves numeric filament, vendor, and color IDs from officiall_filas_list.cfg. Same as copies another
// slot's choice across the top, filament choices go on the left, and colors on the right.
import { useMemo, useState } from 'react'
import { Nfc } from 'lucide-react'
import { CancelButton, Dialog, SectionLabel } from '../ui'
import { Spool } from '../Spool'
import { attempt } from '../toast'
import { useStore } from '../../lib/store'
import { normalizeQidiColor } from '../../qidi/qidi-box'
import { boxCommands, filamentLists, slotActions, QIDI_BOX_EXTERNAL_SLOT, type BoxState, type QidiBoxSlot } from '../../state/box'
import { printer, runGcode, usePrinter } from '../../state/printer'
import { ColorSwatches, FilamentPicker, PillRow } from './FilamentPicker'
import { colorLabel, inUseColors, sameAsSlots, sameColor, slotSaveLines } from './filament-choices'
import { send } from '../control/common'
import { t } from '../../i18n'

const savedVendorOf = (index: number) => {
  const v = printer.get().status.save_variables?.variables?.[`vendor_slot${index}`]
  return v != null ? String(v) : null
}

export function FilamentDialog({ box, slot, onClose }: { box: BoxState; slot: QidiBoxSlot; onClose: () => void }) {
  const lists = useStore(filamentLists, (l) => l)
  const database = box.hasController ? lists.database : null
  const legacy = lists.legacy
  const savedVendor = usePrinter((s) => {
    const v = s.status.save_variables?.variables?.[`vendor_slot${slot.index}`]
    return v != null ? String(v) : null
  })
  const [filament, setFilament] = useState<string | null>(() => (database ? (database.find((f) => f.id === slot.filamentId)?.id ?? null) : slot.filamentId))
  const [vendor, setVendor] = useState<string | null>(savedVendor)
  const [color, setColor] = useState<string | null>(slot.color)

  // Legacy color IDs by color, for the palette and for saving.
  const colorIds = useMemo(() => {
    const out: Record<string, string> = {}
    for (const [id, c] of Object.entries(legacy?.colordict ?? {})) {
      const hex = normalizeQidiColor(c)
      if (hex) out[hex] = id
    }
    return out
  }, [legacy])

  const sources = sameAsSlots(box.slots, slot.index)
  const inUse = inUseColors(box.slots, slot.index, database ? undefined : Object.keys(colorIds))
  const nameOf = (id: string | null, fallback?: string | null) =>
    (database ? database.find((f) => f.id === id)?.name : legacyName(legacy, id)) ?? fallback ?? t('box.filament_dialog.choose')
  const copy = (source: QidiBoxSlot) => {
    setFilament(source.filamentId)
    setColor(source.color)
    if (!database) setVendor(savedVendorOf(source.index))
  }

  const busy = box.busy
  const a = slotActions(box, slot)
  const save = async () => {
    if (filament == null || busy) return
    const lines = slotSaveLines(slot.index, { filament, color, vendor }, { filament: slot.filamentId, color: slot.color, vendor: savedVendor }, database != null, colorIds)
    if (lines.length) await attempt(() => runGcode(lines.join('\n')))
    onClose()
  }

  const boxNumber = Math.floor(slot.index / 4) + 1
  const title = slot.index === QIDI_BOX_EXTERNAL_SLOT ? t('box.external_spool') : t('box.box_slot', { box: boxNumber, slot: slot.label })
  return (
    <Dialog
      open
      onClose={onClose}
      size="wide"
      title={title}
      footer={
        <>
          {slot.index !== QIDI_BOX_EXTERNAL_SLOT && (
            <button className="btn mr-auto" disabled={!a.rfid} title={t('box.filament_dialog.read_tag_title')} onClick={() => (send(boxCommands.rfid(box, slot.index)), onClose())}>
              <Nfc size={15} /> {t('box.filament_dialog.read_tag')}
            </button>
          )}
          <CancelButton onClick={onClose} />
          <button className="btn btn-primary" disabled={busy || filament == null} onClick={save}>
            {t('common.save')}
          </button>
        </>
      }
    >
      <div className="mb-4 flex items-center gap-3">
        <Spool slot={{ label: slot.label, present: true, color, reading: false }} size={44} label={false} />
        <div className="min-w-0">
          <div className="text-[15px] font-semibold">{nameOf(filament)}</div>
          <div className="text-ink-3">{colorLabel(color, database != null)}</div>
        </div>
      </div>
      <div className="grid gap-4">
        {sources.length > 0 && (
          <div className="grid gap-2">
            <SectionLabel>{t('box.picker.same_as')}</SectionLabel>
            <div className="-mx-5 flex gap-1.5 overflow-x-auto px-5 pb-1">
              {sources.map((s) => {
                const on = s.filamentId === filament && sameColor(s.color, color)
                return (
                  <button key={s.index} type="button" disabled={busy} aria-pressed={on} onClick={() => copy(s)} className={`btn h-auto! flex-none justify-start! gap-2.5! py-2! pr-4! pl-2! text-left ${on ? 'tool-on' : ''}`}>
                    <Spool slot={{ label: s.label, present: true, color: s.color, reading: false }} size={34} label />
                    <span className="grid leading-tight">
                      <span className="text-[13px] font-semibold whitespace-nowrap">{nameOf(s.filamentId, s.name ?? s.filamentId)}</span>
                      <span className="text-[12px] whitespace-nowrap text-ink-3">{colorLabel(s.color, database != null)}</span>
                    </span>
                  </button>
                )
              })}
            </div>
          </div>
        )}
        <div className="grid gap-6 border-t border-line pt-4 md:grid-cols-[minmax(0,1fr)_auto]">
          <div className="grid min-w-0 content-start gap-3.5">
            {database ? (
              <FilamentPicker database={database} value={filament} onChange={setFilament} disabled={busy} />
            ) : (
              <LegacyPicker list={legacy} filament={filament} vendor={vendor} onFilament={setFilament} onVendor={setVendor} disabled={busy} />
            )}
          </div>
          <div className="md:w-[358px] md:border-l md:border-line md:pl-6">
            <ColorSwatches value={color} onChange={setColor} palette={database ? undefined : Object.keys(colorIds)} custom={database != null} inUse={inUse} cols={9} disabled={busy} />
          </div>
        </div>
      </div>
    </Dialog>
  )
}

type LegacyList = Record<string, Record<string, string>> | null

const legacyName = (list: LegacyList, id: string | null) => (id != null ? (list?.[`fila${id}`]?.filament ?? null) : null)

/** Earlier firmware: QIDI's numbered filaments and vendors from officiall_filas_list.cfg. */
function LegacyPicker({ list, filament, vendor, onFilament, onVendor, disabled }: { list: LegacyList; filament: string | null; vendor: string | null; onFilament: (id: string) => void; onVendor: (id: string) => void; disabled?: boolean }) {
  const vendors = Object.entries(list?.vendor_list ?? {})
  const filaments = Object.entries(list ?? {})
    .filter(([key, entry]) => /^fila\d+$/.test(key) && entry.filament)
    .map(([key, entry]) => ({ id: key.slice(4), name: entry.filament }))
  const name = (id: string) => filaments.find((f) => f.id === id)?.name ?? id
  return (
    <>
      <PillRow label={t('box.picker.filament')} options={filaments.map((f) => f.id)} value={filament} onChange={onFilament} disabled={disabled} render={name} />
      <PillRow label={t('box.picker.brand')} options={vendors.map(([id]) => id)} value={vendor} onChange={onVendor} disabled={disabled} render={(id) => list?.vendor_list?.[id] ?? id} />
    </>
  )
}
