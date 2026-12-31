import { lazy, Suspense, type ReactNode } from 'react'
import { Loading, Segmented } from '../components/ui'
import { useMedia } from '../lib/browser'
import { href, useSubPath } from '../lib/router'
import { BoxToolsCard } from '../components/box/BoxTools'
import { useBox } from '../state/box'
import { usePrinting } from '../state/job'
import { usePrinter } from '../state/printer'
import { ToolheadCard, ExtruderCard, ZOffsetCard, SpeedFlowCard, ToolsMenu } from '../components/control/Move'
import { TemperatureChartCard, HeatersCard, TemperatureFansCard, SensorsCard, TempsActions } from '../components/control/Thermals'
import { FansCard, PinsCard, LedsCard, LED_TYPES, useOutputs, usePins } from '../components/control/Outputs'
import { MacrosActions, MacrosTab } from '../components/control/Macros'
import { LimitsCard, RunoutCard, RetractCard } from '../components/control/Limits'
import { LubricateTab, useLubricateOffered } from '../components/lubricate/Lubricate'
import { DashboardPage, regionPage, type GridDefinition } from '../dashboard'
import { t, type MessageKey } from '../i18n'

// The macro editor and its CodeMirror load only when a macro is opened.
const MacroEditor = lazy(() => import('../components/control/MacroEditor').then((m) => ({ default: m.MacroEditor })))

type Tab = 'move' | 'temps' | 'outputs' | 'macros' | 'limits' | 'lubricate'
const TABS: { value: Tab; labelKey: MessageKey; actions?: () => ReactNode }[] = [
  { value: 'move', labelKey: 'control.screen.tab_move', actions: () => <ToolsMenu /> },
  { value: 'temps', labelKey: 'app.chart.title', actions: () => <TempsActions /> },
  { value: 'outputs', labelKey: 'control.screen.tab_outputs' },
  { value: 'macros', labelKey: 'control.screen.tab_macros', actions: () => <MacrosActions /> },
  { value: 'limits', labelKey: 'control.screen.tab_limits' },
  { value: 'lubricate', labelKey: 'lubricate.tab' },
]

const REGIONS: Record<Tab, [string, () => ReactNode][]> = {
  move: [['toolhead', () => <ToolheadCard />], ['box-tools', () => <BoxToolsCard />], ['extruder', () => <ExtruderCard />], ['z-offset', () => <ZOffsetCard />], ['speed-flow', () => <SpeedFlowCard />]],
  temps: [['chart', () => <TemperatureChartCard />], ['heaters', () => <HeatersCard />], ['temperature-fans', () => <TemperatureFansCard />], ['sensors', () => <SensorsCard />]],
  outputs: [['fans', () => <FansCard />], ['pins', () => <PinsCard />], ['leds', () => <LedsCard />]],
  macros: [['macros', () => <MacrosTab />]],
  limits: [['limits', () => <LimitsCard />], ['runout', () => <RunoutCard />], ['retract', () => <RetractCard />]],
  lubricate: [['lubricate', () => <LubricateTab />]],
}

// While a print runs, what an operator changes during one comes first, and the toolhead's position last.
const PRINTING_MOVE = ['z-offset', 'speed-flow', 'extruder', 'toolhead']

// Each card's lane with two columns and with three. A card not listed spans every column.
const LANES: Record<string, [two: number, three: number]> = {
  toolhead: [0, 0], 'box-tools': [1, 1], extruder: [1, 1], 'z-offset': [1, 2], 'speed-flow': [1, 2],
  heaters: [0, 0], 'temperature-fans': [1, 1], sensors: [1, 1],
  fans: [0, 0], pins: [1, 1], leds: [1, 2],
  limits: [0, 0], runout: [1, 1], retract: [1, 1],
}
const PRINTING_LANES: typeof LANES = { 'z-offset': [0, 0], 'speed-flow': [1, 1], extruder: [1, 1], toolhead: [0, 2] }

/** A tab's cards, each flowing in its own lane. */
export function controlLayout(tab: Tab, columns: 1 | 2 | 3, printing = false): GridDefinition {
  const during = printing && tab === 'move'
  const ids = during ? PRINTING_MOVE : REGIONS[tab].map(([id]) => id)
  return { mode: 'flow', columns, gap: 14, placements: ids.map((id, y) => {
    const lane = (during ? PRINTING_LANES : LANES)[id]
    return { id, x: columns === 1 || !lane ? 0 : lane[columns - 2], y, width: lane ? 1 : columns, sizing: 'intrinsic' }
  }) }
}

export function ControlScreen() {
  const path = useSubPath()
  if (path[0] === 'macros' && (path[1] === 'new' || (path[1] === 'edit' && path[2])))
    return (
      <Suspense fallback={<Loading className="py-16" size={22} />}>
        <MacroEditor name={path[1] === 'edit' ? path[2] : null} example={path[1] === 'new' ? path[2] : undefined} />
      </Suspense>
    )
  return <ControlTabs sub={path[0]} />
}

function ControlTabs({ sub }: { sub: string | undefined }) {
  const lubricate = useLubricateOffered()
  const tabs = TABS.filter((item) => item.value !== 'lubricate' || lubricate)
  const tab = tabs.find((item) => item.value === sub) ?? tabs[0]
  const box = useBox()
  const commands = usePrinter((state) => state.commands)
  const hasTools = box.managesTools && box.toolButtons.some(({ tool }) => commands.includes(`T${tool}`))
  const temperatureFans = usePrinter((state) => state.objects.some((object) => object.startsWith('temperature_fan ') && !object.slice(16).startsWith('_')))
  const pins = usePins().length > 0
  const leds = useOutputs(LED_TYPES).length > 0
  const retract = usePrinter((state) => !!state.settings.firmware_retraction && !!state.status.firmware_retraction)
  const printing = usePrinting()
  // Two cards side by side need more width than the smallest tablets have. Tabs with cards enough for a third column
  // get one on wide screens.
  const two = useMedia('(min-width: 64rem)')
  const three = useMedia('(min-width: 100rem)') && (tab.value === 'move' || tab.value === 'outputs')
  const optional: Record<string, boolean> = { 'box-tools': hasTools && !printing, 'temperature-fans': temperatureFans, pins, leds, retract }
  const regions = REGIONS[tab.value]
  const definition = regionPage({
    route: 'control',
    title: t('app.nav.control'),
    actions: <>
      <Segmented label={t('app.nav.control')} value={tab.value} options={tabs.map((item) => ({ value: item.value, label: t(item.labelKey), href: href('control', item.value) }))} />
      {tab.actions && <div className="flex flex-wrap gap-1.5">{tab.actions()}</div>}
    </>,
    regions: Object.fromEntries(regions.map(([id, render]) => [id, { render, available: optional[id] ?? true }])),
    grid: controlLayout(tab.value, three ? 3 : two ? 2 : 1, printing),
    phone: controlLayout(tab.value, 1, printing),
  })
  return <DashboardPage definition={definition} />
}
