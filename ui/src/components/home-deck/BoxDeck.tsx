// The Box card for Home, and the only place the Box is run from: Use QIDI Box, every slot, each Box's air and heater,
// the filament path in one row, the selected slot's details and actions, tool mapping, Box settings, warnings, and a
// link to the filament library.
import { useState } from 'react'
import { Box as BoxIcon, CircleAlert, Disc3, Pencil, Settings2 } from 'lucide-react'
import { BoxUnits } from '../box/BoxUnits'
import { BoxSettingsDialog } from '../box/BoxSettingsDialog'
import { HeaterDialog } from '../box/HeaterDialog'
import { SlotPanel } from '../box/SlotPanel'
import { ToolMapDialog } from '../box/ToolMapDialog'
import { FilamentRail } from '../box/FilamentRail'
import { Operation, PauseError } from '../box/Operation'
import { FeedStoppedNotice } from '../box/FeedStoppedNotice'
import { Card, Notice, Toggle } from '../ui'
import { boxCommands, slotByIndex, useBox, boxSwitch, QIDI_BOX_EXTERNAL_SLOT, type BoxState } from '../../state/box'
import { useKlippyReady } from '../../state/printer'
import { href } from '../../lib/router'
import { t } from '../../i18n'
import { usePhoneFold } from './fold'
import { send } from '../control/common'

export function BoxDeck() {
  const box = useBox()
  const [selected, setSelected] = useState<number | null>(null)
  const [mapOpen, setMapOpen] = useState(false)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [heater, setHeater] = useState<number | null>(null)
  // The slot with stranded filament is selected when it appears.
  const [stranded, setStranded] = useState<number | null>(null)
  if (box.strandedSlot !== stranded) {
    setStranded(box.strandedSlot)
    if (box.strandedSlot != null) setSelected(box.strandedSlot)
  }
  const fallback = box.loadedSlot ?? box.slots.find((s) => s.present && s.index !== QIDI_BOX_EXTERNAL_SLOT)?.index ?? box.slots[0]?.index ?? null
  const current = slotByIndex(box, selected) ? selected : fallback
  const slot = slotByIndex(box, current)
  const onTool = (_tool: number, s: number) => (box.mappingLocked ? setSelected(s) : setMapOpen(true))
  const fold = usePhoneFold('box')
  return (
    <>
      <Card
        fold={fold}
        icon={<BoxIcon size={14} />}
        title="QIDI Box"
        asideClassName="flex min-w-0 flex-1 items-center justify-end gap-0.5"
        aside={
          <>
            <UseBoxSwitch box={box} />
            <button className="iconbtn h-7 w-7" disabled={box.mappingLocked} onClick={() => setMapOpen(true)} title={box.mappingLocked ? t('home.box.tools_locked') : t('box.screen.tool_mapping')} aria-label={t('box.screen.tool_mapping')}>
              <Pencil size={14} />
            </button>
            <button className="iconbtn h-7 w-7" onClick={() => setSettingsOpen(true)} title={t('box.screen.settings')} aria-label={t('box.screen.settings')}>
              <Settings2 size={15} />
            </button>
            <FilamentLibraryLink />
          </>
        }
      >
        {/* Where the filament is first, then the chosen slot's spool, then every slot to choose from. */}
        <div className="grid grid-cols-1 gap-3">
          {(box.task || box.sent) && <Operation box={box} />}
          {box.pauseError && <PauseError error={box.pauseError} />}
          <FilamentRail box={box} onSelect={setSelected} />
          <FeedStoppedNotice />
          {!box.flowPaused &&
            box.warnings.map((w) => (
              <Notice key={w} tone="warn" icon={<CircleAlert size={15} />}>
                {w}
              </Notice>
            ))}
        </div>
        {slot && (
          <div className="deck-sec">
            <SlotPanel box={box} slot={slot} />
          </div>
        )}
        <div className="deck-sec">
          <BoxUnits box={box} selected={current} onSelect={setSelected} onTool={onTool} onHeater={setHeater} />
        </div>
      </Card>
      {/* Built only while open. Closed, their rows would still be built on every render of the card. */}
      {mapOpen && <ToolMapDialog box={box} open onClose={() => setMapOpen(false)} />}
      {settingsOpen && <BoxSettingsDialog box={box} open onClose={() => setSettingsOpen(false)} />}
      {heater != null && <HeaterDialog box={box} boxNumber={heater} onClose={() => setHeater(null)} />}
    </>
  )
}

export function FilamentLibraryLink() {
  return (
    <a href={href('filaments')} className="iconbtn h-7 w-7" title={t('box.filaments.library_title')} aria-label={t('box.filaments.library_title')}>
      <Disc3 size={15} />
    </a>
  )
}

/**
 * Use QIDI Box (enable_box), for every later print whichever client starts it. Shown with a Box attached, and fixed
 * while Klipper isn't ready or a print is running or paused, showing what the print uses.
 */
function UseBoxSwitch({ box }: { box: BoxState }) {
  const ready = useKlippyReady()
  const { shown, locked } = boxSwitch(box, ready)
  if (!shown) return null
  const label = t('box.settings.enable_box')
  return (
    <label className="mr-1.5 flex min-w-0 flex-1 items-center gap-2 text-[12.5px] font-semibold text-ink-2" title={locked && ready ? t('home.box.use_box_locked') : label}>
      {/* A label that doesn't fit wraps under this one line, out of sight, and leaves the switch beside the title. */}
      <span className="flex h-5 min-w-0 flex-1 flex-wrap justify-end overflow-hidden leading-5 whitespace-nowrap">
        <span className="h-5 w-px" />
        <span>{label}</span>
      </span>
      <Toggle checked={box.enabled} label={label} disabled={locked} onChange={(v) => send(boxCommands.setting('enable_box', v, box))} />
    </label>
  )
}
