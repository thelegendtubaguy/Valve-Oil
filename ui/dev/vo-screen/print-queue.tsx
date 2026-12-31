// The print queue on the VO screen: Home with prints waiting, the build plate question after a print, the queue as a tab
// of Prints, and adding a print while another runs.
import type { ReactNode } from 'react'
import { ArrowDown, ArrowUp, ArrowUpFromLine, ChevronRight, Eject, Flame, ListPlus, Minus, Play, Plus, RotateCcw, SkipForward, Trash2, TriangleAlert } from 'lucide-react'
import { Frame, Segments, Spool } from './main'
import { Toggle } from './flow'
import { BED, Bar, CHAMBER, LoadedSpool, NOZZLE, PLANTER, PrintCard, STAND, SparkRow, SparkTile, Stat, cool, hold, rise } from './parts'
import { Back } from './system'
import { BLACK, CLIP, HOOK, ORANGE, QUEUE, WHITE, type Queued, type Used } from './print-queue-data'

// ---- parts ----------------------------------------------------------------------------------------------------------------

function Thumb({ src, size }: { src: string; size: number }) {
  return <div className="grid flex-none place-items-center rounded-xl bg-inset" style={{ width: size, height: size }}><img src={src} alt="" style={{ width: size * 0.9, height: size * 0.9 }} /></div>
}

function Slot({ used, size = 26 }: { used: Used; size?: number }) {
  return (
    <span className="flex min-w-0 items-center gap-1.5 text-[14px]">
      <Spool color={used.color} size={size} />
      <span className="font-bold">{used.slot}</span>
      <span className="truncate text-ink-2">{used.name}</span>
    </span>
  )
}

const Label = ({ children }: { children: ReactNode }) => <div className="section-label flex items-center gap-2">{children}</div>
const Copies = ({ n }: { n?: number }) => (n ? <span className="num flex-none text-[15px] font-bold text-ink-3">×{n}</span> : null)

function Heaters() {
  return (
    <div className="grid grid-cols-[1fr_1fr_1fr_104px] gap-3">
      <SparkTile h={NOZZLE} now={41} line="−4°/min" vals={cool(130, 30, 160)} />
      <SparkTile h={BED} now={33} line="−1°/min" vals={cool(58, 27, 300)} />
      <SparkTile h={CHAMBER} now={26} line="Steady" vals={hold(26, 0.15)} />
      <button className="btn btn-primary h-full w-full flex-col gap-1.5! p-0! text-[15px]!"><Flame size={26} /> Preheat</button>
    </div>
  )
}

/** Home's own rows with `card` where the last print is. */
function HomeWith({ card }: { card: ReactNode }) {
  return (
    <Frame tab="home" sub="Ready">
      <div className="grid h-full grid-rows-[auto_1fr_auto] gap-3">
        <Heaters />
        <div className="grid min-h-0 grid-cols-[1fr_223px] gap-3">
          {card}
          <div className="card flex h-full min-h-0 flex-col gap-1.5 px-4! py-3!">
            <Label>Loaded</Label>
            <LoadedSpool />
            <div className="flex flex-col gap-1">
              <div className="flex justify-between text-[13px]"><span className="num font-bold">412 g left</span><span className="text-ink-3">of 1 kg</span></div>
              <Bar pct={41} h={8} />
            </div>
            <div className="mt-auto grid grid-cols-2 gap-2">
              <button className="btn h-[44px] gap-1.5! px-0! text-[15px]!"><ArrowUpFromLine size={17} /> Unload</button>
              <button className="btn h-[44px] gap-1.5! px-0! text-[15px]!"><Eject size={17} /> Eject</button>
            </div>
          </div>
        </div>
        <div className="card flex h-[58px] items-center gap-5 px-4! text-[14px] text-ink-2">
          <Label>Fans</Label>
          <span>Part <b className="text-ink-3">Off</b></span><span>Aux <b className="text-ink">40%</b></span><span>Exhaust <b className="text-ink">35%</b></span>
          <ChevronRight size={20} className="ml-auto text-ink-3" />
        </div>
      </div>
    </Frame>
  )
}

// ---- Home -------------------------------------------------------------------------------------------------------------------

