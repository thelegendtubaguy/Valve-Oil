// The selected slot: what it holds, and its actions on one row, enabled as the fork's QIDI Box card enables them. A
// slot a printing print doesn't use also ejects and edits while it prints (slotActions). A slot marked Tangled says so,
// with Clear Tangled, and doesn't load until it's cleared. A slot on a Box left out until it has the Valve Oil Box
// firmware shows no Load or tag buttons; the printer warning above every screen says why.
// The external spool shows what the USB spool tag reader last did while one is plugged in. While spools are kept on the
// printer, what's used from the slot's spool or left on it opens the spool's page. What this printer measured of the
// filament shows with Clear.
import { lazy, Suspense, useState } from 'react'
import { ArrowLeft, ArrowRight, Flame, Nfc, Pencil, RefreshCw, Tag } from 'lucide-react'
import { Spool } from '../Spool'
import { Notice } from '../ui'
import { SLOT_SPOOL } from './BoxUnits'
import { send } from '../control/common'
import { WriteTagIcon } from '../WriteTagIcon'
import { boxCommands, externalIdle, externalSpoolLoads, qidiBoxSlotLabel, runoutText, shownButtons, slotActions, slotOverline, slotTagLabel, QIDI_BOX_EXTERNAL_SLOT, type BoxState, type QidiBoxSlot } from '../../state/box'
import { usePrinter } from '../../state/printer'
import { backupSource } from '../../state/runout'
import { BackupButton } from './BackupDialog'
import { BoxButton } from './Operation'
import { FilamentDialog } from './FilamentDialog'
import { TagChip } from './TagChip'
import { brandedName } from './filament-choices'
import { SlotSpool } from '../spoolman/SlotSpool'
import { useSlotSpool } from '../spoolman/library-store'
import { useSlotLeft } from '../spoolman/slot-left'
import { ClearMeasured } from '../tune/ClearMeasured'
import { MeasuredChips } from '../tune/MeasuredChips'
import { useMeasuredHere } from '../tune/use-measured'
import { t } from '../../i18n'
import { record } from '../../lib/json'

// Loaded when first opened, as few people write tags.
const TagWriteDialog = lazy(() => import('../TagWriteDialog').then((m) => ({ default: m.TagWriteDialog })))
const SpoolPage = lazy(() => import('../spoolman/SpoolPage').then((m) => ({ default: m.SpoolPage })))

const JOG = 10

/** Read RFID and Write spool tag, as icon buttons. */
function TagButtons({ box, slot, onWrite }: { box: BoxState; slot: QidiBoxSlot; onWrite: () => void }) {
  const a = slotActions(box, slot)
  const isBox = slot.index !== QIDI_BOX_EXTERNAL_SLOT
  const reads = isBox && slot.present && !a.leftOut && !a.rfidHint
  const writes = box.canWriteTag && isBox && !a.leftOut
  if (!reads && !writes) return null
  return (
    <span className="-my-1 -mr-1.5 inline-flex gap-0.5 self-start @min-[24rem]:row-span-2">
      {reads && (
        <button className="iconbtn" disabled={!a.rfid} title={t('box.slot.read_rfid')} aria-label={t('box.slot.read_rfid')} onClick={() => send(boxCommands.rfid(box, slot.index))}>
          <Nfc size={16} />
        </button>
      )}
      {writes && (
        <button className="iconbtn" disabled={!a.writeTag} title={t('box.slot.write_tag')} aria-label={t('box.slot.write_tag')} onClick={onWrite}>
          <WriteTagIcon size={16} />
        </button>
      )}
    </span>
  )
}

/** A slot marked Tangled, which doesn't load until it's cleared: what to do, and Clear Tangled. */
export function TangledNotice({ slot, ready }: { slot: number; ready: boolean }) {
  return (
    <div className="tone-warn mt-2.5 flex flex-wrap items-center gap-x-3 gap-y-2 rounded-lg px-3 py-2 text-ink">
      <div className="min-w-0 flex-[1_1_160px]">
        <div className="font-semibold">{t('box.units.status.tangled')}</div>
        <div className="text-[12.5px] text-ink-2">{t('box.slot.tangled_hint')}</div>
      </div>
      <button className="btn btn-sm" disabled={!ready} onClick={() => send(boxCommands.clearTangled(slot))}>
        {t('box.slot.clear_tangled')}
      </button>
    </div>
  )
}

/** What the USB spool tag reader (vo_usb_tag_reader) last did, for the external spool. */
function tagReaderText(last: unknown) {
  const read = record(last)
  switch (read.result) {
    case 'applied':
      return t('box.slot.tag_reader.applied', { filament: String(read.filament ?? '') })
    case 'unrecognized':
      return t('box.slot.tag_reader.unrecognized')
    case 'printing':
      return t('box.slot.tag_reader.printing')
    case 'incomplete':
      return t('box.slot.tag_reader.incomplete')
    default:
      return t('box.slot.tag_reader.ready')
  }
}

