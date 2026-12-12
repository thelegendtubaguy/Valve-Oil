// Home, Preheat, the Box tab and its filament page with Write tag, and Files with its tabs: Home's Box strip became the
// fans, Preheat sits beside the heaters, the Box shows only the buttons that fit where a slot's filament is, a slot's
// filament page is a summary with a page per choice (Material, Brand, Filament, Color) and Same as across its top, and
// Files' folders moved from chips in its top row to tabs in the top bar.
import { useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import {
  ArrowDownToLine,
  ArrowDownWideNarrow,
  ArrowUpFromLine,
  Check,
  ChevronRight,
  Droplets,
  Eject,
  Fan,
  Flame,
  Folder,
  Layers,
  LayoutGrid,
  List,
  Minus,
  Nfc,
  Pencil,
  Plus,
  RotateCcw,
  Scissors,
  Snowflake,
  Thermometer,
} from 'lucide-react'
import { Frame, Segments, Spool } from './main'
import { BED, CHAMBER, NOZZLE, PLANTER, STAND, Bar, Spark, Swatch, cool, hold, rise } from './parts'
import { WriteTagIcon } from '../../src/components/WriteTagIcon'
import { FILAMENT_PALETTE } from '../../src/components/box/filament-palette'
import BOX_EN from '../../src/i18n/locales/en/box.json'
import DATABASE from '../../src/qidi/__tests__/fixtures/filament-0.4.json'

const chosen = 'bg-accent-tint! text-accent-ink! shadow-[inset_0_0_0_1.5px_var(--accent)]!'

function Back({ children }: { children: ReactNode }) {
  return (
    <div className="flex items-center gap-2">
      <button className="btn h-[38px] w-[44px] p-0!">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="m12 19-7-7 7-7" /><path d="M19 12H5" /></svg>
      </button>
      <div className="min-w-0 truncate text-[18px] font-bold">{children}</div>
    </div>
  )
}

// ---- Home ---------------------------------------------------------------------------------------------------------------

function HeaterTile({ h, now, target, line, vals }: { h: typeof NOZZLE; now: number; target?: number; line: string; vals: number[] }) {
  return (
    <div className={`card flex flex-col gap-1.5 p-3! ${target ? 'shadow-[inset_0_0_0_1.5px_var(--accent)]!' : ''}`}>
      <div className="flex items-center gap-2 text-[14px] font-semibold text-ink-2">
        <Swatch c={h.c} />
        {h.name}
        <span className={`ml-auto text-[13px] ${target ? 'font-semibold text-accent-ink' : 'text-ink-3'}`}>{target ? `→ ${target}°` : 'Off'}</span>
      </div>
      <div className="flex items-baseline gap-2">
        <span className="num text-[30px] leading-none font-bold">{now}°</span>
        <span className="truncate text-[13px] text-ink-2">{line}</span>
      </div>
      <Spark vals={vals} w={166} h={28} color={h.c} />
    </div>
  )
}

/** Preheat while every heater is off; Cool down once any has a target. */
function HeatTile({ heating }: { heating?: boolean }) {
  return (
    <button className={`btn h-full w-full flex-col gap-1.5! p-0! text-[15px]! ${heating ? '' : 'btn-primary'}`}>
      {heating ? <Snowflake size={26} /> : <Flame size={26} />}
      {heating ? 'Cool down' : 'Preheat'}
    </button>
  )
}

function Loaded() {
  return (
    <div className="card flex h-full flex-col gap-2 p-4!">
      <div className="section-label">Loaded</div>
      <div className="flex items-center gap-3">
        <Spool color="#f2f2f2" size={48} />
        <div className="min-w-0">
          <div className="line-clamp-2 text-[16px] leading-tight font-bold">QIDI PLA Matte</div>
          <div className="text-[13px] text-ink-2">Box 1 · 1B · T1</div>
        </div>
      </div>
      <div className="mt-1 flex flex-col gap-1">
        <div className="flex justify-between text-[13px]"><span className="num font-bold">412 g left</span><span className="text-ink-3">of 1 kg</span></div>
        <Bar pct={41} h={8} />
      </div>
      <div className="mt-auto grid grid-cols-2 gap-2">
        <button className="btn h-[44px] gap-1.5! px-0! text-[15px]!"><ArrowUpFromLine size={17} /> Unload</button>
        <button className="btn h-[44px] gap-1.5! px-0! text-[15px]!"><Eject size={17} /> Eject</button>
      </div>
    </div>
  )
}

function LastPrint() {
  return (
    <div className="card flex h-full gap-4 p-4!">
      <div className="h-full w-[150px] flex-none overflow-hidden rounded-xl bg-inset">
        <img src={PLANTER} alt="" className="mt-4 h-[150px] w-[150px]" />
      </div>
      <div className="flex min-w-0 flex-1 flex-col">
        <div className="flex items-center gap-2">
          <span className="section-label">Last print</span>
          <span className="pill tone-good ml-auto">Completed</span>
        </div>
        <div className="mt-1 truncate text-[20px] font-bold">planter_ribbed</div>
        <div className="num text-[14px] text-ink-2">4 h 12 m · 38 g PLA · 0.20 mm</div>
        <div className="text-[14px] text-ink-3">2 days ago</div>
        <div className="mt-auto flex gap-2">
          <button className="btn btn-primary h-[52px] flex-[1.4] text-[16px]!"><RotateCcw size={18} /> Print again</button>
          <button className="btn h-[52px] flex-1 text-[16px]!"><Folder size={18} /> Files</button>
        </div>
      </div>
    </div>
  )
}

function FanRead({ name, pct }: { name: string; pct: number }) {
  return (
    <span className="flex items-center gap-2">
      <Fan size={17} className={pct ? 'text-accent-ink' : 'text-ink-3'} />
      <span className="text-[14px] text-ink-2">{name}</span>
      <span className={`num text-[15px] font-bold ${pct ? '' : 'text-ink-3'}`}>{pct ? `${pct}%` : 'Off'}</span>
    </span>
  )
}

/** Fans, and a Box's heat while one heats, with the time left on a timed heat. The whole strip opens Control → Fans. */
function FansStrip({ boxHeat }: { boxHeat?: boolean }) {
  return (
    <div className="card flex h-[58px] items-center gap-4 px-4!">
      <span className="section-label">Fans</span>
      <FanRead name="Part" pct={0} />
      <FanRead name="Aux" pct={40} />
      <FanRead name="Exhaust" pct={35} />
      {boxHeat ? (
        <span className="ml-auto flex items-center gap-3 border-l border-line pl-4">
          <Flame size={18} className="text-accent-ink" />
          <span className="flex flex-col leading-tight">
            <span className="num text-[14px] font-semibold whitespace-nowrap"><span className="text-accent-ink">Heating 55°</span> · 1 h 50 m</span>
            <span className="num text-[13px] whitespace-nowrap text-ink-2">Box 1 · 14% · 26 °C</span>
          </span>
        </span>
      ) : (
        <ChevronRight size={20} className="ml-auto text-ink-3" />
      )}
    </div>
  )
}

function Home({ heating, boxHeat }: { heating?: boolean; boxHeat?: boolean }) {
  return (
    <Frame tab="home" sub={heating ? 'Heating' : 'Ready'}>
      <div className="grid h-full grid-rows-[auto_1fr_auto] gap-3">
        <div className="grid grid-cols-[1fr_1fr_1fr_104px] gap-3">
          {heating ? (
            <HeaterTile h={NOZZLE} now={146} target={220} line="+38°/min" vals={rise(30, 146)} />
          ) : (
            <HeaterTile h={NOZZLE} now={41} line="−4°/min" vals={cool(130, 30, 160)} />
          )}
          {heating ? (
            <HeaterTile h={BED} now={52} target={60} line="+6°/min" vals={rise(26, 52)} />
          ) : (
            <HeaterTile h={BED} now={33} line="−1°/min" vals={cool(58, 27, 300)} />
          )}
          <HeaterTile h={CHAMBER} now={26} line="Steady" vals={hold(26, 0.15)} />
          <HeatTile heating={heating} />
        </div>
        <div className="grid min-h-0 grid-cols-[1fr_223px] gap-3">
          <LastPrint />
          <Loaded />
        </div>
        <FansStrip boxHeat={boxHeat} />
      </div>
    </Frame>
  )
}

// ---- Preheat ------------------------------------------------------------------------------------------------------------

const PRESETS = [
  { name: 'PLA', line: '220° · 60° · Aux 50%' },
  { name: 'PETG', line: '245° · 75° · Aux off' },
  { name: 'ABS', line: '260° · 100° · 50° chamber' },
  { name: 'ASA', line: '260° · 100° · 55° chamber' },
]

function Stepper({ icon, name, value, off, first }: { icon: ReactNode; name: string; value: string; off?: boolean; first?: boolean }) {
  return (
    <div className={`flex h-full items-center gap-3 px-4 ${first ? '' : 'border-t border-line'}`}>
      <span className={off ? 'text-ink-3' : 'text-accent-ink'}>{icon}</span>
      <span className="text-[17px] font-semibold">{name}</span>
      <div className="ml-auto flex items-center gap-2">
        <button className="btn h-[52px] w-[52px] p-0!" disabled={off}><Minus size={22} /></button>
        <div className={`num grid h-[52px] w-[100px] place-items-center rounded-xl bg-inset text-[24px] font-bold ${off ? 'text-ink-3' : ''}`}>{value}</div>
        <button className="btn h-[52px] w-[52px] p-0!"><Plus size={22} /></button>
      </div>
    </div>
  )
}

/** A preset fills the targets on the right; any of them can be changed before Heat, so a custom preheat is the same page. */
function Preheat() {
  return (
    <Frame tab="home" title={<Back>Preheat</Back>}>
      <div className="grid h-full grid-cols-[236px_1fr] gap-3">
        <div className="flex flex-col gap-2">
          <div className="section-label">Presets</div>
          {PRESETS.map((p) => (
            <button key={p.name} className={`btn flex-1 flex-col items-start! justify-center gap-0.5! px-4! ${p.name === 'PLA' ? chosen : ''}`}>
              <span className="text-[18px] font-bold">{p.name}</span>
              <span className={`num text-[13px] font-medium ${p.name === 'PLA' ? 'text-accent-ink' : 'text-ink-2'}`}>{p.line}</span>
            </button>
          ))}
        </div>
        <div className="flex min-h-0 flex-col gap-3">
          <div className="card flex flex-1 flex-col p-0!">
            <Stepper icon={<Flame size={20} />} name="Nozzle" value="220°" first />
            <Stepper icon={<Layers size={20} />} name="Bed" value="60°" />
            <Stepper icon={<Thermometer size={20} />} name="Chamber" value="Off" off />
            <Stepper icon={<Fan size={20} />} name="Aux fan" value="50%" />
          </div>
          <div className="flex gap-3">
            <button className="btn h-[56px] px-5! text-[16px]!"><Snowflake size={18} /> Cool down</button>
            <button className="btn btn-primary h-[56px] flex-1 text-[17px]!"><Flame size={19} /> Heat</button>
          </div>
        </div>
      </div>
    </Frame>
  )
}

// ---- Box ----------------------------------------------------------------------------------------------------------------

const SLOTS = [
  { label: '1A', type: 'PLA', brand: 'QIDI', name: 'QIDI PLA Matte', color: '#2b2f36', tool: 'T0', rfid: true },
  { label: '1B', type: 'PLA', brand: 'QIDI', name: 'QIDI PLA Matte', color: '#f2f2f2', tool: 'T1', loaded: true, rfid: true },
  { label: '1C', type: 'PETG', brand: 'Polymaker', name: 'Polymaker PolyLite PETG', color: '#f2803a', tool: 'T2' },
  { label: '1D', type: '', brand: '', name: '', color: '', tool: 'T3' },
]

function Act({ icon, children, primary }: { icon: ReactNode; children: ReactNode; primary?: boolean }) {
  return <button className={`btn h-[52px] gap-1.5! px-0! text-[15px]! ${primary ? 'btn-primary' : ''}`}>{icon} {children}</button>
}

/** At the toolhead: Unload or Eject. In the Box: Load or Eject. Cut only for the filament at the toolhead. */
function BoxScreen({ sel }: { sel: number }) {
  const s = SLOTS[sel]
  const acts = s.loaded
    ? [
        <Act key="u" icon={<ArrowUpFromLine size={18} />}>Unload</Act>,
        <Act key="e" icon={<Eject size={18} />}>Eject</Act>,
        <Act key="c" icon={<Scissors size={18} />}>Cut</Act>,
      ]
    : [
        <Act key="l" icon={<ArrowDownToLine size={18} />} primary>Load</Act>,
        <Act key="e" icon={<Eject size={18} />}>Eject</Act>,
      ]
  acts.push(<Act key="r" icon={<Nfc size={18} />}>Read tag</Act>, <Act key="f" icon={<Pencil size={18} />}>Filament</Act>)
  return (
    <Frame tab="box" sub="Ready">
      <div className="flex h-full flex-col gap-3">
        <div className="flex items-center gap-3">
          <div className="seg">
            <button className={`h-[40px]! px-4! text-[15px]! ${chosen}`}>Box 1</button>
            <button className="h-[40px]! px-4! text-[15px]!">Box 2</button>
          </div>
          <span className="num flex items-center gap-1.5 text-[15px] text-ink-2"><Droplets size={17} /> 14% · 26 °C</span>
          <div className="card flex h-[46px] flex-1 items-center gap-2.5 px-2.5! py-0!">
            <Spool size={30} empty />
            <div className="leading-tight">
              <div className="section-label text-[10px]!">External spool</div>
              <div className="text-[14px] text-ink-2">Not set</div>
            </div>
          </div>
          <button className="btn h-[46px] px-4! text-[15px]!"><Flame size={18} /> Heat</button>
        </div>
        <div className="grid grid-cols-4 gap-3">
          {SLOTS.map((x, i) => (
            <div key={x.label} className={`card flex flex-col items-center gap-1 px-2! py-2.5! ${i === sel ? 'shadow-[inset_0_0_0_2px_var(--accent)]!' : ''}`}>
              <Spool color={x.color} size={62} empty={!x.type} label={x.label} />
              <div className="flex items-center gap-1 text-[16px] font-bold">
                {x.type || 'Empty'}
                {x.rfid && <Nfc size={14} className="text-ink-3" />}
              </div>
              <div className="h-[18px] truncate text-[13px] text-ink-2">{x.brand}</div>
              <div className="flex gap-1">
                <span className="pill text-[12px]!">{x.tool}</span>
                {x.loaded && <span className="pill tone-accent text-[12px]!">Loaded</span>}
              </div>
            </div>
          ))}
        </div>
        <div className="card flex min-h-0 flex-1 flex-col gap-2 p-3!">
          <div className="section-label">Box 1 · {s.label} · {s.tool}{s.loaded ? ' · loaded' : ''}</div>
          <button className="-mt-1 flex items-center gap-2 text-[19px] font-bold">{s.name} <Pencil size={16} className="text-ink-3" /></button>
          <div className="-mt-1 text-[14px] text-ink-2">{s.loaded ? 'Nozzle 190–230 °C · Heat up to 50 °C · Set from the spool’s tag' : 'Nozzle 230–260 °C · Heat up to 65 °C · Set by hand'}</div>
          <div className={`mt-auto grid gap-2 ${acts.length === 5 ? 'grid-cols-5' : 'grid-cols-4'}`}>{acts}</div>
        </div>
      </div>
    </Frame>
  )
}

// ---- A slot's filament: a summary, then a page per choice ----------------------------------------------------------

// QIDI's filament database (the Max 4's 01.01.07.02, the copy VO UI's tests read) grouped as the VO screen groups it:
// families from each type's first segment, brands Generic first then A to Z, and filaments without the brand and type.
type Fil = { id: string; name: string; type: string; vendor: string }
const FILAMENTS: Fil[] = Object.entries(DATABASE as Record<string, { filament_id: string; type: string; filament_vendor: string }>).map(
  ([name, f]) => ({ id: f.filament_id, name, type: f.type, vendor: f.filament_vendor }),
)
const byId = (id: string) => FILAMENTS.find((f) => f.id === id)!
const FAMILY_ORDER = ['PLA', 'PETG', 'ABS', 'ASA', 'TPU', 'PA', 'PC', 'PET', 'PPS', 'PPA', 'PEBA', 'PVA']
const az = (a: string, b: string) => a.localeCompare(b, undefined, { sensitivity: 'base' })
const familyOf = (type: string) => {
  const base = type.split('-')[0]
  return /^(PA\d*|PAHT|UltraPA)$/i.test(base) ? 'PA' : base
}
function families() {
  const all = [...new Set(FILAMENTS.map((f) => familyOf(f.type)))]
  return [...FAMILY_ORDER.filter((f) => all.includes(f)), ...all.filter((f) => !FAMILY_ORDER.includes(f)).sort(az)]
}
/** The plain type first, then by how many filaments, support last. */
function types(family: string) {
  const count = new Map<string, number>()
  for (const f of FILAMENTS) if (familyOf(f.type) === family) count.set(f.type, (count.get(f.type) ?? 0) + 1)
  const rank = (t: string) => (t === family ? 0 : t.endsWith('-S') ? 2 : 1)
  return [...count.keys()].sort((a, b) => rank(a) - rank(b) || count.get(b)! - count.get(a)! || az(a, b))
}
/** PLA-AERO reads PLA Aero and PLA-S Support, or PAHT Support where the family has several supports. */
function typeLabel(type: string) {
  if (type.endsWith('-S')) return types(familyOf(type)).filter((t) => t.endsWith('-S')).length > 1 ? `${type.slice(0, -2)} Support` : 'Support'
  return type.replace(/-AERO$/, ' Aero')
}
function brands(type: string) {
  const all = [...new Set(FILAMENTS.filter((f) => f.type === type).map((f) => f.vendor))]
  return [...(all.includes('Generic') ? ['Generic'] : []), ...all.filter((v) => v !== 'Generic').sort(az)]
}
const productsOf = (type: string, vendor: string) => FILAMENTS.filter((f) => f.type === type && f.vendor === vendor)
const shortName = (f: Fil) => (f.name.startsWith(`${f.vendor} `) ? f.name.slice(f.vendor.length + 1) : f.name)
const productLabel = (f: Fil) => {
  const s = shortName(f)
  return s.startsWith(`${f.type} `) && s.length > f.type.length + 1 ? s.slice(f.type.length + 1) : s
}
/** A type keeps the brand when it makes it, else Generic, else QIDI, else the first. */
function pickType(type: string, vendor: string) {
  const same = FILAMENTS.filter((f) => f.type === type)
  return same.find((f) => f.vendor === vendor) ?? same.find((f) => f.vendor === 'Generic') ?? same.find((f) => f.vendor === 'QIDI') ?? same[0]
}

const PALETTE = FILAMENT_PALETTE.map((c) => ({ hex: c.hex, name: (BOX_EN.colors as Record<string, string>)[c.key] }))
const colorName = (hex: string | null) => (hex ? (PALETTE.find((c) => c.hex === hex.toUpperCase())?.name ?? `Custom ${hex.toUpperCase()}`) : 'No color')
const ink = (hex: string) => (parseInt(hex.slice(1), 16) > 0x999999 ? '#222' : '#fff')

type FilSlot = { index: number; label: string; filament: string | null; color: string | null }
const L = (index: number, filament: string | null, color: string | null): FilSlot => ({
  index,
  label: index === 16 ? 'Ext' : `${Math.floor(index / 4) + 1}${'ABCD'[index % 4]}`,
  filament,
  color,
})
/** Two Boxes, as the Box tab's mockups: 1B holds QIDI PLA Matte Basic in white. */
const TWO_BOXES: FilSlot[] = [L(0, 'QFA01', '#33373D'), L(1, 'QFA01', '#FFFFFF'), L(2, 'QFL20', '#FF7A1A'), L(3, null, null), L(4, 'QFG03', '#2F6BFF'), L(5, null, null), L(6, null, null), L(7, null, null)]
/** Four Boxes and the external spool: 1B holds Generic PLA in red, and 15 other slots hold filament. */
const FOUR_BOXES: FilSlot[] = [
  L(0, 'QFA01', '#33373D'), L(1, 'QFA90', '#E5484D'), L(2, 'QFG00', '#2F6BFF'), L(3, null, null),
  L(4, 'QFA00', '#FFFFFF'), L(5, 'QFA00', '#000000'), L(6, 'QFZ23', '#E46FA8'), L(7, 'QFZ27', '#B87333'),
  L(8, 'QFB01', '#8A8F98'), L(9, 'QFB01', '#000000'), L(10, 'QFA50', '#33373D'), L(11, 'QFG50', '#000000'),
  L(12, 'QFY19', '#30A46C'), L(13, 'QFY19', '#F5C542'), L(14, 'QFW27', '#4CC9F0'), L(15, 'QFU01', '#FF7A1A'),
  L(16, 'QFZ27', '#D9B44A'),
]

type FilStep = 'material' | 'brand' | 'filament' | 'color'
const STEP_TITLES: Record<FilStep, string> = { material: 'Material', brand: 'Brand', filament: 'Filament', color: 'Color' }

function ScreenChip({ on, children, onClick, h }: { on?: boolean; children: ReactNode; onClick?: () => void; h: number }) {
  return (
    <button className={`btn min-w-0 px-1! text-[16px]! ${on ? 'tool-on' : ''}`} style={{ height: h }} onClick={onClick}>
      <span className="truncate">{children}</span>
    </button>
  )
}

/** Every choice as equal chips, `cols` across; nothing waits behind More. */
function ChipGrid({ options, value, onPick, render, cols, h = 48 }: { options: string[]; value: string; onPick: (v: string) => void; render?: (v: string) => string; cols: number; h?: number }) {
  return (
    <div className="grid gap-2" style={{ gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))` }}>
      {options.map((o) => (
        <ScreenChip key={o} on={o === value} onClick={() => onPick(o)} h={h}>
          {render ? render(o) : o}
        </ScreenChip>
      ))}
    </div>
  )
}

const ring = (on: boolean) => (on ? '0 0 0 2px var(--page), 0 0 0 4px var(--accent)' : 'inset 0 0 0 1px rgb(255 255 255 / 0.12)')

/** The filament page: Same as and a row per choice, each opening a page of big choices that comes back once picked. */
function SlotEdit({ slots = TWO_BOXES, start = null, from, scrolled = 0, writing }: { slots?: FilSlot[]; start?: FilStep | null; from?: string; scrolled?: number; writing?: boolean }) {
  const edited = slots[1]
  const [id, setId] = useState(from ?? edited.filament!)
  const [color, setColor] = useState<string | null>(edited.color)
  const [step, setStep] = useState<FilStep | null>(start)
  const strip = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    if (strip.current) strip.current.scrollLeft = scrolled
  }, [scrolled, step])
  const f = byId(id)
  const family = familyOf(f.type)
  const products = productsOf(f.type, f.vendor)
  const others = slots.filter((s) => s !== edited && s.filament)
  const done = (fn: (v: string) => void) => (v: string) => (fn(v), setStep(null))
  const pickFamily = (fam: string) => (setId(pickType(types(fam)[0], f.vendor).id), types(fam).length <= 1 && setStep(null))
  const picked = color?.toUpperCase()
  if (step) {
    const used = [...Map.groupBy(slots.filter((s) => s.filament && s.color), (s) => s.color!.toUpperCase()).values()].map((g) => ({ hex: g[0].color!, label: g.map((s) => s.label).join(' ') }))
    const support = typeLabel(f.type) === 'Support'
    return (
      <Frame tab="box" title={<Back>{edited.label} · {STEP_TITLES[step]}</Back>}>
        {step === 'material' && (
          <div className="flex flex-col gap-3">
            <div>
              <div className="section-label mb-1.5">Material</div>
              <ChipGrid options={families()} value={family} onPick={pickFamily} cols={6} />
            </div>
            {types(family).length > 1 && (
              <div>
                <div className="section-label mb-1.5">{family} type</div>
                <ChipGrid options={types(family)} value={f.type} onPick={done((t) => setId(pickType(t, f.vendor).id))} render={typeLabel} cols={4} />
              </div>
            )}
          </div>
        )}
        {step === 'brand' && (
          <div>
            <div className="section-label mb-1.5">{support ? `${family} Support` : f.type} brands</div>
            <ChipGrid options={brands(f.type)} value={f.vendor} onPick={done((v) => setId(productsOf(f.type, v)[0].id))} cols={4} h={52} />
          </div>
        )}
        {step === 'filament' && (
          <div>
            <div className="section-label mb-1.5">{f.vendor} {f.type}</div>
            <ChipGrid options={products.map((x) => x.id)} value={f.id} onPick={done(setId)} render={(x) => productLabel(byId(x))} cols={4} />
          </div>
        )}
        {step === 'color' && (
          <div className="flex min-w-0 flex-col gap-3">
            <div>
              <div className="section-label mb-1.5">In use</div>
              <div ref={strip} className="-mx-3 flex gap-2 overflow-x-auto px-3 pb-1 [scrollbar-width:none]">
                {used.map((c) => {
                  const on = picked === c.hex.toUpperCase()
                  return (
                    <button key={c.hex} title={colorName(c.hex)} onClick={() => (setColor(c.hex), setStep(null))} className="grid h-[44px] min-w-[70px] flex-none place-items-center rounded-xl px-2" style={{ background: c.hex, boxShadow: ring(on) }}>
                      <span className="flex items-center gap-1 text-[13px] font-bold whitespace-nowrap" style={{ color: ink(c.hex) }}>{on && <Check size={16} />}{c.label}</span>
                    </button>
                  )
                })}
              </div>
            </div>
            <div>
              <div className="section-label mb-1.5">Color · {colorName(color)}</div>
              <div className="grid grid-cols-9 gap-2">
                {PALETTE.map((c) => {
                  const on = picked === c.hex
                  return (
                    <button key={c.hex} title={c.name} onClick={() => (setColor(c.hex), setStep(null))} className="grid h-[44px] place-items-center rounded-xl" style={{ background: c.hex, boxShadow: ring(on) }}>
                      {on && <Check size={20} color={ink(c.hex)} />}
                    </button>
                  )
                })}
              </div>
            </div>
          </div>
        )}
      </Frame>
    )
  }
  const row = (k: FilStep, value: ReactNode) => (
    <button className="flex h-[52px] w-full items-center gap-3 border-t border-line px-4 text-left first:border-t-0" onClick={() => setStep(k)}>
      <span className="section-label w-[90px]">{STEP_TITLES[k]}</span>
      <span className="flex min-w-0 flex-1 items-center gap-2 text-[17px] font-semibold">{value}</span>
      <ChevronRight size={20} className="text-ink-3" />
    </button>
  )
  return (
    <Frame tab="box" title={<Back>Box 1 · {edited.label} filament</Back>}>
      <div className="flex h-full flex-col">
        <div className="section-label mb-1.5">Same as</div>
        <div ref={strip} className="-mx-3 flex gap-2 overflow-x-auto px-3 pb-1 [scrollbar-width:none]">
          {others.map((s) => {
            const o = byId(s.filament!)
            const on = s.filament === id && s.color?.toUpperCase() === picked
            return (
              <button key={s.index} className={`btn h-[56px] w-[164px] flex-none justify-start! gap-2! px-2! ${on ? 'tool-on' : ''}`} onClick={() => (setId(s.filament!), setColor(s.color))}>
                <Spool color={s.color!} size={38} label={s.label} />
                <span className="grid min-w-0 text-left leading-tight">
                  <span className="truncate text-[14px]">{shortName(o)}</span>
                  <span className="truncate text-[12px] text-ink-3">{o.vendor}</span>
                </span>
              </button>
            )
          })}
        </div>
        <div className="card mt-3 overflow-hidden p-0!">
          {row('material', <>{family}{f.type !== family && <span className="text-ink-3">· {typeLabel(f.type)}</span>}</>)}
          {row('brand', f.vendor)}
          {products.length > 1 && row('filament', productLabel(f))}
          {row('color', <><span className="h-6 w-6 rounded-md" style={{ background: color ?? 'transparent', boxShadow: 'inset 0 0 0 1px rgb(255 255 255 / 0.2)' }} />{colorName(color)}</>)}
        </div>
        <div className="mt-auto flex items-center gap-2">
          <button className="btn h-[52px] px-4! text-[15px]!"><Nfc size={18} /> Read tag</button>
          <button className="btn h-[52px] px-4! text-[15px]!"><WriteTagIcon size={18} /> Write tag</button>
          <div className="ml-auto flex min-w-0 items-center gap-2 text-[15px] font-semibold"><Spool color={color ?? undefined} size={34} /> <span className="truncate">{f.name}</span></div>
          <button className="btn btn-primary h-[52px] w-[140px] flex-none text-[16px]!">Save</button>
        </div>
      </div>
      {writing && (
        <div className="absolute inset-0 grid place-items-center bg-[rgb(0_0_0/0.6)]">
          <div className="card flex w-[500px] flex-col gap-3 p-5!">
            <div className="flex items-center gap-3">
              <Spool color={color ?? undefined} size={48} />
              <div className="min-w-0">
                <div className="section-label">Write tag · Box 1 · {edited.label}</div>
                <div className="text-[19px] font-bold">{f.name} · {colorName(color)}</div>
              </div>
            </div>
            <div className="text-[15px] text-ink-2">Filament is fed from this slot, so the Box can’t turn the spool. Turn it slowly backward by hand for up to a minute.</div>
            <div className="flex flex-col gap-1">
              <div className="flex justify-between text-[13px]"><span className="font-semibold text-accent-ink">Turn the spool slowly backward by hand…</span><span className="num text-ink-3">38 s left</span></div>
              <Bar pct={37} h={8} />
            </div>
            <button className="btn h-[52px] text-[16px]!">Hide</button>
          </div>
        </div>
      )}
    </Frame>
  )
}

// ---- Files --------------------------------------------------------------------------------------------------------------

const FILES = [
  { name: 'headphone_stand', time: '4 h 46 m', fil: 'PLA', state: 'Printed 2×', thumb: STAND, color: '#f2f2f2' },
  { name: 'planter_ribbed', time: '4 h 12 m', fil: 'PLA', state: 'Printed', thumb: PLANTER, color: '#5aa469' },
  { name: 'cable_clip_x8', time: '38 m', fil: 'PETG', state: 'New', thumb: STAND, color: '#f2803a' },
  { name: 'drawer_divider_long_version_v3', time: '2 h 05 m', fil: 'PLA +1', state: 'Cancelled', thumb: PLANTER, color: '#2b2f36' },
  { name: 'gridfinity_bin_2x3', time: '1 h 22 m', fil: 'PLA', state: 'New', thumb: PLANTER, color: '#3f82cf' },
  { name: 'phone_dock', time: '3 h 10 m', fil: 'PETG', state: 'Failed', thumb: STAND, color: '#c94558' },
]
const FOLDERS = [
  { name: 'Calibration', line: 'Folder · changed 2 days ago' },
  { name: 'Customer orders', line: 'Folder · changed 10 days ago' },
  { name: 'Gridfinity', line: 'Folder · changed 5 days ago' },
  { name: 'Spares', line: 'Folder · changed 11/15/2026' },
]
const tone = (st: string) => (st === 'New' ? 'tone-accent' : st === 'Failed' ? 'tone-bad' : st === 'Cancelled' ? 'tone-warn' : '')

/** Files, Folders, and USB (only while a drive is in) in the top bar, as Control's tabs; sort and view beside them. */
function FilesFrame({ tab, usb = true, grid, children }: { tab: 'files' | 'folders' | 'usb'; usb?: boolean; grid?: boolean; children: ReactNode }) {
  return (
    <Frame
      tab="files"
      title={
        <div className="flex items-center gap-2">
          <Segments
            value={tab}
            options={[
              { value: 'files', label: <>Files</> },
              { value: 'folders', label: <>Folders</> },
              ...(usb ? [{ value: 'usb' as const, label: <>USB</> }] : []),
            ]}
          />
          <button className="btn ml-auto h-[40px] px-3! text-[15px]!"><ArrowDownWideNarrow size={18} /> Newest</button>
          <div className="seg">
            <button className={`h-[38px]! w-[42px] justify-center p-0! ${grid ? chosen : ''}`}><LayoutGrid size={18} /></button>
            <button className={`h-[38px]! w-[42px] justify-center p-0! ${grid ? '' : chosen}`}><List size={18} /></button>
          </div>
        </div>
      }
    >
      {children}
    </Frame>
  )
}

function FilesList({ usb }: { usb?: boolean }) {
  return (
    <FilesFrame tab="files" usb={usb}>
      <div className="card flex h-full flex-col overflow-hidden p-0!">
        {FILES.map((f, i) => (
          <div key={f.name} className={`flex h-[66px] flex-none items-center gap-3 px-3 ${i ? 'border-t border-line' : ''}`}>
            <div className="grid h-[52px] w-[52px] flex-none place-items-center rounded-lg bg-inset"><img src={f.thumb} alt="" className="h-[46px] w-[46px]" /></div>
            <div className="min-w-0 flex-1">
              <div className="truncate text-[16px] font-bold">{f.name}</div>
              <div className="num flex items-center gap-1.5 text-[13px] text-ink-2">
                <span className="inline-block h-[10px] w-[10px] rounded-full" style={{ background: f.color }} />
                {f.fil} · {f.time}
              </div>
            </div>
            {f.state && <span className={`pill ${tone(f.state)} text-[13px]!`}>{f.state}</span>}
            <ChevronRight size={20} className="text-ink-3" />
          </div>
        ))}
      </div>
    </FilesFrame>
  )
}

function FilesGrid() {
  return (
    <FilesFrame tab="files" grid>
      <div className="grid h-full grid-cols-[repeat(4,minmax(0,1fr))] gap-3 overflow-hidden">
        {FILES.map((f) => (
          <div key={f.name} className="card flex min-w-0 flex-col gap-1.5 p-2!">
            <div className="relative grid h-[150px] place-items-center rounded-xl bg-inset">
              <img src={f.thumb} alt="" className="h-[130px] w-[130px]" />
              {f.state && <span className={`pill ${tone(f.state)} absolute top-1.5 left-1.5 text-[12px]!`}>{f.state}</span>}
            </div>
            <div className="truncate px-1 text-[15px] leading-tight font-bold">{f.name}</div>
            <div className="num flex items-center gap-1.5 px-1 text-[13px] text-ink-2">
              <span className="inline-block h-[10px] w-[10px] rounded-full" style={{ background: f.color }} />
              {f.fil} · {f.time}
            </div>
          </div>
        ))}
      </div>
    </FilesFrame>
  )
}

function FilesFolders() {
  return (
    <FilesFrame tab="folders">
      <div className="card flex flex-col overflow-hidden p-0!">
        {FOLDERS.map((f, i) => (
          <div key={f.name} className={`flex h-[66px] flex-none items-center gap-3 px-3 ${i ? 'border-t border-line' : ''}`}>
            <div className="grid h-[52px] w-[52px] flex-none place-items-center rounded-lg bg-inset text-accent-ink"><Folder size={26} /></div>
            <div className="min-w-0 flex-1">
              <div className="truncate text-[16px] font-bold">{f.name}</div>
              <div className="num text-[13px] text-ink-2">{f.line}</div>
            </div>
            <ChevronRight size={20} className="text-ink-3" />
          </div>
        ))}
      </div>
    </FilesFrame>
  )
}

export const HOME_BOX_FILES: Record<string, () => ReactNode> = {
  home: () => <Home boxHeat />,
  'home-heating': () => <Home heating />,
  preheat: Preheat,
  box: () => <BoxScreen sel={1} />,
  'box-at-slot': () => <BoxScreen sel={2} />,
  'box-slot-edit': () => <SlotEdit />,
  'box-slot-edit-four-boxes': () => <SlotEdit slots={FOUR_BOXES} scrolled={600} />,
  'box-slot-edit-material': () => <SlotEdit slots={FOUR_BOXES} start="material" />,
  'box-slot-edit-filament': () => <SlotEdit slots={FOUR_BOXES} start="filament" from="QFZ23" />,
  'box-slot-edit-color': () => <SlotEdit slots={FOUR_BOXES} start="color" />,
  'tag-write': () => <SlotEdit writing />,
  'files-grid': FilesGrid,
  'files-list': () => <FilesList usb />,
  'files-no-usb': () => <FilesList usb={false} />,
  'files-folders': FilesFolders,
}