/** The queue has prints and nothing runs: the next print takes the last print's place. */
function HomeNext() {
  const next = QUEUE[0]
  return (
    <HomeWith
      card={
        <div className="card flex h-full min-h-0 flex-col gap-2.5 px-4! py-3!">
          <div className="flex min-h-0 flex-1 gap-3.5">
            <Thumb src={next.thumb} size={108} />
            <div className="flex min-w-0 flex-1 flex-col">
              <div className="flex items-center">
                <Label>Next print</Label>
                <button className="-my-2 -mr-1 ml-auto flex h-[36px] items-center gap-0.5 text-[14px] font-semibold text-accent-ink">5 in queue <ChevronRight size={17} /></button>
              </div>
              <div className="truncate text-[20px] font-bold">{next.name}</div>
              <div className="num text-[14px] text-ink-2">{next.line}</div>
              <div className="mt-1.5 flex gap-4">{next.used.map((u) => <span key={u.slot} className="flex items-center gap-1.5 text-[14px] font-bold"><Spool color={u.color} size={24} />{u.slot}</span>)}</div>
            </div>
          </div>
          <button className="btn btn-primary h-[52px] text-[16px]!"><Play size={18} /> Plate is clear, start print</button>
        </div>
      }
    />
  )
}

/** Printing, with what follows under the temperatures. The strip opens the queue. */
function HomePrinting() {
  return (
    <Frame tab="home" sub="Printing · 47% · done at 17:03" progress={47}>
      <div className="grid h-full grid-cols-[1fr_232px] gap-3">
        <PrintCard />
        <div className="flex h-full min-h-0 flex-col gap-2.5 [&_.card]:min-h-0">
          <SparkRow h={NOZZLE} now={250} target={250} power={46} trend="Holding" vals={hold(250, 0.8)} />
          <SparkRow h={BED} now={60} target={60} power={22} trend="Holding" vals={hold(60, 0.3)} />
          <SparkRow h={CHAMBER} now={38} trend="+0.4°/min" vals={rise(34, 38)} />
          <button className="card flex h-[62px] flex-none items-center gap-2.5 px-2.5! py-0! text-left">
            <Thumb src={CLIP} size={42} />
            <span className="min-w-0 flex-1 leading-tight">
              <span className="block text-[12px] text-ink-3">Next · 4 in queue</span>
              <span className="block truncate text-[15px] font-bold">cable_clip</span>
            </span>
            <ChevronRight size={19} className="flex-none text-ink-3" />
          </button>
        </div>
      </div>
    </Frame>
  )
}

// ---- The question after a print -----------------------------------------------------------------------------------------------

function Plate({ next, footer, sub = 'Finished at 14:30', title = 'Is the build plate clear?', state = 'Finished' }: { next: ReactNode; footer: ReactNode; sub?: string; title?: string; state?: string }) {
  return (
    <Frame tab="home" sub={sub}>
      <div className="flex h-full flex-col gap-3">
        <div className="flex h-[48px] items-center gap-3 pl-1">
          <span className="flex-1 text-[24px] font-bold">{title}</span>
          <button className="btn h-[48px] px-5! text-[16px]!">Not now</button>
        </div>
        <div className="grid min-h-0 flex-1 grid-cols-[1fr_232px] gap-3">
          <div className="card flex flex-col gap-3 p-4!">{next}<div className="mt-auto">{footer}</div></div>
          <div className="card flex flex-col gap-2 p-4!">
            <Label>{state === 'Finished' ? 'Just finished' : state}</Label>
            <div className="grid min-h-0 flex-1 place-items-center rounded-xl bg-inset"><img src={PLANTER} alt="" className="h-[128px] w-[128px]" /></div>
            <div className="truncate text-[17px] font-bold">planter_ribbed</div>
            <button className="btn h-[56px] px-0! text-[16px]!"><RotateCcw size={18} /> Yes, print again</button>
          </div>
        </div>
      </div>
    </Frame>
  )
}

function NextTop({ job }: { job: Queued }) {
  return (
    <div className="flex gap-4">
      <Thumb src={job.thumb} size={112} />
      <div className="min-w-0 flex-1">
        <Label>Next print</Label>
        <div className="mt-1 truncate text-[21px] font-bold">{job.name}</div>
        <div className="num text-[15px] text-ink-2">{job.line}</div>
        <div className="num text-[15px] text-ink-3">Done at 19:18</div>
      </div>
    </div>
  )
}

