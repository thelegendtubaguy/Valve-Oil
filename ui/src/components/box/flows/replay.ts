// What a Box flow's replay shows at any moment, worked out from its record alone, without drawing.
//
// Distances are along the filament's path from the Box to the nozzle, in mm from the hub, so a parked slot's end is
// negative. A record has how far each move went, not where the filament was, so its ends are placed by what the sensors
// saw: a move that ends on the hub's or the toolhead's sensor ends there. A slot that slips counts more millimetres
// than its filament moved, so an end never passes a sensor that hasn't seen it.
import type { FlowMark, FlowMove, FlowRecord } from './record'

export const EXTERNAL = 16
/** From the toolhead's sensor to the nozzle's tip, about. Nothing measures it, so the scene draws no scale there. */
export const TOOLHEAD_MM = 90
/** The cutter, where nothing measured how far the cut end was from the sensor. */
const CUTTER_MM = 40
/** How far short of a sensor that hasn't seen it an end stays. */
const SHORT = 8
/** Behind the hub where a record doesn't say. */
const PARKED = 260

export type MoveName = 'to_hub' | 'fast_push' | 'approach' | 'retry_push' | 'feed' | 'purge' | 'cut' | 'pull_out' | 'back_to_hub' | 'park' | 'read_tag' | 'eject' | 'push' | 'pull'

/**
 * One or more moves the replay steps over at once. `speed` is in mm/s: the one the Box ran the move at, or the average of
 * the extruder's, which run at several and don't say which.
 */
export type Stop = { name: MoveName; t: number; end: number; moved: number; speed: number | null; average: boolean; by: FlowMove['by']; slot: number | null; sensor: string | null; hit: boolean; step: string | null }

type Frame = { t: number; at: number }
type Track = { slot: number; frames: Frame[] }

export type Replay = {
  flow: FlowRecord
  /** From the hub to the toolhead's sensor, and whether this flow measured it. */
  tube: number
  measured: boolean
  /** From the slot's end of the path to the hub. */
  behind: number
  /** From the toolhead's sensor to where the cutter cuts. */
  cutter: number
  tracks: Track[]
  stops: Stop[]
}

/** What the replay shows at a time. */
export type Moment = {
  /** Each slot's filament's end, in mm from the hub, and whether it's only known to be short of the toolhead's sensor. */
  ends: { slot: number; at: number; short: boolean }[]
  sensors: { hub: boolean | null; toolhead: boolean | null; buffer: boolean | null; inlets: Record<number, boolean> }
  step: string | null
  move: FlowMove | null
  /** The move or moves running, or else the last that ended. */
  stop: number | null
  /** What happened last, such as a recovery or the failure. */
  mark: FlowMark | null
}

const last = <T extends { t: number }>(list: T[], t: number): T | null => list.findLast((x) => x.t <= t) ?? null
const sensorAt = (flow: FlowRecord, name: string, t: number, slot: number | null = null) => last(flow.sensors.filter((s) => s.name === name && s.slot === slot), t)?.on ?? null

/** The slot whose filament is in the toolhead or the tube as the flow starts. */
function loadedFirst(flow: FlowRecord): number | null {
  if (flow.from != null) return flow.from
  const inside = sensorAt(flow, 'toolhead', 0) || sensorAt(flow, 'hub', 0)
  const unloads = flow.kind === 'unload' || (flow.kind === 'eject' && inside)
  return unloads || flow.slot === EXTERNAL ? flow.slot : null
}

const sum = (moves: FlowMove[]) => moves.reduce((total, m) => total + m.moved, 0)

/** From the hub to the toolhead's sensor as this flow's moves counted it, or null when none ran the whole way. */
function tubeOf(flow: FlowRecord): number | null {
  const pushed = flow.marks.findLast((m) => m.name === 'measured' && m.what === 'push')?.mm
  if (typeof pushed === 'number') return pushed
  const cleared = flow.moves.findIndex((m) => m.sensor === 'toolhead' && m.hit && m.moved < 0)
  const back = flow.moves.findIndex((m, i) => i > cleared && m.sensor === 'hub' && m.hit && m.moved < 0)
  if (cleared >= 0 && back >= 0) return -sum(flow.moves.slice(cleared + 1, back + 1))
  return null
}

