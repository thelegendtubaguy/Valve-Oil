// Settings → Printer's skew correction row, and the list it opens. Profiles are added in Valve Oil UI, where the
// calculator's line can be pasted, so the row shows only once there is one.
import type { ReactNode } from 'react'
import { ChevronDown } from 'lucide-react'
import { Chip, Row, SettingsFrame, chosen } from './system'

function Printer({ overlay }: { overlay?: ReactNode }) {
  return (
    <SettingsFrame pane="printer">
      <div className="card p-0!">
        <Row tight first name="Motors off when idle">
          <div className="flex gap-1.5">{['Never', '5 m', '10 m', '30 m', '60 m'].map((v) => <Chip key={v} on={v === '10 m'} className="h-[46px]! px-4!">{v}</Chip>)}</div>
        </Row>
      </div>
      <div className="card p-0!">
        <Row tight first name="Skew correction">
          <button className="btn h-[48px] min-w-[220px] justify-between! px-4! text-[16px]!">Calilantern <ChevronDown size={18} className="text-ink-3" /></button>
        </Row>
      </div>
      <div className="card p-0!">
        {['Bed mesh minimum', 'Bed mesh maximum'].map((name, i) => (
          <Row key={name} tight first={!i} name={name}>
            {['X', 'Y'].map((axis) => <span key={axis} className="flex items-center gap-2 text-[15px] text-ink-3">{axis}<button className="btn num h-[46px] w-[106px] text-[16px]!">{i ? 375 : 15} mm</button></span>)}
          </Row>
        ))}
      </div>
      {overlay}
    </SettingsFrame>
  )
}

function Picker() {
  return (
    <div className="absolute inset-0 grid place-items-center bg-[rgb(0_0_0/0.6)]">
      <div className="card grid w-[640px] gap-3 p-5!">
        <div className="text-[20px] font-bold">Skew correction</div>
        <div className="grid grid-cols-2 gap-2">
          {['Off', 'Calilantern', 'Calilantern ASA'].map((v) => <button key={v} className={`btn h-[52px] text-[16px]! ${v === 'Calilantern' ? chosen : ''}`}>{v}</button>)}
        </div>
      </div>
    </div>
  )
}

export const SKEW: Record<string, () => ReactNode> = {
  'settings-skew': () => <Printer />,
  'settings-skew-picker': () => <Printer overlay={<Picker />} />,
}
