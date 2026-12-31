// A Box flow played back from its record: the scene at one moment, the timeline, and the moves to step through. It asks
// the printer nothing and moves nothing on it.
import { useEffect, useMemo, useState } from 'react'
import { Pause, Play, SkipBack, SkipForward } from 'lucide-react'
import { Notice, Segmented } from '../../ui'
import { fmtClock } from '../../../lib/format'
import { t } from '../../../i18n'
import '../../gcode-preview/preview.css'
import { FlowScene } from './FlowScene'
import { mm, moveLabel, seconds, speedLabel, stepLabel } from './labels'
import type { FlowRecord } from './record'
import { momentOf, replayOf, stepFrom, type Stop } from './replay'

/** The timeline's step in seconds, which can leave its last place this much short of the end. */
const STEP = 0.05
const SPEEDS = ['1', '2', '5', '10'] as const

/** `at` is the moment it opens on. */
export function FlowReplay({ flow, at }: { flow: FlowRecord; at?: number }) {
  const replay = useMemo(() => replayOf(flow), [flow])
  // Heating comes first and nothing moves in it, so the replay opens on the first move.
  const opens = Math.max(0, Math.min(flow.duration, (replay.stops[0]?.t ?? 0) - 0.5))
  const [time, setTime] = useState(at ?? opens)
  const [playing, setPlaying] = useState(false)
  const [speed, setSpeed] = useState<(typeof SPEEDS)[number]>('2')
  const ended = time > flow.duration - STEP

  useEffect(() => {
    if (!playing) return
    let before = performance.now()
    let frame = requestAnimationFrame(function draw(now) {
      const passed = ((now - before) / 1000) * Number(speed)
      before = now
      setTime((was) => Math.min(flow.duration, was + passed))
      frame = requestAnimationFrame(draw)
    })
    return () => cancelAnimationFrame(frame)
  }, [playing, speed, flow.duration])
  if (playing && ended) setPlaying(false)

  const go = (to: number) => {
    setPlaying(false)
    setTime(to)
  }
  const toggle = () => {
    if (ended) setTime(opens)
    setPlaying(ended || !playing)
  }

  const moment = momentOf(replay, time)
  const stop = moment.stop == null ? null : replay.stops[moment.stop]
  const running = stop != null && time < stop.end
  const now = [moment.step && stepLabel(moment.step), running && moveLabel(stop.name)].filter(Boolean).join(' · ')
  const failed = flow.error && moment.mark?.name === 'failed'

  return (
    <div className="grid grid-cols-1 gap-3">
      <FlowScene replay={replay} moment={moment} />
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5">
        {now && <span className="text-[15px] font-semibold">{now}</span>}
        <span className="num text-[12.5px] text-ink-3">{running ? [t('flows.replay.move_line', { mm: mm(stop.moved), seconds: seconds(stop.end - stop.t) }), speedLabel(stop)].filter(Boolean).join(' · ') : t('flows.replay.waiting')}</span>
      </div>
      <Timeline flow={flow} stops={replay.stops} time={time} onTime={go} />
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className="pm" aria-label={t('flows.replay.back')} title={t('flows.replay.back')} disabled={time <= 0} onClick={() => go(stepFrom(replay, time, -1))}>
          <SkipBack size={15} />
        </button>
        <button type="button" className="btn btn-primary w-28" onClick={toggle}>
          {playing ? <Pause size={15} /> : <Play size={15} />} {playing ? t('flows.replay.pause') : t('flows.replay.play')}
        </button>
        <button type="button" className="pm" aria-label={t('flows.replay.forward')} title={t('flows.replay.forward')} disabled={ended} onClick={() => go(stepFrom(replay, time, 1))}>
          <SkipForward size={15} />
        </button>
        <span className="num text-[12.5px] text-ink-2">
          {fmtClock(time)} / {fmtClock(flow.duration)}
        </span>
        <span className="ml-auto">
          {/* i18n-ignore */}
          <Segmented value={speed} label={t('flows.replay.speed')} options={SPEEDS.map((value) => ({ value, label: `${value}×` }))} onChange={setSpeed} />
        </span>
      </div>
      {failed && (
        <Notice tone="bad">
          {flow.error!.message} {flow.error!.code && <span className="num text-ink-3">{flow.error!.code}</span>}
        </Notice>
      )}
      <Moves stops={replay.stops} current={moment.stop} onStop={(s) => go(s.end)} />
    </div>
  )
}