/** The external spool's USB tag reader and its last read, only while a reader is plugged in and Klipper is ready. */
function TagReaderRow() {
  const status = usePrinter((s) => (s.conn === 'open' && s.klippy === 'ready' ? s.status.vo_usb_tag_reader : undefined))
  const reader = status?.reader
  if (typeof reader !== 'string' || !reader) return null
  return (
    <div role="status" title={reader} className="mt-2.5 flex items-center gap-1.5 text-[12.5px] text-ink-2">
      <img src={`${import.meta.env.BASE_URL}valve-tag-mark.svg`} alt="" aria-hidden="true" className="aspect-[470/520] h-[18px] shrink-0" />
      <span className="min-w-0 [overflow-wrap:anywhere]">{tagReaderText(status.last)}</span>
    </div>
  )
}

/** Load or Unload, Eject, and Cut, as fit where the slot's filament is, and Pull back and Feed, which point as the filament path above does. */
function SlotActions({ box, slot }: { box: BoxState; slot: QidiBoxSlot }) {
  const a = slotActions(box, slot)
  const ready = usePrinter((s) => s.conn === 'open' && s.klippy === 'ready')
  const isBox = slot.index !== QIDI_BOX_EXTERNAL_SLOT
  const shown = shownButtons(box, slot)
  const loads = shown.load || shown.unload
  const jogs = box.canJog && isBox && box.printState !== 'printing'
  const row = loads || shown.eject || shown.cut || shown.purge || jogs
  return (
    <div className={a.rfidHint ? 'mt-1' : row ? 'mt-3.5' : ''}>
      {a.rfidHint && <div role="status" className="mb-1.5 text-[12.5px] text-ink-2">{a.rfidHint}</div>}
      {row && (
        <div className="flex flex-wrap items-center gap-1.5">
          {([['load', t('box.slot.load')], ['unload', t('box.slot.unload')], ['eject', t('box.slot.eject')]] as const).map(
            ([action, label]) =>
              shown[action] && (
                <BoxButton key={action} box={box} sent={{ action, slot: slot.index }} gcode={boxCommands[action](box, slot.index)} on={a[action]} primary={action === 'load'}>
                  {label}
                </BoxButton>
              ),
          )}
          {shown.purge && (
            <BoxButton box={box} sent={{ action: 'purge', slot: slot.index }} gcode={boxCommands.purgeRest()} on={a.purge} primary={!shown.load}>
              {t('box.run_out.purge')}
            </BoxButton>
          )}
          {shown.cut && (
            <BoxButton box={box} sent={{ action: 'cut' }} gcode={boxCommands.cut()} on={a.cut} title={t('box.slot.cut_title')}>
              {t('box.slot.cut')}
            </BoxButton>
          )}
          {jogs && (
            <span className="inline-flex">
              <button className="btn btn-sm rounded-r-none! px-2!" disabled={!a.jog} onClick={() => send(boxCommands.jog(slot.index, -JOG))} title={t('box.slot.jog_out_title', { mm: JOG })} aria-label={t('box.slot.jog_out_title', { mm: JOG })}>
                <ArrowLeft size={14} /> {t('box.slot.jog_out')}
              </button>
              <button className="btn btn-sm ml-px rounded-l-none! px-2!" disabled={!a.jog} onClick={() => send(boxCommands.jog(slot.index, JOG))} title={t('box.slot.jog_in_title', { mm: JOG })} aria-label={t('box.slot.jog_in_title', { mm: JOG })}>
                {t('box.slot.jog_in')} <ArrowRight size={14} />
              </button>
            </span>
          )}
        </div>
      )}
      {a.tangled && <TangledNotice slot={slot.index} ready={ready} />}
      {a.hint && <Notice tone="warn" icon={false} className="mt-2.5 text-[12.5px]">{a.hint}</Notice>}
      {!isBox && externalSpoolLoads(box) && !box.busy && box.toolheadFilament == null && <div className="mt-2 text-[12.5px] text-ink-3">{t('box.slot.no_toolhead_sensor')}</div>}
      {!box.canEditFilament && box.filamentDatabaseInvalid && <div className="mt-2 text-[12.5px] text-bad">{t('box.slot.database_invalid')}</div>}
    </div>
  )
}

