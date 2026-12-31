// Each Box: its air and heater on the header line, then a tile per slot with the spool in its real color, the material
// and brand, and a tag mark when the Box read the spool's RFID tag, a gold chip when Valve Oil knows the tag's format.
// The spool says whether the slot holds filament (drawn or dashed) and whether it's loaded to the toolhead (a ring, and
// its tool badge filled); words appear only for the states it can't show: marked Tangled, at the hub, and reading a tag.
// While spools are kept on the printer, a line under the brand says what's used from the slot's spool or left on it.
import { Droplet, Flame, Tag, Thermometer } from 'lucide-react'
import { Spool } from '../Spool'
import { fmtDuration } from '../../lib/format'
import { externalIdle, QIDI_BOX_EXTERNAL_SLOT, slotStatus, slotTagLabel, useHeatLeft, type BoxState, type QidiBoxSlot } from '../../state/box'
import { TagChip } from './TagChip'
import { Left } from '../spoolman/Left'
import { spoolCount } from '../spoolman/library'
import { useSlotSpool } from '../spoolman/library-store'
import { useSlotLeft } from '../spoolman/slot-left'
import { t, type MessageKey } from '../../i18n'

type Handlers = { selected: number | null; onSelect: (slot: number) => void; onTool: (tool: number, slot: number) => void; onHeater: (box: number) => void }

const STATUS: Partial<Record<ReturnType<typeof slotStatus>, { textKey: MessageKey; cls: string }>> = {
  tangled: { textKey: 'box.units.status.tangled', cls: 'text-warn' },
  hub: { textKey: 'box.units.status.hub', cls: 'text-warn' },
  reading: { textKey: 'box.units.status.reading', cls: 'text-accent-ink' },
}

const SELECTED = { boxShadow: 'inset 0 0 0 1.5px var(--accent)' }

// QIDI's Box humidity guide: below 40 %RH is normal, below 60 %RH slightly high, and above that high.
export function humidityLevel(h: number) {
  if (h < 40) return { cls: 'text-info', label: t('box.units.humidity.normal') }
  if (h < 60) return { cls: 'text-warn', label: t('box.units.humidity.slightly_high') }
  return { cls: 'text-bad', label: t('box.units.humidity.high') }
}

export function BoxUnits({ box, ...h }: { box: BoxState } & Handlers) {
  const units = Array.from({ length: box.boxCount }, (_, i) => i + 1)
  const ext = box.slots.find((s) => s.index === QIDI_BOX_EXTERNAL_SLOT)
  return (
    <div className="grid grid-cols-1 gap-3.5 @container">
      <div className="grid grid-cols-1 gap-3.5">
        {units.map((u) => (
          <BoxUnit key={u} box={box} unit={u} {...h} />
        ))}
      </div>
      {ext && <ExternalRow box={box} slot={ext} {...h} />}
    </div>
  )
}

function BoxUnit({ box, unit, selected, onSelect, onTool, onHeater }: { box: BoxState; unit: number } & Handlers) {
  const slots = box.slots.filter((s) => s.index !== QIDI_BOX_EXTERNAL_SLOT && Math.floor(s.index / 4) === unit - 1)
  return (
    <div className="grid min-w-0 grid-cols-1 content-start gap-2">
      <ClimateRow box={box} unit={unit} onHeater={onHeater} />
      <div className="grid grid-cols-4 gap-1.5 sm:gap-2">
        {slots.map((s) => (
          <SlotTile key={s.index} box={box} slot={s} selected={selected === s.index} onSelect={onSelect} onTool={onTool} />
        ))}
      </div>
    </div>
  )
}

// The same size as the picked slot's spool above the slots (SlotPanel), so no slot's spool looks bigger than it. A narrow
// tile shrinks it to its own width.
export const SLOT_SPOOL = 64

