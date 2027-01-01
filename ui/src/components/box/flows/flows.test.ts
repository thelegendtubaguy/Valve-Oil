// The records are the ones the printer's own recorder made in the flow tests
// (installer/tests/gcode_flow/test_box_flow_record.py), on a tube of 1008 mm but for the change.
import { describe, expect, it } from 'vitest'
import fixtures from './fixtures/flows.json'
import { slotsLabel } from './labels'
import { flowFileName, parseFlow, parseFlowFile, type FlowRecord } from './record'
import { momentOf, replayOf, stepFrom, TOOLHEAD_MM } from './replay'

const flow = (name: keyof typeof fixtures): FlowRecord => {
  const parsed = parseFlow(fixtures[name])
  if (typeof parsed === 'string') throw new Error(parsed)
  return parsed
}
const replay = (name: keyof typeof fixtures) => replayOf(flow(name))
const end = (r: ReturnType<typeof replayOf>, t: number, slot: number) => Math.round(momentOf(r, t).ends.find((e) => e.slot === slot)!.at)

describe('a load', () => {
  const r = replay('load')
  const [toHub, fast, approach] = r.stops

  it('moves the end to each sensor that saw it', () => {
    expect([r.tube, r.measured]).toEqual([1006.9, true])
    expect(end(r, 0, 0)).toBeLessThan(-900)
    expect(end(r, toHub.end, 0)).toBe(0)
    expect(end(r, (fast.t + fast.end) / 2, 0)).toBe(475)
    expect(end(r, fast.end, 0)).toBe(950)
    expect(end(r, approach.end, 0)).toBe(1007)
    expect(end(r, r.flow.duration, 0)).toBe(Math.round(1006.9 + TOOLHEAD_MM))
  })

  it('names what it steps through, the extruder as one', () => {
    expect(r.stops.map((s) => s.name)).toEqual(['to_hub', 'fast_push', 'approach', 'feed', 'feed'])
    expect(r.stops.map((s) => s.step)).toEqual(['BOX_LOAD', 'BOX_LOAD', 'BOX_LOAD', 'BOX_LOAD', 'BOX_WIPE'])
    expect(Math.round(r.stops[3].moved)).toBe(115)
  })

  it('has each sensor as it read', () => {
    expect(momentOf(r, 0).sensors).toMatchObject({ hub: false, toolhead: false })
    expect(momentOf(r, fast.t + 1).sensors).toMatchObject({ hub: true, toolhead: false })
    expect(momentOf(r, approach.end + 0.5).sensors).toMatchObject({ hub: true, toolhead: true })
    expect(momentOf(r, fast.t + 1)).toMatchObject({ step: 'BOX_LOAD', stop: 1, move: { sensor: 'toolhead' } })
  })

  it('steps to the end of each move and to both ends', () => {
    const seen = [0]
    while (seen.at(-1)! < r.flow.duration) seen.push(stepFrom(r, seen.at(-1)!, 1))
    expect(seen).toEqual([...new Set([0, ...r.stops.map((s) => s.end), r.flow.duration])])
    const back = [r.flow.duration]
    while (back.at(-1)! > 0) back.push(stepFrom(r, back.at(-1)!, -1))
    expect(back.reverse()).toEqual(seen)
  })
})

it('an unload is cut, clears both sensors, and parks behind the hub', () => {
  const r = replay('unload')
  expect(r.stops.map((s) => s.name)).toEqual(['cut', 'pull_out', 'back_to_hub', 'park'])
  expect(end(r, 0, 0)).toBe(Math.round(r.tube + TOOLHEAD_MM))
  expect(end(r, r.stops[0].end + 0.01, 0)).toBe(Math.round(r.tube + 36.6))
  expect(r.stops.slice(1).map((s) => end(r, s.end, 0))).toEqual([Math.round(r.tube), 0, -260])
})

it('a tag read goes back past the parking place and comes forward to it', () => {
  const move = (t: number, moved: number, sensor: string | null) => ({ by: 'slot', slot: 1, t, d: 5, moved, sensor, hit: sensor != null })
  const parsed = parseFlow({ v: 1, id: 'hub', kind: 'hub', slot: 1, start: 0, duration: 30, result: 'done', lengths: { park_length: 260 }, steps: [], sensors: [], marks: [], moves: [move(0, 260, 'hub'), move(6, -700, 'tag'), move(12, 440, null)] })
  if (typeof parsed === 'string') throw new Error(parsed)
  const r = replayOf(parsed)
  expect(r.stops.map((s) => s.name)).toEqual(['to_hub', 'read_tag', 'park'])
  expect(r.stops.map((s) => end(r, s.end, 1))).toEqual([0, -700, -260])
})

