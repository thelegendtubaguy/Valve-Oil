// Pressure advance and max flow measured per filament (Valve Oil's vo_pressure_curve) for Tune → Filament. The loaded
// slot's filament is the loaded one. VO_PRESSURE_CURVE_CALIBRATE and VO_MAX_FLOW_CALIBRATE run for about 15 seconds and
// end early by the webhook printer.vo_pressure_curve.stop. The first saves a curve that extruder.pressure_curve then shows
// in use. VO_MAX_FLOW_LIMIT ENABLE=0 lets the print go over the max flow, VO_PRESSURE_CURVE_REMOVE removes both, VO_PRESSURE_CURVE_EDIT changes either or resets both, VO_HOTEND chooses the hotend they belong to, and SET_PRESSURE_CURVE ENABLE=0 turns the one in use off until the next choice.
// Start with `--pressure-curve <state>`: `none` (the default), `saved` (the loaded filament's and another), `limited` (the
// same with a max flow that holds prints to it, and slows the one that runs for 10 seconds out of 20), `failed`
// (the last measurement failed), `new` (each print measures the loaded filament as it starts, as with
// vo_measure_new_filaments on), or `unsupported` (toolhead firmware that can't measure). Nothing is extruded.
import { params } from './print-choice.mjs'

const OBJECT = 'vo_pressure_curve'
const STAGES = [['homing', 1], ['heating', 2], ['settling', 2], ['measuring', 7], ['analyzing', 1], ['finishing', 2]]
// Elegoo PETG PRO at 245 °C on a Max 4, scaled for the other filaments.
const FLOW = [0.5, 1, 2, 4, 8, 12, 16, 20, 25, 30]
const EXTRA = [0.0429, 0.06628, 0.10239, 0.15818, 0.24437, 0.31517, 0.37752, 0.43426, 0.49952, 0.56007]
const round = (n, digits = 3) => Number(n.toFixed(digits))
const curveOf = (scale) => ({ highest: 16, flow: FLOW, extra: EXTRA.map((e) => round(e * scale, 5)), points: FLOW.slice(0, 7).map((f, i) => [f, round(EXTRA[i] * scale * (1 + 0.025 * Math.sin(i * 2.3)), 5)]) })
// Each flow's force soon after it began and at its end, as shares of the force limit.
const stepsTo = (last, slope) => Array.from({ length: last / 2 - 1 }, (_, i) => 4 + i * 2).map((f) => [f, round(slope * f ** 0.75), round(slope * f ** 0.75 * (1 + f / 220))])
const HELD = stepsTo(18, 0.098)
const MELTED = [...stepsTo(22, 0.062), [24, 0.66, 0.93]]
const PROBLEM = "The pressure advance wasn't measured, because the extruder slips or presses too hard above 2 mm3/s"