function SlotTile({ box, slot, selected, onSelect, onTool }: { box: BoxState; slot: QidiBoxSlot; selected: boolean } & Omit<Handlers, 'selected' | 'onHeater'>) {
  const status = STATUS[slotStatus(box, slot)]
  const tools = box.toolsBySlot[slot.index] ?? []
  const group = box.runoutGroups[slot.index]?.letter
  const loaded = box.loadedSlot === slot.index
  const held = useSlotSpool(slot.index)
  const left = useSlotLeft(slot.index)
  // The Box turning this slot's spool while it heats shows on the spool itself, which turns, rather than on the Box's
  // line above, where it came and went every few seconds and pushed the heater button onto a line of its own.
  const turning = box.spoolRoll?.rolling === slot.label
  const title = slot.present ? [slot.label, slot.vendor, slot.name, loaded ? t('box.slot.loaded') : null].filter(Boolean).join(' · ') : t('box.units.empty_title', { slot: slot.label })
  // The slot's one control for keyboards and screen readers: supplement its visible text with the slot identity and tag state.
  const tag = box.slotTags[slot.index]
  const details = [title, tag ? slotTagLabel(tag) : box.fromTag[slot.index] ? t('box.slot.from_tag') : null, turning ? t('box.units.turning') : null].filter(Boolean).join(' · ')
  const toolButtons = (cls: string) => (
    <div className={cls}>
      {tools.map((tool) => (
        <button key={tool} type="button" className={`min-h-6 min-w-6 rounded-[5px] border-0 px-1 py-px text-[10.5px] font-semibold ${loaded ? 'bg-accent text-on-accent' : 'tone-muted'}`} title={`${tool} → ${slot.label}`} aria-label={`${tool} → ${slot.label}`} onClick={() => onTool(Number(tool.slice(1)), slot.index)}>
          {tool}
        </button>
      ))}
    </div>
  )
  return (
    <div className={`tile box-selectable flex! flex-col items-center gap-0.5! px-1! pt-1.5! pb-2! text-center @container ${selected ? 'bg-accent-tint!' : ''}`} style={selected ? SELECTED : undefined}>
      {/* The slot and its tag mark at the left of the top line, its runout group at the right, on one line so every
          tile's spool sits at the same height. Where the tile is wide enough, 100 px (92 inside its padding) for a
          two-digit tool beside the spool, they sit in the top corners with the tool above the group, the tag mark
          under the slot, and the spool comes up between, just low enough to clear them. In narrower tiles, and with
          more than one, the tools go in a row along the bottom. */}
      <div className="pointer-events-none flex w-full min-w-0 items-center gap-0.5 pl-1 *:pointer-events-auto @min-[92px]:absolute @min-[92px]:inset-x-0 @min-[92px]:top-1.5 @min-[92px]:z-1 @min-[92px]:items-start @min-[92px]:px-1.5">
        {/* A second tap target for the same slot; the button below is the one keyboards and screen readers use. */}
        <button type="button" tabIndex={-1} aria-hidden="true" title={title} onClick={() => onSelect(slot.index)} className="flex min-h-6 min-w-0 items-center gap-0.5 border-0 bg-transparent p-0 text-inherit @min-[92px]:flex-col @min-[92px]:items-start @min-[92px]:pt-1">
          <span className="text-[11px] font-bold text-ink-3">{slot.label}</span>
          {tag ? (
            <TagChip format={tag} size={13} className="ml-0.5 @min-[92px]:mt-0.5 @min-[92px]:ml-0" />
          ) : (
            box.fromTag[slot.index] && <Tag size={11} className="ml-0.5 shrink-0 text-ink-3 @min-[92px]:ml-0" aria-label={t('box.slot.from_tag')} />
          )}
        </button>
        <span className="flex-1" />
        <div className="flex shrink-0 flex-col items-end gap-0.5">
          {tools.length === 1 && toolButtons('hidden @min-[92px]:block')}
          {group && (
            <span className="tone-warn rounded-[5px] px-1.5 py-px text-[10.5px] font-semibold" title={t('box.units.runout_group', { group })}>
              {group}
            </span>
          )}
        </div>
      </div>
      <button type="button" aria-pressed={selected} title={title} onClick={() => onSelect(slot.index)} className="flex w-full min-w-0 flex-1 flex-col items-center gap-0.5 border-0 bg-transparent p-0 text-center text-inherit">
        <span className={`flex w-full justify-center @min-[92px]:mt-5.5 ${turning ? 'spin-slow' : ''}`} title={turning ? t('box.units.turning') : undefined}>
          <Spool slot={slot} size={SLOT_SPOOL} label={false} loaded={loaded} left={left} className="h-auto max-w-full" />
        </span>
        {slot.present && (
          <>
            <span className="w-full truncate px-0.5 text-[14px] leading-tight font-bold">{slot.type ?? t('common.unknown')}</span>
            {/* Left out where most brands would be cut. The slot's title and the picked slot's panel name it. */}
            <span className="hidden w-full truncate px-0.5 text-[11.5px] leading-tight text-ink-2 @min-[66px]:block">{slot.vendor ?? '—'}</span>
          </>
        )}
        {/* Its line is there while the spool is read, so the tile doesn't grow when it comes. */}
        {held && (slot.present || held.spool !== null) && <span className="num min-h-[1.25em] w-full text-[11.5px] leading-tight text-ink-2">{held.spool !== undefined && <Left spool={held.spool}>{spoolCount(held.spool)}</Left>}</span>}
        {status && <span className={`mt-0.5 max-w-full text-[10px] font-bold [overflow-wrap:anywhere] uppercase @min-[66px]:tracking-[0.07em] ${status.cls}`}>{t(status.textKey)}</span>}
        <span className="sr-only">{details}</span>
      </button>
      {tools.length > 0 && toolButtons(`mt-1 flex flex-wrap justify-center gap-0.5 ${tools.length === 1 ? '@min-[92px]:hidden' : ''}`)}
    </div>
  )
}