export function replayOf(flow: FlowRecord): Replay {
  const own = tubeOf(flow)
  // The push ends 25 mm short of a tube it was measured on, so a flow that never got through draws one that long.
  const tube = Math.max(100, own ?? (flow.lengths.fast_length ?? 950) + 25)
  const pulled = flow.marks.findLast((m) => m.name === 'measured' && m.what === 'pull')?.mm
  const cutter = Math.min(TOOLHEAD_MM - 15, typeof pulled === 'number' && pulled > 15 ? pulled : CUTTER_MM)
  const parked = flow.lengths.park_length ?? PARKED
  const toHub = flow.moves.filter((m) => m.by === 'slot' && ((m.sensor === 'hub' && m.moved > 0) || m.sensor === 'inlet' || m.sensor === 'tag')).map((m) => Math.abs(m.moved))
  const behind = Math.max(parked * 1.2, ...toHub)
  const nozzle = tube + TOOLHEAD_MM

  const tracks = new Map<number, Frame[]>()
  const track = (slot: number) => {
    let frames = tracks.get(slot)
    if (!frames) {
      const first = flow.moves.find((m) => m.slot === slot && m.by === 'slot')
      const run = first && first.sensor === 'hub' && first.hit && first.moved > 0 ? first.moved : parked
      const inside = slot === loadedFirst(flow)
      const at = !inside ? -run : sensorAt(flow, 'toolhead', 0) ? nozzle : slot === EXTERNAL ? tube - SHORT : tube / 2
      tracks.set(slot, (frames = [{ t: 0, at }]))
    }
    return frames
  }
  let held = loadedFirst(flow)
  for (const slot of [flow.from, flow.slot]) if (slot != null) track(slot)

  // Moves and cuts in the order they happened.
  const cuts = flow.marks.filter((m) => m.name === 'cut')
  const events = [...flow.moves.map((move) => ({ t: move.t, move, cut: null })), ...cuts.map((cut) => ({ t: cut.t + (typeof cut.d === 'number' ? cut.d : 0), move: null, cut }))].sort((a, b) => a.t - b.t)
  for (const { t, move, cut } of events) {
    const slot = move?.slot ?? held
    if (slot == null) continue
    const frames = track(slot)
    const from = frames[frames.length - 1].at
    if (cut) {
      // What the cutter leaves in the nozzle isn't the slot's filament any more.
      frames.push({ t, at: from }, { t, at: Math.min(from, tube + cutter) })
      continue
    }
    const end = move.t + move.d
    // The extruder's own pull in a cut is the piece in the nozzle.
    const cutting = cuts.some((c) => Math.abs(c.t - move.t) < 0.05)
    let at = cutting ? from : from + move.moved
    const reaches = move.moved > 0
    if (move.hit && move.sensor === 'hub') at = 0
    else if (move.hit && move.sensor === 'toolhead') at = tube
    else if (move.hit && move.sensor === 'inlet') at = reaches ? -behind : -behind - SHORT
    else if (slot !== EXTERNAL || from >= tube) {
      if (reaches && from < tube && !sensorAt(flow, 'toolhead', end + 0.05)) at = Math.min(at, tube - SHORT)
      if (!reaches && from <= 0) at = Math.max(at, -behind)
    }
    at = Math.min(at, nozzle)
    if (move.t > frames[frames.length - 1].t) frames.push({ t: move.t, at: from })
    frames.push({ t: Math.max(end, move.t), at })
    if (reaches && at >= tube) held = slot
    if (!reaches && at < tube && held === slot) held = at > 0 ? slot : null
  }
  return { flow, tube, measured: own != null, behind, cutter, tracks: [...tracks].map(([slot, frames]) => ({ slot, frames })), stops: stopsOf(flow) }
}

function nameOf(flow: FlowRecord, move: FlowMove, pushed: number): MoveName {
  if (flow.marks.some((m) => m.name === 'cut' && Math.abs(m.t - move.t) < 0.05)) return 'cut'
  if (flow.marks.some((m) => m.name === 'purge' && Math.abs(m.t - move.t) < 0.05)) return 'purge'
  if (move.moved < 0) {
    if (move.sensor === 'inlet') return 'eject'
    if (move.sensor === 'tag') return 'read_tag'
    if (move.sensor === 'toolhead') return 'pull_out'
    if (move.sensor === 'hub') return 'back_to_hub'
    return move.by === 'slot' ? 'park' : 'pull'
  }
  if (move.sensor === 'hub') return 'to_hub'
  if (move.sensor === 'toolhead') return pushed === 0 ? 'fast_push' : pushed === 1 ? 'approach' : 'retry_push'
  // A tag read goes further back than the slot parks, and comes forward to it.
  if (move.by === 'slot') return flow.kind === 'hub' ? 'park' : 'push'
  return 'feed'
}