export function SlotPanel({ box, slot }: { box: BoxState; slot: QidiBoxSlot }) {
  const [editOpen, setEditOpen] = useState(false)
  const [tagOpen, setTagOpen] = useState(false)
  const [spoolOpen, setSpoolOpen] = useState(false)
  // An empty slot has a spool only when it was given one.
  const held = useSlotSpool(slot.index)
  const spool = held && (slot.present || held.id != null) ? held : null
  const left = useSlotLeft(slot.index)
  const status = usePrinter((s) => s.conn === 'open' && s.klippy === 'ready' ? s.status.vo_box_runout_continue : undefined)
  const { order, candidates, offered } = backupSource(status, slot.index)
  const backups = order.length ? `${t('box.backups.title')} · ${order.map(qidiBoxSlotLabel).join(' → ')}` : null
  const isBox = slot.index !== QIDI_BOX_EXTERNAL_SLOT
  const here = useMeasuredHere()
  // The external spool while its filament isn't at the toolhead: an empty spool and its saved filament dimmed.
  const idle = externalIdle(box, slot)
  const name = slot.name ?? slot.type
  const filament = !slot.present ? t('box.empty') : name ? brandedName(slot.vendor, name) : t('box.unknown_filament')
  // A saved backup order comes before the runout setting, Pause included. Without one, Pause shows no line.
  const runout = backups ?? runoutText(box, slot)
  // The format of the NFC tag the spool was read from, which a gold chip beside its name marks and its line names.
  const tag = box.slotTags[slot.index]
  const details: { key: string; icon?: React.ReactNode; text: string; cls?: string }[] = [
    ...(slot.present && slot.minTemp != null && slot.maxTemp != null ? [{ key: 'nozzle', text: t('box.slot.nozzle_temps', { min: slot.minTemp, max: slot.maxTemp }) }] : []),
    ...(slot.present && slot.boxMaxTemp != null && slot.boxMaxTemp > 0 ? [{ key: 'heat', icon: <Flame size={12} />, text: t('box.slot.heat_up_to', { temp: slot.boxMaxTemp }) }] : []),
    ...(slot.reading ? [{ key: 'rfid', icon: <Nfc size={12} />, text: t('box.slot.reading'), cls: 'text-accent-ink' }] : []),
    ...(slot.reading ? [] : tag ? [{ key: 'tag', text: slotTagLabel(tag), cls: 'text-accent-ink' }] : box.fromTag[slot.index] ? [{ key: 'tag', icon: <Tag size={12} />, text: t('box.slot.from_tag'), cls: 'text-accent-ink' }] : []),
    ...(slot.present && isBox && runout ? [{ key: 'runout', icon: <RefreshCw size={12} />, text: runout }] : []),
  ]
  return (
    <section>
      {/* The tag buttons stand beside both lines, or in a narrow card beside the first alone, so the filament's name has
          the rest of the card and wraps rather than being cut. */}
      <div className="@container">
        <div className="grid grid-cols-[auto_minmax(0,1fr)_auto] gap-x-3">
          {/* The same size as the slots' spools, and smaller in a narrow card, which leaves the name the room. */}
          <div className="row-span-2">
            <Spool slot={idle ? { ...slot, present: false } : slot} size={SLOT_SPOOL} label={false} loaded={box.loadedSlot === slot.index} left={left} className="h-auto w-13 @min-[20rem]:w-[70px]" />
          </div>
          <div className="section-label col-start-2 self-end">{slotOverline(box, slot)}</div>
          <TagButtons box={box} slot={slot} onWrite={() => setTagOpen(true)} />
          {/* The filament's name is its edit button: material, brand, and color. The tag chip follows it, outside the
              button, which hides its own icons while it's disabled. */}
          <div className="col-span-2 col-start-2 row-start-2 flex min-w-0 items-center self-start gap-2 @min-[24rem]:col-end-3">
            {box.canEditFilament && slot.present ? (
              <button type="button" className="sp-edit min-w-0" disabled={!slotActions(box, slot).edit} onClick={() => setEditOpen(true)} title={t('box.slot.change_filament')}>
                <span className={`min-w-0 [overflow-wrap:anywhere] ${idle ? 'text-ink-3' : ''}`}>{filament}</span>
                <Pencil size={15} />
              </button>
            ) : (
              <div className={`min-w-0 text-[18px] font-bold [overflow-wrap:anywhere] ${slot.present && name && !idle ? '' : 'text-ink-3'}`}>{filament}</div>
            )}
            {tag && <TagChip format={tag} size={16} />}
          </div>
        </div>
      </div>
      {(details.length > 0 || spool) && (
        <div className="mt-2.5 flex flex-wrap items-center gap-x-3.5 gap-y-1 text-[12.5px] text-ink-3">
          {spool && <SlotSpool spool={spool} onOpen={() => setSpoolOpen(true)} />}
          {details.map((d) => (
            <span key={d.key} className={`inline-flex items-center gap-1 ${d.cls ?? ''}`}>
              {d.icon}
              {d.text}
            </span>
          ))}
        </div>
      )}
      {slot.present && !idle && here.of(slot.filamentId) && (
        <div className="mt-2 flex flex-wrap items-center gap-1">
          <MeasuredChips here={here} filament={slot.filamentId} missing={false} edit />
          <ClearMeasured here={here} filament={slot.filamentId} />
        </div>
      )}
      {!isBox && <TagReaderRow />}
      <SlotActions box={box} slot={slot} />
      {isBox && <BackupButton key={slot.index} box={box} slot={slot} order={order} candidates={candidates} offered={offered} />}
      {editOpen && <FilamentDialog box={box} slot={slot} onClose={() => setEditOpen(false)} />}
      {tagOpen && (
        <Suspense fallback={null}>
          <TagWriteDialog box={box} slot={slot} onClose={() => setTagOpen(false)} />
        </Suspense>
      )}
      {spoolOpen && (
        <Suspense fallback={null}>
          <SpoolPage key={slot.index} slot={slot} onClose={() => setSpoolOpen(false)} />
        </Suspense>
      )}
    </section>
  )
}