export function install(fake) {
  const { state, set, rpcError, sleep } = fake
  const kind = fake.args['pressure-curve'] ?? 'none'
  const curves = new Map()
  const flows = new Map()
  // The hotends QIDI sells and the operator's, the fitted one, and what was measured with the others. `curves` and
  // `flows` are the fitted one's, by filament, and `elsewhere` holds the rest by hotend.
  const hotends = [['bimetal', 'Bimetal', [0.2, 0.4, 0.6, 0.8]], ['tungsten', 'Tungsten carbide', [0.4, 0.6, 0.8]]].flatMap(([type, name, sizes]) => sizes.map((size) => ({ id: `${type}-${size}`, type, name, size, own: false })))
  let hotend = 'bimetal-0.4'
  const elsewhere = new Map()
  const resultsOf = (id) => {
    if (id === hotend) return { curves, flows }
    if (!elsewhere.has(id)) elsewhere.set(id, { curves: new Map(), flows: new Map() })
    return elsewhere.get(id)
  }
  const fit = (id) => {
    elsewhere.set(hotend, { curves: new Map(curves), flows: new Map(flows) })
    const next = resultsOf(id)
    hotend = id
    curves.clear()
    flows.clear()
    for (const [key, c] of next.curves) curves.set(key, c)
    for (const [key, f] of next.flows) flows.set(key, f)
    elsewhere.delete(id)
    result = null
  }
  const listed = (kind) => [hotend, ...elsewhere.keys()].flatMap((id) => [...resultsOf(id)[kind]].map(([key, one]) => ({ ...one, id: key, key, hotend: id })))
  let session = null
  let result = null
  let off = false
  let unlimited = false

  const loaded = () => {
    const v = state.status.save_variables?.variables ?? {}
    // The fake's Box slots name their filament elsewhere, so a loaded one without an ID is Polymaker PETG.
    const id = v.last_load_slot ? (v[`filament_${v.last_load_slot}`] ?? 'QFB12') : null
    if (!id) return null
    const found = Object.entries(fake.filaments).find(([, f]) => f.filament_id === id)
    const [low, high] = found?.[1].nozzle_temperature ?? [220, 250]
    return { id, name: found?.[0] ?? id, temp: curves.get(id)?.temp ?? flows.get(id)?.temp ?? Math.round((Number(low) + Number(high)) / 10) * 5 }
  }
  const holds = () => {
    const flow = session ? null : flows.get(loaded()?.id)
    const limit = flow && !flow.least ? flow.flow : null
    if (!['printing', 'paused'].includes(state.status.print_stats?.state)) unlimited = false
    return { limit, unlimited, slowing: limit != null && !unlimited && state.status.print_stats?.state === 'printing' && Date.now() % 20000 < 10000 }
  }
  const compute = () => ({
    supported: kind !== 'unsupported',
    running: !!session,
    kind: session?.kind ?? '',
    stage: session?.stage ?? '',
    progress: session?.progress ?? 0,
    steps: session?.steps ?? [],
    result,
    ...holds(),
    filament: loaded(),
    hotend,
    hotends,
    curves: listed('curves'),
    flows: listed('flows'),
  })
  function publish() {
    set(OBJECT, compute())
    const curve = !session && !off && curves.get(loaded()?.id)
    set('extruder', { pressure_curve: !!curve, pressure_curve_name: curve ? curve.name : '' })
  }

  let last = null
  fake.status((status) => {
    status[OBJECT] = compute()
  })
  fake.commands({ VO_PRESSURE_CURVE_CALIBRATE: "Measure the loaded filament's pressure curve at the waste chute", VO_MAX_FLOW_CALIBRATE: 'Measure the highest flow the loaded filament keeps up, at the waste chute', VO_MAX_FLOW_LIMIT: "Hold this print to the loaded filament's max flow, or don't", VO_PRESSURE_CURVE_REMOVE: "Remove a filament's pressure curve and max flow", VO_HOTEND: 'Choose, add, or remove a hotend, which measured pressure curves and max flows belong to', VO_PRESSURE_CURVE_EDIT: "Change a filament's measured pressure curve or max flow" })
  async function measure(kind, filament, temp) {
    const run = (session = { kind, stage: '', progress: 0, steps: [], stopped: false })
    for (const [stage, seconds] of STAGES) {
      run.stage = stage
      for (let i = 0; i < seconds * 2 && !(run.stopped && stage !== 'finishing'); i++) {
        if (stage === 'measuring') {
          run.progress = (i + 1) / (seconds * 2)
          run.steps = kind === 'flow' ? MELTED.slice(0, i + 1) : curveOf(1).points.slice(0, i + 1).map(([f, e]) => [f, null, round(e * 2.15)])
        }
        publish()
        await sleep(500)
      }
    }
    session = null
    result = { filament: filament.id, kind, problem: run.stopped ? 'The measurement was stopped' : null }
    const found = { name: filament.name, temp: temp, at: Math.floor(Date.now() / 1000) }
    if (!run.stopped) kind === 'flow' ? flows.set(filament.id, { ...found, flow: 22, least: false, steps: MELTED }) : curves.set(filament.id, { ...found, ...curveOf(1) })
    return run
  }
  fake.gcode(async (C, _p, _words, line) => {
    const p = params(line)
    if (C === 'SET_PRESSURE_CURVE') off = p.ENABLE === '0'
    else if (C === 'VO_HOTEND') {
      if (p.REMOVE) {
        if (p.REMOVE === hotend) throw rpcError('Choose another hotend before removing this one.')
        hotends.splice(hotends.findIndex((h) => h.id === p.REMOVE), 1)
        elsewhere.delete(p.REMOVE)
      } else if (p.SET) fit(p.SET)
      else {
        const name = /NAME="((?:[^"\\]|\\.)*)"/.exec(line)[1].replace(/\\(.)/g, '$1')
        const size = Number(/SIZE=([\d.]+)/.exec(line)[1])
        const id = `own${hotends.filter((h) => h.own).length + 1}`
        hotends.push({ id, type: 'own', name, size, own: true })
        fit(id)
      }
    }
    else if (C === 'VO_MAX_FLOW_LIMIT') {
      if (p.ENABLE === '0' && !['printing', 'paused'].includes(state.status.print_stats?.state)) throw rpcError('The max flow limit can only be turned off during a print.')
      unlimited = p.ENABLE === '0'
    }
    else if (C === 'VO_PRESSURE_CURVE_REMOVE') {
      const own = resultsOf(p.HOTEND ?? hotend)
      if (![own.curves, own.flows].map((saved) => saved.delete(p.FILAMENT)).some(Boolean)) throw rpcError(`Nothing was measured for ${p.FILAMENT}.`)
    } else if (C === 'VO_PRESSURE_CURVE_EDIT') {
      const change = (saved, values) => {
        const one = saved.get(p.FILAMENT)
        if (p.RESET === '1' ? !one?.measured : !one || !values) return
        const { measured, ...rest } = one
        saved.set(p.FILAMENT, p.RESET === '1' ? { ...rest, ...measured } : { ...rest, ...values, measured: measured ?? Object.fromEntries(Object.keys(values).map((k) => [k, one[k]])) })
      }
      const own = resultsOf(p.HOTEND ?? hotend)
      change(own.curves, p.EXTRA && { extra: p.EXTRA.split(',').map(Number) })
      change(own.flows, p.MAX_FLOW && { flow: Number(p.MAX_FLOW), least: false })
    } else if (C === 'VO_PRESSURE_CURVE_CALIBRATE' || C === 'VO_MAX_FLOW_CALIBRATE') {
      const kind = C === 'VO_MAX_FLOW_CALIBRATE' ? 'flow' : 'advance'
      const filament = loaded()
      if (!filament) throw rpcError('Load the filament first, and choose which one it is.')
      const run = await measure(kind, filament, Number(p.TEMP))
      off = false
      publish()
      if (run.stopped) throw rpcError(result.problem)
      return true
    } else return false
    publish()
    return true
  })
  fake.wrap('printer.print.start', (params, ws, next) => {
    const started = next(params, ws)
    const filament = loaded()
    if (kind === 'new' && filament && !curves.has(filament.id)) {
      void (async () => {
        for (const each of ['advance', 'flow']) if ((await measure(each, filament, filament.temp)).stopped) break
        publish()
      })()
    }
    return started
  })
  fake.handle({
    'printer.vo_pressure_curve.stop': () => {
      if (session) session.stopped = true
      return { stopping: !!session }
    },
  })
  setInterval(() => {
    if (!state.status[OBJECT]) return
    const now = loaded()
    if (last === null) {
      const at = Math.floor(Date.now() / 1000)
      if (kind === 'saved' || kind === 'limited') {
        if (now) curves.set(now.id, { name: now.name, temp: now.temp, at, ...curveOf(1) })
        if (now) flows.set(now.id, { name: now.name, temp: now.temp, at, ...(kind === 'saved' ? { flow: 18, least: true, steps: HELD } : { flow: 22, least: false, steps: MELTED }) })
        curves.set('QFA01', { name: 'QIDI PLA Basic', temp: 215, at: at - 86400 * 9, ...curveOf(0.72) })
        flows.set('QFA01', { name: 'QIDI PLA Basic', temp: 215, at: at - 86400 * 9, flow: 22, least: false, steps: MELTED })
        const more = (id, key, name, temp, scale, flow) => {
          resultsOf(id).curves.set(key, { name, temp, at: at - 86400 * 5, ...curveOf(scale) })
          resultsOf(id).flows.set(key, { name, temp, at: at - 86400 * 5, flow, least: false, steps: MELTED })
        }
        if (now) more('bimetal-0.6', now.id, now.name, now.temp, 0.61, 28)
        more('bimetal-0.6', 'QFA01', 'QIDI PLA Basic', 215, 0.44, 30)
        more('bimetal-0.6', 'QFA02', 'QIDI PLA Matte', 215, 0.45, 29)
        more('tungsten-0.4', 'QFA01', 'QIDI PLA Basic', 220, 0.7, 24)
        curves.set('QFL20', { name: 'QIDI ASA', temp: 260, at: at - 86400 * 20, ...curveOf(0.86) })
      }
      if (kind === 'failed') result = { filament: now?.id, problem: PROBLEM }
    }
    if (holds().slowing !== state.status[OBJECT].slowing) publish()
    if (last !== (now?.id ?? '')) {
      last = now?.id ?? ''
      publish()
    }
  }, 1000)
}