/** A move too short to reach the speed it was set to got to twice its average at most, as it sped up the whole way. */
function speedOf(moved: number, seconds: number, set: number | null): Pick<Stop, 'speed' | 'average'> {
  const average = seconds > 0 ? Math.abs(moved) / seconds : null
  if (set == null || set <= 0) return { speed: average, average: true }
  return { speed: average == null ? set : Math.min(set, 2 * average), average: false }
}

/** The moves to step through. A run of the extruder's short ones, as when it fills the nozzle or wipes, is one. */
function stopsOf(flow: FlowRecord): Stop[] {
  const stops: Stop[] = []
  let pushed = 0
  // How long the stop's moves ran, without the waits between them.
  let ran = 0
  for (const move of flow.moves) {
    const name = nameOf(flow, move, pushed)
    if (name === 'to_hub') pushed = 0
    else if (move.sensor === 'toolhead' && move.moved > 0) pushed++
    const step = last(flow.steps, move.t + 0.001)?.name ?? null
    const before = stops.at(-1)
    if (before && name === 'feed' && before.name === 'feed' && before.step === step && before.slot === move.slot) {
      before.end = move.t + move.d
      before.moved += move.moved
      ran += move.d
      Object.assign(before, speedOf(before.moved, ran, null))
      continue
    }
    ran = move.d
    stops.push({ name, t: move.t, end: move.t + move.d, moved: move.moved, ...speedOf(move.moved, ran, move.speed), by: move.by, slot: move.slot, sensor: move.sensor, hit: move.hit, step })
  }
  return stops
}

function endAt(frames: Frame[], t: number): number {
  const next = frames.findIndex((f) => f.t > t)
  if (next < 0) return frames[frames.length - 1].at
  if (next === 0) return frames[0].at
  const [a, b] = [frames[next - 1], frames[next]]
  return a.at + ((b.at - a.at) * (t - a.t)) / (b.t - a.t)
}

export function momentOf(replay: Replay, t: number): Moment {
  const { flow, stops } = replay
  const move = last(flow.moves, t)
  const inlets: Record<number, boolean> = {}
  for (const s of flow.sensors) if (s.name === 'inlet' && s.slot != null && s.t <= t) inlets[s.slot] = s.on
  const stop = stops.findLastIndex((s) => s.t <= t)
  return {
    ends: replay.tracks.map(({ slot, frames }) => {
      const at = endAt(frames, t)
      return { slot, at, short: slot !== EXTERNAL && at > replay.tube - SHORT - 0.01 && at < replay.tube && !replay.measured }
    }),
    sensors: { hub: sensorAt(flow, 'hub', t), toolhead: sensorAt(flow, 'toolhead', t), buffer: sensorAt(flow, 'buffer', t), inlets },
    step: flow.steps.findLast((s) => s.t <= t && t <= s.t + s.d + 0.05)?.name ?? null,
    move: move && t < move.t + move.d ? move : null,
    stop: stop < 0 ? null : stop,
    mark: last(flow.marks.filter((m) => ['failed', 'recovery', 'retry', 'load_cell'].includes(m.name)), t),
  }
}

/** Where stepping forward (`by` 1) or back (-1) from `t` goes: the end of a move, a failure, or either end of the flow. */
export function stepFrom(replay: Replay, t: number, by: 1 | -1): number {
  const { flow, stops } = replay
  const times = [0, ...stops.map((s) => s.end), ...flow.marks.filter((m) => m.name === 'failed').map((m) => m.t), flow.duration]
    .map((x) => Math.min(x, flow.duration))
    .sort((a, b) => a - b)
  return by > 0 ? (times.find((x) => x > t + 0.001) ?? flow.duration) : (times.findLast((x) => x < t - 0.001) ?? 0)
}