const PlateAsk = ({ cancelled }: { cancelled?: boolean }) => (
  <Plate
    state={cancelled ? 'Cancelled' : 'Finished'}
    sub={cancelled ? 'Cancelled at 14:21' : undefined}
    next={<><NextTop job={QUEUE[0]} /><div className="grid gap-2 rounded-xl bg-inset p-3">{QUEUE[0].used.map((u) => <Slot key={u.slot} used={u} size={28} />)}</div></>}
    footer={<button className="btn btn-primary h-[56px] w-full text-[17px]!"><Play size={20} /> Yes, start next print</button>}
  />
)

/** The next print's filament is gone. A slot is chosen here, or the next print that's ready goes first. */
const PlateMissing = () => (
  <Plate
    next={
      <>
        <NextTop job={QUEUE[0]} />
        <div className="grid gap-2 rounded-xl bg-inset p-3">
          <Slot used={WHITE} size={28} />
          <div className="flex items-center gap-2">
            <TriangleAlert size={20} className="mx-1 flex-none text-warn" />
            <span className="min-w-0 flex-1 text-[14px] font-semibold text-warn">1C is empty. Needs Polymaker PETG.</span>
            <button className="btn h-[44px] px-3! text-[15px]!">Choose slot</button>
          </div>
        </div>
      </>
    }
    footer={<button className="btn btn-primary h-[56px] w-full text-[16px]!"><SkipForward size={19} /> Yes, start cable_clip instead</button>}
  />
)

/** The spool may end before the print does. It still starts, and a backup slot takes over at the runout. */
const PlateShort = ({ backup }: { backup?: boolean }) => (
  <Plate
    next={
      <>
        <NextTop job={QUEUE[0]} />
        <div className="grid gap-2 rounded-xl bg-inset p-3">
          <Slot used={WHITE} size={28} />
          <div className="flex items-center gap-2">
            <Spool color={ORANGE.color} size={28} />
            <span className="min-w-0 flex-1 text-[14px] leading-tight">
              <b>1C</b> <span className="text-ink-2">Polymaker PETG</span>
              <span className={`block font-semibold ${backup ? 'text-ink-2' : 'text-warn'}`}>{backup ? '1D takes over if it runs out' : 'May run out. 58 g left, needs 77 g'}</span>
            </span>
            <button className="btn h-[44px] px-3! text-[15px]!">{backup ? 'Change' : 'Choose backup'}</button>
          </div>
        </div>
      </>
    }
    footer={<button className="btn btn-primary h-[56px] w-full text-[17px]!"><Play size={20} /> Yes, start next print</button>}
  />
)

const Backup = () => (
  <Frame tab="home" title={<Back>Backup for 1C</Back>}>
    <div className="flex h-full flex-col gap-3">
      <div className="px-1 text-[16px] text-ink-2">1C has 58 g of Polymaker PETG left, and headphone_stand needs 77 g.</div>
      <div className="card flex flex-col p-0!">
        {[{ slot: '1D', name: 'Polymaker PETG', color: '#f2803a', left: '1 kg left' }, { slot: '2A', name: 'Elegoo PETG', color: '#3d7bd9', left: '640 g left' }].map((u, i) => (
          <div key={u.slot} className={`flex h-[72px] items-center gap-3 px-4 ${i ? 'border-t border-line' : ''}`}>
            <Spool color={u.color} size={42} />
            <div className="min-w-0 flex-1"><div className="text-[17px] font-bold">{u.slot} <span className="font-medium text-ink-2">{u.name}</span></div><div className="num text-[14px] text-ink-3">{u.left}</div></div>
            <button className={`btn h-[48px] px-5! text-[16px]! ${i ? '' : 'btn-primary'}`}>Use as backup</button>
          </div>
        ))}
      </div>
      <div className="px-1 text-[15px] text-ink-3">Put a PETG spool in an empty slot and it shows here.</div>
    </div>
  </Frame>
)