it('a filament change draws both slots, one after the other', () => {
  const r = replay('change')
  expect(r.stops.map((s) => s.name)).toEqual(['cut', 'pull_out', 'back_to_hub', 'park', 'to_hub', 'fast_push', 'feed', 'purge'])
  const parked = r.stops[3].end
  expect([end(r, 0, 0), end(r, parked, 0), end(r, parked, 1) < 0]).toEqual([Math.round(r.tube + TOOLHEAD_MM), -260, true])
  // The slicer's purge comes after the last step.
  expect(momentOf(r, 60)).toMatchObject({ step: null, stop: 7 })
  expect([end(r, r.flow.duration, 0), end(r, r.flow.duration, 1)]).toEqual([-260, Math.round(r.tube + TOOLHEAD_MM)])
})

it('a load that failed never passes the sensor that saw nothing, and says where it failed', () => {
  const r = replay('failed')
  expect(r.measured).toBe(false)
  expect(r.stops.map((s) => s.name)).toContain('retry_push')
  for (let t = 0; t <= r.flow.duration; t += 0.5) expect(end(r, t, 1)).toBeLessThan(r.tube)
  // Its own count is past the tube by then, so no distance is given.
  expect(momentOf(r, 100).ends[0].short).toBe(true)
  expect(momentOf(r, 63).ends[0].short).toBe(false)
  expect(momentOf(r, r.flow.duration).mark).toMatchObject({ name: 'failed', code: 'QDE_004_006', step: 'BOX_LOAD' })
  expect(momentOf(r, 100).mark).toMatchObject({ name: 'recovery', worked: false })
})

it('a load that recovered reaches the nozzle', () => {
  const r = replay('recovered')
  expect(end(r, 97, 1)).toBeLessThan(r.tube)
  expect(end(r, r.flow.duration, 1)).toBe(Math.round(r.tube + TOOLHEAD_MM))
})

it('the external spool goes past no hub', () => {
  const r = replay('external')
  expect(r.stops.map((s) => s.name)).toEqual(['feed', 'feed', 'pull'])
  expect(end(r, 0, 16)).toBeGreaterThan(0)
  expect(end(r, r.flow.duration, 16)).toBeGreaterThan(r.tube)
})

describe('a file', () => {
  it('plays as the record it was saved from', () => {
    expect(parseFlowFile(JSON.stringify(fixtures.change))).toEqual(flow('change'))
    expect(flowFileName({ kind: 'load', start: new Date(2026, 11, 28, 9, 5, 7).getTime() / 1000 }, '1A')).toBe('box-load-1A-20261228-090507.json')
  })

  it('says why it can’t be played', () => {
    for (const text of ['', 'G28', '[]', '{}', '{"v": 1}', JSON.stringify({ ...fixtures.load, moves: null }), JSON.stringify({ ...fixtures.load, kind: 'dance' })]) expect(parseFlowFile(text)).toBe('not_a_flow')
    expect(parseFlowFile(JSON.stringify({ ...fixtures.load, v: 2, kind: 'dance' }))).toBe('newer')
  })

  it('leaves out entries it can’t read', () => {
    const parsed = parseFlow({ ...fixtures.load, moves: [{ by: 'slot', t: 1, moved: 'far' }, { by: 'nobody', t: 1, moved: 1 }, 7], marks: [{ name: 'cut' }] })
    expect(parsed).toMatchObject({ moves: [], marks: [] })
    expect(momentOf(replayOf(parsed as FlowRecord), 5).stop).toBeNull()
  })
})

it('names both slots of a change, and one of the rest', () => {
  expect([slotsLabel(flow('change')), slotsLabel(flow('unload')), slotsLabel(flow('load')), slotsLabel({ slot: null, from: null })]).toEqual(['1A → 1B', '1A', '1A', ''])
})

it('says how fast each move went, and averages the extruder’s, which mix speeds', () => {
  expect(replay('load').stops.map((s) => [s.name, Math.round(s.speed!), s.average])).toEqual([
    ['to_hub', 125, false], ['fast_push', 125, false], ['approach', 25, false], ['feed', 8, true], ['feed', 10, true],
  ])
  // 4 mm in half a second never got to 150 mm/s.
  const short = parseFlow({ ...fixtures.unload, moves: [{ by: 'slot', slot: 0, t: 1, d: 0.5, moved: -4, asked: -260, speed: 150 }] }) as FlowRecord
  expect(replayOf(short).stops[0]).toMatchObject({ speed: 16, average: false })
  const still = parseFlow({ ...fixtures.unload, moves: [{ by: 'extruder', slot: null, t: 1, d: 0, moved: 1 }] }) as FlowRecord
  expect(replayOf(still).stops[0].speed).toBeNull()
})
