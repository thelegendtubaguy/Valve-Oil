// What the QIDI Box's flows did (vo-services filaments at /vo-filaments/api/flows) for History's Box tab and its replays,
// and the filament cutter's cuts (vo_cold_cut, VO_BLADE_REPLACED). The replays are the records the printer's own recorder
// made in the flow tests.
//
// --box-flows some (the default), none, many (1,000 flows), or absent (404, an older Valve Oil).
import { readFileSync } from 'node:fs'

const RECORDS = JSON.parse(readFileSync(new URL('../../src/components/box/flows/fixtures/flows.json', import.meta.url), 'utf8'))
const FILAMENTS = { 0: { id: 'QFA00', name: 'QIDI PLA Basic', color: '#F2EFE8' }, 1: { id: 'QFA00', name: 'QIDI PLA Basic', color: '#2F6BFF' }, 16: { id: 'QFG00', name: 'Generic PETG', color: '#FF7A1A' } }
const ORDER = ['unload', 'change', 'change', 'recovered', 'change', 'load', 'failed', 'external']
const PRINT = 'planter_ribbed.gcode.3mf'

const measured = (record, what) => record.marks.findLast((m) => m.name === 'measured' && m.what === what)?.mm ?? null

export function install(fake) {
  const { set, state, now, pushConsole } = fake
  const flows = []
  let next = 1
  let kind = 'some'
  const add = (name, start) => {
    const seq = next++
    const record = structuredClone(RECORDS[name])
    Object.assign(record, { id: seq.toString(16).padStart(16, '0'), start, print: record.kind === 'change' ? PRINT : null })
    for (const slot of Object.keys(record.filaments)) record.filaments[slot] = FILAMENTS[slot]
    const push = measured(record, 'push')
    // Each load differs a little, as they do on a printer.
    flows.unshift({ record, push: push == null ? null : 1001 + ((seq * 7) % 16), pull: measured(record, 'pull') })
  }
  const fill = (state) => {
    kind = state
    flows.length = 0
    next = 1
    const count = state === 'many' ? 1000 : state === 'some' ? 24 : 0
    for (let i = count - 1; i >= 0; i--) add(ORDER[i % ORDER.length], now() - 1500 - i * 1370)
  }

  fake.status((s) => {
    fill(fake.args['box-flows'] ?? 'some')
    s.vo_cold_cut = { cuts: { total: 453, blade: 41, since: Math.round(now() - 86400 * 40), replaced: Math.round(now() - 86400 * 3) } }
  })

  fake.scenarioCommand('VO_BOX_FLOWS', 'Switch the simulated Box flows (none, some, many, absent)', 'some', (name) => (fill(name), `Box flows: ${name}, ${flows.length} recorded.`))
  fake.commands({ VO_BLADE_REPLACED: "Count the filament cutter's cuts from 0 for a new blade" })
  fake.gcode((C) => {
    const cuts = state.status.vo_cold_cut.cuts
    if (C === 'VO_BLADE_REPLACED') {
      set('vo_cold_cut', { cuts: { ...cuts, blade: 0, replaced: Math.round(now()) } })
      pushConsole(`// Counting cuts for the new blade. The last one made ${cuts.blade}, and this printer has made ${cuts.total}.`)
      return true
    }
    return false
  })

  const row = ({ record, push, pull }, i) => ({
    seq: flows.length - i, id: record.id, start: Math.round(record.start), duration: record.duration, kind: record.kind, slot: record.slot, from_slot: record.from_slot, result: record.result,
    filament: record.filaments[record.slot]?.name ?? null, color: record.filaments[record.slot]?.color ?? null, print: record.print, push, pull, load: null, error: record.error, replay: i < 500,
  })
  const list = (query) => {
    const one = (name) => (query.get(name) ? query.get(name).split(',') : null)
    const [kinds, results, slot] = [one('kind'), one('result'), query.get('slot')]
    const limit = Number(query.get('limit') || 50)
    const found = flows
      .map(row)
      .filter((f) => f.seq < Number(query.get('before') || Infinity) && (!kinds || kinds.includes(f.kind)) && (!results || results.includes(f.result)) && (!slot || f.slot === Number(slot) || f.from_slot === Number(slot)))
    return { flows: found.slice(0, limit), more: found.length > limit }
  }
  const lengths = () => {
    const slots = {}
    for (const { record, push } of flows.toReversed()) {
      if (!['load', 'change', 'start'].includes(record.kind) || record.slot === 16) continue
      const s = (slots[record.slot] ??= { loads: 0, recovered: 0, failed: 0, push: [], seconds: [] })
      s.loads++
      if (record.result === 'recovered') s.recovered++
      else if (record.result === 'failed') s.failed++
      else s.seconds.push(record.steps.find((x) => x.name === 'BOX_LOAD').d)
      if (push != null) s.push.push(push)
    }
    return { slots }
  }
  fake.http((req, res, route) => {
    const [, path] = /^\/vo-filaments\/api\/flows\/?(.*)$/.exec(route) ?? []
    if (path == null) return false
    const send = (status, body) => (res.writeHead(status, { 'Content-Type': 'application/json' }), res.end(JSON.stringify(body)), true)
    if (kind === 'absent') return send(404, { error: 'Not found.' })
    if (!path) return send(200, list(new URL(req.url, 'http://fake').searchParams))
    if (path === 'lengths') return send(200, lengths())
    const found = flows.slice(0, 500).find((f) => f.record.id === path)
    return found ? send(200, found.record) : send(404, { error: 'not_kept' })
  })
}