/** The plate is confirmed while the finished print's video is still being made. */
const PlateVideo = () => (
  <Frame tab="home" sub="Finishing the timelapse">
    <div className="grid h-full place-items-center">
      <div className="card flex w-[520px] flex-col gap-4 p-5!">
        <div className="flex items-center gap-4">
          <Thumb src={STAND} size={88} />
          <div className="min-w-0"><Label>Next print</Label><div className="truncate text-[21px] font-bold">headphone_stand</div><div className="text-[15px] text-ink-2">Starts when the timelapse video is done</div></div>
        </div>
        <div className="flex items-center gap-3"><div className="flex-1"><Bar pct={64} h={10} /></div><span className="num text-[16px] font-bold">64%</span></div>
        <div className="grid grid-cols-[130px_1fr] gap-3">
          <button className="btn h-[56px] text-[16px]!">Cancel</button>
          <button className="btn h-[56px] text-[16px]!"><Play size={19} /> Start without the video</button>
        </div>
      </div>
    </div>
  </Frame>
)

// ---- The queue ------------------------------------------------------------------------------------------------------------------

function QueueFrame({ children }: { children: ReactNode }) {
  const options = (['files', 'folders', 'queue', 'share'] as const).map((value) => ({ value, label: value[0].toUpperCase() + value.slice(1) }))
  return <Frame tab="files" title={<Segments<(typeof options)[number]['value']> value="queue" options={options} />}>{children}</Frame>
}

function Row({ job, n, first }: { job: Queued; n: number; first?: boolean }) {
  return (
    <div className={`flex h-[64px] flex-none items-center gap-3 px-3 ${first ? '' : 'border-t border-line'}`}>
      <span className="num w-[14px] text-center text-[16px] font-bold text-ink-3">{n}</span>
      <Thumb src={job.thumb} size={50} />
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline gap-2"><span className="truncate text-[16px] font-bold">{job.name}</span><Copies n={job.copies} /></div>
        <div className="num truncate text-[13px] text-ink-2">{job.line}{job.warn && <span className="text-warn"> · {job.warn}</span>}</div>
      </div>
      <div className="flex gap-2.5">{job.used.map((u) => <span key={u.slot} className="flex items-center gap-1 text-[14px] font-bold"><Spool color={u.color} size={26} />{u.slot}</span>)}</div>
      <ChevronRight size={20} className="text-ink-3" />
    </div>
  )
}

const Queue = () => (
  <QueueFrame>
    <div className="flex h-full flex-col gap-2.5 overflow-hidden">
      <div className="flex items-center px-1"><span className="num ml-auto text-[14px] text-ink-2">5 prints · 7 h 52 m</span></div>
      <div className="card flex flex-none flex-col p-0!">{QUEUE.map((j, i) => <Row key={j.name} job={j} n={i + 1} first={!i} />)}</div>
    </div>
  </QueueFrame>
)

function Step({ children }: { children: ReactNode }) {
  return <button className="btn h-[48px] w-[52px] p-0!">{children}</button>
}

const Item = () => (
  <Frame tab="files" title={<Back>cable_clip</Back>}>
    <div className="grid h-full grid-cols-[220px_1fr] gap-3">
      <div className="card flex flex-col gap-3 p-3!">
        <div className="grid h-[150px] place-items-center rounded-xl bg-inset"><img src={CLIP} alt="" className="h-[136px] w-[136px]" /></div>
        <div className="grid grid-cols-2 gap-x-2 gap-y-1.5"><Stat k="Time" v="38 min" /><Stat k="Filament" v="14 g" /></div>
        <button className="btn btn-danger mt-auto h-[52px] text-[16px]!"><Trash2 size={18} /> Remove</button>
      </div>
      <div className="flex flex-col gap-3">
        <div className="card flex flex-col p-0!">
          <div className="flex h-[68px] items-center gap-2 px-3"><span className="flex-1 text-[16px] font-bold">Place in queue</span><Step><ArrowUp size={20} /></Step><span className="num grid h-[48px] w-[84px] place-items-center rounded-xl bg-inset text-[17px] font-bold">2 of 3</span><Step><ArrowDown size={20} /></Step></div>
          <div className="flex h-[68px] items-center gap-2 border-t border-line px-3"><span className="flex-1 text-[16px] font-bold">Copies</span><Step><Minus size={20} /></Step><span className="num grid h-[48px] w-[84px] place-items-center rounded-xl bg-inset text-[17px] font-bold">3</span><Step><Plus size={20} /></Step></div>
        </div>
        <div className="card flex flex-col gap-2.5 p-3!"><ToolRow tool="T0 · PLA" color="#2b2f36" slots={[BLACK, WHITE]} on="1A" /></div>
        <div className="flex items-start gap-2.5 rounded-xl bg-warn-tint px-3 py-2.5 text-[14px]"><TriangleAlert size={18} className="mt-0.5 flex-none text-warn" /><span>3 copies need 42 g. 1A has 31 g left, enough for 2.</span></div>
      </div>
    </div>
  </Frame>
)