/** The flow's steps by their length, its moves under them, and what went wrong, over a slider. */
function Timeline({ flow, stops, time, onTime }: { flow: FlowRecord; stops: Stop[]; time: number; onTime: (t: number) => void }) {
  const total = Math.max(flow.duration, 0.1)
  const share = (t: number) => `${Math.min(100, (t / total) * 100)}%`
  // The slicer purges after a change's last step.
  const steps = [...flow.steps.map((s) => ({ t: s.t, d: s.d, label: stepLabel(s.name) })), ...stops.filter((s) => s.name === 'purge').map((s) => ({ t: s.t, d: s.end - s.t, label: moveLabel('purge') }))]
  const marks = flow.marks.filter((m) => m.name === 'failed' || m.name === 'recovery' || m.name === 'retry')
  return (
    <div className="relative grid gap-1 pt-3">
      {marks.map((m, i) => (
        <span key={i} aria-hidden title={t(m.name === 'failed' ? 'flows.replay.marks.failed' : m.name === 'retry' ? 'flows.replay.marks.retry' : 'flows.replay.marks.recovery')} className="absolute top-0 h-[52px] w-0.5 -translate-x-1/2" style={{ left: share(m.t), background: m.name === 'failed' ? 'var(--crimson)' : 'var(--orange)' }}>
          <span className="absolute -top-0.5 left-1/2 h-2.5 w-2.5 -translate-x-1/2 rotate-45 rounded-[2px]" style={{ background: 'inherit' }} />
        </span>
      ))}
      <div className="relative h-6" aria-hidden>
        {steps.map((s, i) => (
          <div key={i} className="absolute inset-y-0 flex flex-wrap overflow-hidden rounded-md bg-inset px-1.5 text-[11.5px] leading-6 font-semibold whitespace-nowrap text-ink-2" style={{ left: share(s.t), width: `calc(${share(s.d)} - 2px)`, boxShadow: 'inset 0 0 0 1px var(--line)' }}>
            {/* A label too long for its step wraps under this, out of sight. */}
            <span className="h-6 w-px" />
            <span>{s.label}</span>
          </div>
        ))}
      </div>
      <div className="relative h-2.5" aria-hidden>
        {stops.map((s, i) => (
          <div key={i} className="absolute inset-y-0 rounded-sm" style={{ left: share(s.t), width: `max(2px, calc(${share(s.end - s.t)} - 1px))`, background: s.by === 'slot' ? 'var(--accent)' : 'var(--series-1)', opacity: time >= s.t ? 1 : 0.45 }} />
        ))}
      </div>
      <input type="range" className="gp-range w-full" style={{ ['--pct' as string]: share(time) }} min={0} max={total} step={STEP} value={time} aria-label={t('flows.replay.time')} aria-valuetext={fmtClock(time)} onChange={(e) => onTime(Number(e.target.value))} />
    </div>
  )
}

function Moves({ stops, current, onStop }: { stops: Stop[]; current: number | null; onStop: (s: Stop) => void }) {
  if (!stops.length) return null
  return (
    <div>
      <div className="section-label mb-1.5">{t('flows.replay.moves')}</div>
      <div className="grid grid-cols-1 gap-px">
        {stops.map((s, i) => (
          <button key={i} type="button" onClick={() => onStop(s)} aria-current={i === current ? 'step' : undefined} className={`grid grid-cols-[2.6rem_minmax(0,1fr)_auto] items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[13px] hover:bg-hover ${i === current ? 'bg-accent-tint' : ''}`}>
            <span className="num text-ink-3">{fmtClock(s.t)}</span>
            <span className="flex min-w-0 items-center gap-2 font-semibold">
              <span className="h-2.5 w-2.5 flex-none rounded-sm" style={{ background: s.by === 'slot' ? 'var(--accent)' : 'var(--series-1)' }} />
              <span>{moveLabel(s.name)}</span>
            </span>
            <span className="num flex flex-col items-end text-ink-2 sm:flex-row">
              <span>{t('flows.replay.move_line', { mm: mm(s.moved), seconds: seconds(s.end - s.t) })}</span>
              <span className="text-ink-3 sm:w-28 sm:text-right sm:text-ink-2">{speedLabel(s)}</span>
            </span>
          </button>
        ))}
      </div>
    </div>
  )
}