/** A Box's header line: its name, temperature, and humidity, and its heater as a button that shows what it's doing. */
function ClimateRow({ box, unit, onHeater }: { box: BoxState; unit: number; onHeater: (box: number) => void }) {
  const c = box.climates.find((x) => x.box === unit)
  const left = useHeatLeft(c)
  const heating = c?.target ? (left ? t('box.units.heating_temp_left', { temp: c.target, time: fmtDuration(left) }) : t('box.units.heating_temp', { temp: c.target })) : null
  // A narrow card shows the target, then the time left where there's room, and the heater's dialog has both.
  const heaterText = heating ? (
    <>
      <span className="@max-[26rem]:hidden">{heating}</span>
      <span className="num @min-[26rem]:hidden">
        {c?.target} °C{left ? <span className="@max-[20rem]:hidden"> · {fmtDuration(left)}</span> : null}
      </span>
    </>
  ) : (
    t('box.heater.heat')
  )
  return (
    <div className="flex min-h-[30px] flex-wrap items-center gap-x-2 gap-y-1 @min-[20rem]:gap-x-3">
      <span className="section-label">{t('box.box_n', { n: unit })}</span>
      {c?.temperature != null && (
        <span className="num inline-flex items-center gap-1 text-[12.5px] font-semibold">
          <Thermometer size={13} className="text-ink-3" /> {Math.round(c.temperature)} °C
        </span>
      )}
      {c?.humidity != null && (
        <span className="num inline-flex items-center gap-1 text-[12.5px] font-semibold" title={humidityLevel(c.humidity).label}>
          <Droplet size={13} className={humidityLevel(c.humidity).cls} /> {c.humidity}%
        </span>
      )}
      {c && (c.heater ? (
        <button className={`btn btn-sm ml-auto shrink-0 ${c.target ? 'tool-on' : ''}`} onClick={() => onHeater(unit)} aria-label={heating ?? undefined} title={c.target ? t('box.units.heater_heating_title') : t('box.units.heater_off_title')}>
          <Flame size={14} /> {heaterText}
        </button>
      ) : c.target ? (
        <span className="ml-auto inline-flex items-center gap-1.5 text-[12.5px] font-semibold text-accent-ink">
          <Flame size={13} /> {heaterText}
        </span>
      ) : null)}
    </div>
  )
}

function ExternalRow({ box, slot, selected, onSelect, onTool }: { box: BoxState; slot: QidiBoxSlot } & Handlers) {
  const tools = box.toolsBySlot[slot.index] ?? []
  const loaded = box.loadedSlot === slot.index
  // Not at the toolhead: an empty spool, with the saved filament dimmed, so it doesn't read as a spool on the holder.
  const idle = externalIdle(box, slot)
  const on = selected === slot.index
  const held = useSlotSpool(slot.index)
  const left = useSlotLeft(slot.index)
  const count = held && held.spool !== undefined && (slot.present || held.spool) ? <Left spool={held.spool}>{spoolCount(held.spool)}</Left> : null
  const state = loaded || idle ? <span className={`text-[10px] font-bold tracking-[0.07em] uppercase ${loaded ? 'text-accent-ink' : 'text-ink-3'}`}>{loaded ? t('box.units.status.loaded') : t('box.slot.not_at_toolhead')}</span> : null
  return (
    <div className={`tile box-selectable grid-cols-[minmax(0,1fr)_auto] items-center gap-3! px-2.5! py-2! @min-[26rem]:px-3! ${on ? 'bg-accent-tint!' : ''}`} style={on ? SELECTED : undefined}>
      <button type="button" aria-pressed={on} onClick={() => onSelect(slot.index)} className="flex min-w-0 items-center gap-2 border-0 bg-transparent p-0 text-left text-inherit @min-[26rem]:gap-3">
        {/* In a narrow card a little smaller, with less room around it, so the text beside it keeps its width. */}
        <Spool slot={idle ? { ...slot, present: false } : slot} size={44} label={false} loaded={loaded && !on} left={left} className="h-auto w-11 @min-[26rem]:w-[50px]" />
        <span className="min-w-0">
          {/* Its state is at the end of the row, or with the label in a narrow card, which leaves the name the room. */}
          <span className="flex flex-wrap items-baseline gap-x-2">
            <span className="section-label">{t('box.external_spool')}</span>
            {state && <span className="@min-[22rem]:hidden">{state}</span>}
          </span>
          <span className={`block font-semibold [overflow-wrap:anywhere] ${idle ? 'text-ink-3' : ''}`}>{slot.name || slot.type ? [slot.vendor, slot.name ?? slot.type].filter(Boolean).join(' ') : <span className="text-ink-3">{t('box.units.not_set')}</span>}{count && <span className="num text-[12.5px] font-normal text-ink-2"> · {count}</span>}</span>
        </span>
      </button>
      <div className="flex items-center gap-1.5">
        {tools.map((tool) => (
          <button key={tool} type="button" className="tone-muted min-h-6 min-w-6 rounded-[5px] border-0 px-1.5 py-px text-[10.5px] font-semibold" aria-label={`${tool} → ${slot.label}`} onClick={() => onTool(Number(tool.slice(1)), slot.index)}>
            {tool}
          </button>
        ))}
        {state && <span className="@max-[22rem]:hidden">{state}</span>}
      </div>
    </div>
  )
}
