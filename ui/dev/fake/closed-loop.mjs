// The Max 4's X and Y closed-loop motor drivers (closed_loop.py): their temperatures, with Moonraker's stored history,
// and the faults stored in them for System → Diagnostics. Pick a state with `--closed-loop <state>`, or switch at
// runtime with `VO_CLOSED_LOOP_STATE NAME=<state>`.
const STATES = ['normal', 'faults', 'silent', 'stopped']
const OBJECTS = ['closed_loop x', 'closed_loop y']
const FAULT = "The Y motor's driver reported an overcurrent and turned the motor off.\nTurn the printer off, check that motor's cable and that the toolhead moves freely, then turn the printer on again."

export function install(fake) {
  const { state, set } = fake
  let name = 'normal'
  let stopped = false
  const temps = {}

  // Drivers measure their temperature with the motor off too. A silent one has none, and its stored faults aren't read.
  const reading = (obj, scenario) => (name === 'silent' && obj.endsWith('y') ? null : (obj.endsWith('x') ? 41 : 43) + (scenario === 'printing' ? 17 : 0))
  const faults = (obj) => {
    if (name === 'silent' && obj.endsWith('y')) return null
    if (name === 'faults') return obj.endsWith('x') ? ['overcurrent', 'undervoltage', 'unknown_11'] : []
    return name === 'stopped' && obj.endsWith('y') ? ['undervoltage', 'overcurrent'] : ['undervoltage']
  }

  fake.settings({ 'closed_loop x': {}, 'closed_loop y': {} })
  fake.status((status, scenario) => {
    for (const [i, obj] of OBJECTS.entries()) {
      const temperature = reading(obj, scenario)
      status[obj] = {
        stepper_name: obj.slice(-1), stepper_addr: i + 1, stepper_state: temperature == null ? 'not connect' : 'idle', stepper_version: '03.01.10.15', stepper_hd_version: '9.1', version_ok: true,
        upgrade_status: { is_upgrading: false, percentage: 0, status: 'idle' }, temperature, stored_faults: faults(obj),
      }
      temps[obj] = { temperatures: Array.from({ length: 1200 }, (_, n) => (temperature == null && n >= 900 ? null : (temperature ?? 43) + Math.round(Math.sin(n / 90 + i)))) }
    }
  })
  setInterval(() => {
    for (const obj of OBJECTS) temps[obj].temperatures = [...temps[obj].temperatures.slice(-1199), state.status[obj].temperature]
  }, 1000)
  fake.wrap('server.temperature_store', async (p, ws, next) => ({ ...(await next(p, ws)), ...(p?.include_monitors ? temps : {}) }))
  fake.wrap('printer.info', async (p, ws, next) => ({ ...(await next(p, ws)), ...(stopped && state.klippy === 'shutdown' ? { state_message: FAULT } : {}) }))

  const apply = (next) => {
    if (!STATES.includes(next)) throw fake.rpcError(`Unknown closed-loop state ${next}: use ${STATES.join(', ')}`)
    name = next
    for (const obj of OBJECTS) if (state.status[obj]) set(obj, { temperature: reading(obj, fake.scenario), stored_faults: faults(obj) })
    stopped = name === 'stopped'
    if (stopped) {
      state.klippy = 'shutdown'
      fake.pushConsole(`!! ${FAULT}`)
      fake.broadcast('notify_klippy_shutdown', [])
    }
    return `Closed-loop drivers: ${name}`
  }
  fake.scenarioCommand('VO_CLOSED_LOOP_STATE', `Fake: switch the closed-loop drivers to a state (NAME=${STATES.join('|')})`, 'normal', apply)
  apply(fake.args['closed-loop'] ?? 'normal')
}