// ---- Adding ------------------------------------------------------------------------------------------------------------------------

function ToolRow({ tool, color, slots, on }: { tool: string; color: string; slots: Used[]; on: string }) {
  return (
    <div className="flex items-center gap-2">
      <span className="flex w-[92px] flex-none items-center gap-1.5 text-[14px] font-semibold whitespace-nowrap"><span className="inline-block h-[12px] w-[12px] rounded-full shadow-[inset_0_0_0_1px_var(--line-strong)]" style={{ background: color }} />{tool}</span>
      {slots.map((s) => (
        <button key={s.slot} className={`btn h-[52px] min-w-0 flex-1 justify-start! gap-2! px-2.5! ${s.slot === on ? 'tool-on' : ''}`}>
          <Spool color={s.color} size={30} />
          <span className="flex min-w-0 flex-col items-start leading-tight"><span className="text-[15px] font-bold">{s.slot}</span><span className="max-w-full truncate text-[12px] text-ink-2">{s.name}</span></span>
        </button>
      ))}
      {slots.length < 2 && <span className="flex-1" />}
    </div>
  )
}

/** Print setup while a print runs. */
const Add = () => (
  <Frame tab="files" title={<Back>wall_hook</Back>} progress={47}>
    <div className="grid h-full grid-cols-[220px_1fr] gap-3">
      <div className="card flex flex-col gap-2 p-3!">
        <div className="grid h-[150px] place-items-center rounded-xl bg-inset"><img src={HOOK} alt="" className="h-[136px] w-[136px]" /></div>
        <div className="grid grid-cols-2 gap-x-2 gap-y-1.5"><Stat k="Time" v="1 h 12 m" /><Stat k="Filament" v="41 g" /><Stat k="Layer" v="0.20 mm" /><Stat k="Slicer" v="Orca" /></div>
        <button className="btn btn-primary mt-auto h-[56px] text-[17px]!"><ListPlus size={20} /> Add to queue</button>
      </div>
      <div className="flex min-w-0 flex-col gap-3">
        <div className="card flex flex-col gap-2.5 p-3!"><ToolRow tool="T0 · PETG" color="#f2803a" slots={[ORANGE]} on="1C" /></div>
        <div className="flex items-start gap-2.5 rounded-xl bg-warn-tint px-3 py-2.5 text-[14px]"><TriangleAlert size={18} className="mt-0.5 flex-none text-warn" /><span>1C has 96 g left. This print and the ones before it need 118 g.</span></div>
        <div className="card flex flex-col p-0!">
          <div className="flex h-[60px] items-center border-line px-3"><span className="flex-1 text-[16px] font-bold">Bed mesh</span><button className="btn h-[46px] px-4! text-[15px]!">Measure the print’s area</button></div>
          <div className="flex h-[60px] items-center border-t border-line px-3"><span className="flex-1 text-[16px] font-bold">Polar cooler</span><Toggle on={false} /></div>
        </div>
      </div>
    </div>
  </Frame>
)

export const PRINT_QUEUE: Record<string, () => ReactNode> = {
  'queue-home': HomeNext,
  'queue-home-printing': HomePrinting,
  'queue-plate': () => <PlateAsk />,
  'queue-plate-cancelled': () => <PlateAsk cancelled />,
  'queue-plate-missing': PlateMissing,
  'queue-plate-short': () => <PlateShort />,
  'queue-plate-backup': () => <PlateShort backup />,
  'queue-backup': Backup,
  'queue-plate-video': PlateVideo,
  queue: Queue,
  'queue-item': Item,
  'queue-add': Add,
}
