// Mockups of History's Box tab and a Box flow's replay, with records the flow tests made. Development only: not built
// into Valve Oil UI.
//
//   npm run dev, then http://localhost:5173/dev/box-flows/#tab
//   #load, #unload, #change, #failed, #recovered, or #external for a replay, and ?at=<seconds> for a moment of it
//   ?theme=light
import { createRoot } from 'react-dom/client'
import { Cog, FolderOpen } from 'lucide-react'
import '../../src/styles.css'
import fixtures from '../../src/components/box/flows/fixtures/flows.json'
import { Card, Dialog, PageHeader, Segmented } from '../../src/components/ui'
import { FlowReplay } from '../../src/components/box/flows/FlowReplay'
import { FlowRow } from '../../src/components/box/flows/FlowRow'
import { kindLabel, slotsLabel } from '../../src/components/box/flows/labels'
import { parseFlow, type FlowRecord } from '../../src/components/box/flows/record'
import type { FlowSummary } from '../../src/state/box-flows'
import { initLanguage, t } from '../../src/i18n'

const params = new URLSearchParams(location.search)
if (params.get('theme') === 'light') document.documentElement.classList.remove('dark')
const view = location.hash.slice(1) || 'tab'

const NOW = 1798480000
const ERROR = { code: 'QDE_004_006', message: "2B's filament didn't reach the toolhead filament sensor, after its retries and shake.", step: 'BOX_LOAD' }
const row = (seq: number, more: Partial<FlowSummary>): FlowSummary => ({ seq, id: String(seq), start: NOW - (20 - seq) * 1370, duration: 88 + ((seq * 37) % 11), kind: 'change', slot: 1, from: 0, result: 'done', filament: 'QIDI PLA Basic', color: '#2F6BFF', print: 'planter_ribbed.gcode.3mf', push: 1001 + ((seq * 5) % 16), error: null, replay: true, ...more })
const FLOWS = [
  row(20, { kind: 'unload', slot: 1, from: null, duration: 14, push: null, print: null }),
  row(19, {}),
  row(18, { slot: 0, from: 1, color: '#F2EFE8' }),
  row(17, { result: 'recovered', duration: 137 }),
  row(16, { slot: 0, from: 1, color: '#F2EFE8' }),
  row(15, { kind: 'start', slot: 0, from: null, color: '#F2EFE8', duration: 107 }),
  row(14, { kind: 'load', slot: 5, from: null, result: 'failed', filament: 'QIDI PETG-CF', color: '#1D1D1F', duration: 138, push: null, print: null, error: ERROR }),
  row(13, { kind: 'hub', slot: 5, from: null, filament: 'QIDI PETG-CF', color: '#1D1D1F', duration: 11, push: null, print: null }),
  row(12, { kind: 'eject', slot: 5, from: null, filament: 'Generic ABS', color: '#C84A5A', duration: 12, push: null, print: null, replay: false }),
]

function Tab() {
  const picks = [t('flows.all_slots'), t('flows.all_kinds'), t('flows.all_results')]
  return (
    <div className="mx-auto grid max-w-[1200px] grid-cols-1 gap-4 p-4">
      <PageHeader title={t('app.nav.history')}>
        <Segmented value="box" options={['Jobs', 'Queue', 'Timelapse', 'Box'].map((label) => ({ value: label.toLowerCase(), label, href: '#tab' }))} />
      </PageHeader>
      <Card title={t('flows.title')} icon={<Cog size={14} />} aside={<button className="btn btn-sm"><FolderOpen size={14} /> {t('flows.open_file')}</button>}>
        <div className="mb-2 flex flex-wrap gap-2">
          {picks.map((label) => (
            <select key={label} className="field w-auto!" aria-label={label}>
              <option>{label}</option>
            </select>
          ))}
        </div>
        {FLOWS.map((flow) => (
          <FlowRow key={flow.seq} flow={flow} onOpen={() => {}} />
        ))}
        <div className="mt-3 flex justify-center">
          <button className="btn btn-sm">{t('flows.more')}</button>
        </div>
      </Card>
    </div>
  )
}

function Replay({ name }: { name: keyof typeof fixtures }) {
  const flow = parseFlow(fixtures[name]) as FlowRecord
  const colors: Record<number, string> = { 0: '#F2EFE8', 1: '#2F6BFF', 16: '#FF7A1A' }
  for (const [slot, filament] of Object.entries(flow.filaments)) filament.color = colors[Number(slot)]
  return (
    <Dialog open onClose={() => {}} size="wide" title={t('flows.replay.title', { kind: kindLabel(flow.kind), slots: slotsLabel(flow) })} footer={<button className="btn btn-sm">{t('flows.replay.save')}</button>}>
      <FlowReplay flow={flow} at={params.has('at') ? Number(params.get('at')) : undefined} />
    </Dialog>
  )
}

void initLanguage().then(() => createRoot(document.getElementById('root')!).render(view in fixtures ? <Replay name={view as keyof typeof fixtures} /> : <Tab />))
