// Paired printers (vo-services peers) at /vo-peers/api/v1/, with their pages at /printer/<ID>/ as the printer's nginx
// passes them on. The second printer is this fake again, on the next port, printing. It answers there at its own address
// too, with the first one paired.
//
// With `twin` the second printer is a Max 4 too, and its queued prints can be printed here. `--take <outcome>`, or
// `VO_TAKE NAME=<outcome>`, says how taking one goes: `ok` (the default), or why it fails, one of `taken`, `taken_back`,
// `away`, `changed`, `full`, `busy`, `stopped`, and `refused`. One that's fine is started by the queue (print-queue.mjs).
//
// Pick the state with `--peers <state>`, or switch at runtime with `VO_PEERS NAME=<state>`:
//   none       no other printer (the default)
//   absent     a release without the service
//   found      a Plus 5 on the network, not paired
//   asking     this printer asked it to pair; it accepts after 20 seconds, and `VO_PEERS NAME=declined` declines
//   asked      it asked this one
//   joining    the same, with a group of three to join
//   paired     paired with it
//   twin       paired with another Max 4, which has three prints queued, one in a color that isn't loaded here
//   group      also with a Smart 5 that's off and a Q2 on an earlier release, which can't share spools yet
//   many       16 printers in all, of which only the second one's page opens
//   questions  paired, with items that look the same: 20 identical filaments, and others with different values
//   alerts     paired, with an alert of every kind from it
//   over       takes the alerts back
//   off        the paired printer stops answering
//   restart    this printer's web server, Moonraker, and services stop answering for 15 seconds
import { spawn } from 'node:child_process'
import { request } from 'node:http'
import { connect } from 'node:net'
import { fileURLToPath } from 'node:url'

const ID = { max4: '11111111-1111-4111-8111-111111111111', plus5: '22222222-2222-4222-8222-222222222222', smart5: '33333333-3333-4333-8333-333333333333', q2: '44444444-4444-4444-8444-444444444444', garage: '55555555-5555-4555-8555-555555555555' }
const PRINTERS = {
  max4: { id: ID.max4, name: 'Max 4', model: 'max4', address: '192.168.1.40', version: '26.12.27.1', color: '#f0b158' },
  garage: { id: ID.garage, name: 'Garage Max 4', model: 'max4', address: '192.168.1.54', version: '26.12.27.1', color: '#5bb974' },
  plus5: { id: ID.plus5, name: 'Plus 5', model: 'plus5', address: '192.168.1.51', version: '26.12.27.1', color: '#3aa0ff' },
  smart5: { id: ID.smart5, name: 'Smart 5 in the shed', model: 'smart5', address: '192.168.1.52', version: '26.12.27.1', color: '#5bb974' },
  q2: { id: ID.q2, name: 'Q2', model: 'q2', address: '192.168.1.53', version: '26.12.20.2', color: null },
}
const MANY = Array.from({ length: 14 }, (_, i) => {
  const { model, name, color } = Object.values(PRINTERS)[i % 5]
  return { id: `66666666-6666-4666-8666-6666666666${i + 10}`, name: `${name} no. ${i + 2}`, model, address: `192.168.1.${i + 60}`, version: '26.12.27.1', color }
})
const KINDS = ['filaments', 'spools', 'presets', 'notifications', 'alerts', 'downloads', 'queue']
const TAKES = ['ok', 'taken', 'taken_back', 'away', 'changed', 'full', 'busy', 'stopped', 'refused']
const COPY_STEPS = 20
// [file, slots here with the same filament, copies]. The last one's red isn't loaded.
const GARAGE_QUEUE = [
  ['planter_ribbed.gcode.3mf', { 0: 1, 1: 5 }, 1],
  ['cable_clip_x12.gcode', { 0: 2 }, 2],
  ['spool_holder.gcode', null, 1],
]
const RED = { type: 'PLA', name: 'PLA Basic', vendor: 'QIDI', color: '#D32F2F' }

const filament = (name, vendor, max, more = {}) => ({ name: `${vendor} ${name}`, origin: 'own', entry: { filament_vendor: vendor, type: 'PETG', nozzle_temperature: [230, max], box_temperature_range_high: ['60'], chamber_temperatures: '0', filament_is_support: '0', ...more } })
const preset = (name, nozzle, bed, gcode) => ({ name, values: { extruder: { value: nozzle, type: 'heater', active: true }, heater_bed: { value: bed, type: 'heater', active: true } }, ...(gcode ? { gcode } : {}) })

// A printer's print statistics by day, with the same numbers in every run.
function printStats(id) {
  const now = new Date()
  const today = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate()) / 86_400_000
  const back = id === ID.max4 ? 365 : 2 * Number(id.slice(-2))
  const days = []
  for (let ago = back; ago >= 0; ago--) {
    const n = (ago * 62 + back) % 97
    if (ago < back && n % 5 < 2) continue
    const seconds = 2400 + n * 560
    const mm = Math.round(seconds * 2.4)
    days.push([today - ago, seconds, mm, Math.round(mm * 2.98), 1 + (n % 3), n % 7 ? 0 : 1, Math.round(seconds * 0.6)].join())
  }
  return { id, since: today - back, days: days.join(';') }
}

function questions() {
  const q = (id, mine, theirs, same = false) => ({ id, mine, theirs, same, printer: ID.plus5 })
  return {
    filaments: [
      ...Array.from({ length: 20 }, (_, i) => q(`same-${i}`, filament(`PETG ${i + 1}`, 'Fennec', 260), filament(`PETG ${i + 1}`, 'Fennec', 260), true)),
      q('shop', filament('PETG', 'Shop', 250), filament('PETG', 'Shop', 265, { box_temperature_range_high: ['55'] })),
      q('shipped:QFB99', filament('PETG', 'Generic', 260), filament('PETG', 'Generic', 270)),
      // An own filament with the name of an edited one, which can't be one.
      { ...q('shipped:QFB98:e', filament('PETG', 'Elegoo', 250), filament('PETG', 'Elegoo', 260)), join: false },
      q('profile', filament('ASA', 'Shop', 270), filament('ASA', 'Shop', 270, { filament_flow_ratio: ['0.97'] })),
    ],
    presets: [q('petg', preset('PETG', 245, 75), preset('PETG', 250, 80, 'M106 P3 S0'))],
    notifications: [
      q('phone', { name: 'My phone', service: 'ntfy', address: 'ntfys://g...x/', events: ['attention', 'finished', 'failed'], photo: true }, { name: 'My phone', service: 'ntfy', address: 'ntfys://g...x/', events: ['finished'], photo: false }),
    ],
  }
}

export function install(fake) {
  const { args } = fake
  const port = Number(args.port ?? 7125)
  // The second printer's own fake knows the first one's port.
  const second = args['peers-of'] != null
  const self = second ? PRINTERS[args['peers-as']] : PRINTERS.max4
  const share = Object.fromEntries(KINDS.map((kind) => [kind, true]))
  let sc = {}
  let child = null
  let down = false
  let timer
  let outcome = 'ok'
  let take = null
  let taking
  let rev = 1
  let garageQueue = GARAGE_QUEUE.map(([file, slots, copies], i) => ({ id: `garage-${i + 1}`, file, slots, copies }))
  const pages = new Set()
  const passing = new Set()

  if (second) ((((fake.state.database ??= {}).fluidd ??= {}).uiSettings ??= {}).general ??= {}).instanceName = self.name

  const doing = () => {
    const print = fake.state.status.print_stats?.state
    const printing = print === 'printing' || print === 'paused'
    return { state: printing ? print : 'idle', progress: printing ? (fake.state.status.virtual_sdcard?.progress ?? 0) : null }
  }
  const peer = (p, more = {}) => ({ ...p, online: true, state: 'idle', progress: null, last_seen: Math.floor(Date.now() / 1000), update_needed: null, ...more })
  // A printer on an earlier release gives none, and one that is off is still counted.
  const counted = () => [self, ...sc.printers.filter((p) => !p.update_needed)].map((p) => p.id)
  const state = () => ({
    id: self.id, name: self.name, model: self.model, color: self.color, ...doing(),
    share, printers: sc.printers.map((p) => ({ ...p, queue: p.id === ID.garage && p.online && share.queue ? { count: garageQueue.reduce((sum, e) => sum + e.copies, 0), rev: String(rev) } : null })), found: sc.found, ended: sc.ended,
    // What both printers have on, from when the digits are there. The other one has everything on.
    pairing: sc.pairing && { ...sc.pairing, share: sc.pairing.digits ? KINDS.filter((kind) => share[kind]) : [] },
    questions: Object.fromEntries(Object.entries(sc.questions).map(([kind, list]) => [kind, list.length]).filter(([, n]) => n)),
    not_shared: sc.notShared,
    take,
    stats: counted().join(),
  })
  const tell = (message) => { for (const ws of pages) ws.send(JSON.stringify(message)) }
  const changed = () => tell({ type: 'state', state: state() })

  const paired = () => (sc.name === 'twin' ? 'garage' : 'plus5')
  // At the address of its own fake, which its camera streams from.
  const other = () => peer(second ? PRINTERS.max4 : PRINTERS[paired()], second ? { address: `localhost:${port - 1}` } : { address: `localhost:${port + 1}`, state: 'printing', progress: 0.42 })
  function pairUp() {
    sc.printers = [...sc.printers, other(), ...(sc.pairing?.group.length ? [peer(PRINTERS.smart5)] : [])]
    Object.assign(sc, { pairing: null, found: [], ended: null })
    startSecond()
  }
  function startSecond() {
    if (second || child) return
    const start = () => void (child = spawn(process.execPath, [fileURLToPath(new URL('../fake-moonraker.mjs', import.meta.url)), '--port', String(port + 1), '--peers-of', String(port), '--peers-as', paired(), '--scenario', 'printing', ...(sc.name === 'twin' ? ['--queue', 'away'] : [])], { stdio: ['ignore', 'ignore', 'inherit'] }))
    if (leaving) void leaving.then(start)
    else start()
  }
  // Its port is free once it has gone.
  let leaving = null
  const stopSecond = () => {
    if (!child) return
    leaving = new Promise((done) => child.once('exit', done))
    child.kill()
    child = null
  }
  process.on('exit', stopSecond)
  for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => process.exit())

  const alert = (event, message, active = true) => ({ type: 'alert', alert: { id: `alert-${event}`, printer: ID.plus5, name: PRINTERS.plus5.name, event, message, active } })
  const ALERTS = [
    ['finished', 'enclosure_lid.gcode.3mf'],
    ['paused', 'The filament ran out in slot 1B.'],
    ['failed', 'QDE_004_008\nThe filament broke in the Box.'],
    ['klipper', "Heater extruder not heating at expected rate\nSee the 'verify_heater' section in docs/Config_Reference.md"],
  ]

  function apply(name) {
    clearTimeout(timer)
    if (name === 'restart') {
      down = true
      fake.closeMoonrakerSockets()
      for (const ws of pages) ws.terminate()
      for (const socket of passing) socket.destroy()
      setTimeout(() => (down = false), 15_000)
      return 'Paired printers: this printer restarts'
    }
    if (name === 'declined') {
      Object.assign(sc, { pairing: null, ended: { reason: 'declined', printer: PRINTERS.plus5.name } })
      changed()
      return 'Paired printers: declined'
    }
    if (name === 'off') {
      stopSecond()
      sc.printers = sc.printers.map((p) => (p.id === ID[paired()] ? { ...p, online: false, state: null, progress: null } : p))
      changed()
      return `Paired printers: the ${PRINTERS[paired()].name} is off`
    }
    if (name === 'over') {
      for (const [event, message] of ALERTS) tell(alert(event, message, false))
      sc.alerts = []
      return 'Paired printers: the alerts are over'
    }
    if ((name === 'twin') !== (sc.name === 'twin')) stopSecond()
    sc = { name, printers: [], found: [], pairing: null, ended: null, questions: {}, notShared: [], alerts: [] }
    const plus5 = { ...PRINTERS.plus5, offer: name === 'found' }
    if (['found', 'asking', 'asked', 'joining'].includes(name)) sc.found = [plus5]
    if (['paired', 'twin', 'group', 'many', 'questions', 'alerts'].includes(name)) pairUp()
    else stopSecond()
    if (name === 'asking') ask()
    if (name === 'asked' || name === 'joining') sc.pairing = { side: 'asked', printer: plus5, group: name === 'joining' ? [PRINTERS.smart5.name] : [], digits: '604218', expires: Math.floor(Date.now() / 1000) + 300 }
    if (name === 'group') {
      sc.printers.push(
        peer(PRINTERS.smart5, { online: false, state: null }),
        peer(PRINTERS.q2, { state: 'klipper', update_needed: { kinds: ['spools', 'presets'], printer: ID.q2 } }),
      )
      sc.notShared = [{ kind: 'notifications', name: 'Workshop chat', reason: 'full' }]
    }
    if (name === 'many') sc.printers.push(...MANY.map((p, i) => peer(p, [{}, { state: 'printing', progress: (i + 1) / 16 }, { state: 'paused', progress: 0.5 }][i % 3])))
    if (name === 'questions') sc.questions = questions()
    if (name === 'alerts') sc.alerts = ALERTS
    changed()
    for (const [event, message] of sc.alerts) tell(alert(event, message))
    return `Paired printers: ${name}`
  }
  function ask() {
    const plus5 = { ...PRINTERS.plus5, offer: false }
    sc.ended = null
    // The digits come once both printers have exchanged what they're worked out from.
    sc.pairing = { side: 'asking', printer: plus5, group: [], digits: null, expires: Math.floor(Date.now() / 1000) + 300 }
    timer = setTimeout(() => {
      sc.pairing.digits = '604218'
      changed()
      timer = setTimeout(() => (pairUp(), changed()), 20_000)
    }, 1500)
  }

  // ---- printing the other Max 4's queued prints here ----
  const queued = () => ({
    printers: garageQueue.length && share.queue ? sc.printers.filter((p) => p.id === ID.garage && p.online).map(({ id, name, state, progress }) => ({ id, name, state, progress, prints: garageQueue.map(({ id, file, slots, copies }) => {
      const { thumbnails, ...metadata } = fake.handlers['server.files.metadata']({ filename: file })
      const filaments = slots ? Object.fromEntries(Object.entries(fake.printQueue.entry(file, slots).tools).map(([tool, x]) => [tool, x.filament])) : { 0: RED }
      return { id, file, copies, filaments, metadata, picture: !!thumbnails?.length }
    }) })) : [],
  })
  const setTake = (more) => {
    take = more && { ...take, ...more }
    changed()
  }
  const setQueue = (next) => {
    garageQueue = next
    rev++
  }
  const failed = (reason, back, message = '') => {
    if (back) setQueue(back)
    setTake({ stage: 'failed', reason, message })
  }
  function startTake(body) {
    const print = garageQueue.find((e) => e.id === body.id)
    const before = garageQueue
    const wanted = outcome
    take = { printer: ID.garage, name: PRINTERS.garage.name, file: body.file, stage: 'asking', progress: 0, reason: '', message: '' }
    const steps = async () => {
      if (!print || wanted === 'taken') {
        setQueue(garageQueue.filter((e) => e !== print))
        return failed('taken')
      }
      setQueue(before.flatMap((e) => (e !== print ? [e] : e.copies > 1 ? [{ ...e, copies: e.copies - 1 }] : [])))
      if (wanted === 'full') return failed('full', before)
      for (let i = 1; i <= COPY_STEPS; i++) {
        setTake({ stage: 'copying', progress: i / COPY_STEPS })
        await later(400)
        if (i === COPY_STEPS / 2 && ['taken_back', 'away', 'changed', 'stopped'].includes(wanted)) return failed(wanted, before)
      }
      setTake({ stage: 'starting' })
      await later(1000)
      if (wanted === 'busy') return failed('busy', before)
      if (wanted === 'refused') return failed('refused', before, 'No filament is detected at the toolhead.')
      try {
        const { slots, mesh_profile, polar_cooler, plate } = body
        await fake.handlers['printer.vo_print_queue.start']({ file: print.file, slots, mesh_profile, polar_cooler, plate })
        const queue = () => fake.state.status.vo_print_queue
        while (queue().waiting) await later(500)
        if (queue().error || !fake.printing()) return failed('refused', before, queue().error)
      } catch (e) {
        return failed('refused', before, e.message)
      }
      setTake(null)
    }
    // Stopping it leaves its next step waiting for good.
    let stopped = false
    const later = (ms) => new Promise((done) => setTimeout(() => stopped || done(), ms))
    taking = () => {
      stopped = true
      if (fake.state.status.vo_print_queue.waiting) fake.handlers['printer.vo_print_queue.wait']({ action: 'cancel' })
      setQueue(before)
      setTake(null)
    }
    void later(1000).then(steps)
  }

  fake.http(async (req, res, path) => {
    if (down) return (req.socket.destroy(), true)
    const passed = /^\/printer\/([0-9a-f-]{36})(\/.*)$/.exec(req.url)
    if (passed) return (pass(req, res, passed[1], passed[2]), true)
    if (!path.startsWith('/vo-peers/api/v1/') || sc.name === 'absent') return false
    const route = path.slice('/vo-peers/api/v1/'.length)
    const send = (status, body) => (fake.json(res, status, body), true)
    const [head, id, last] = route.split('/')
    if (req.method === 'GET') {
      if (route === 'state') return send(200, state())
      if (route === 'stats') return send(200, { printers: counted().map(printStats) })
      if (route === 'queue') return send(200, queued())
      if (head === 'queue' && route.endsWith('/picture')) {
        const file = GARAGE_QUEUE[Number(last.split('-')[1]) - 1]?.[0]
        if (!file) return send(404, { message: 'Not found.' })
        const picture = fake.handlers['server.files.metadata']({ filename: file }).thumbnails.at(-1)
        return (res.writeHead(302, { Location: `/server/files/gcodes/${picture.relative_path}` }).end(), true)
      }
      if (head === 'questions') return send(200, { questions: sc.questions[id] ?? [] })
      return send(404, { message: 'Not found.' })
    }
    if (req.headers['x-valve-oil'] !== 'peers') return send(403, { message: 'Missing X-Valve-Oil header.' })
    const body = await fake.jsonBody(req, res)
    if (body === undefined) return true
    await fake.sleep(250)
    if (route === 'pair') {
      if (body.address && body.address !== PRINTERS.plus5.address) return send(502, { message: `No Valve Oil printer answered at ${body.address}.` })
      ask()
    } else if (route === 'pair/accept') {
      if (typeof body.digits !== 'string') return send(400, { message: 'Send the digits that were shown.' })
      if (sc.pairing?.side !== 'asked') return send(409, { message: 'No printer is asking to pair any more.' })
      if (sc.pairing.digits !== body.digits) return send(409, { message: `${sc.pairing.printer.name} is asking to pair now. Compare the digits again.` })
      pairUp()
    } else if (route === 'pair/decline' || route === 'pair/cancel') {
      clearTimeout(timer)
      Object.assign(sc, { pairing: null, ended: null })
    } else if (head === 'found' && last === 'dismiss') sc.found = sc.found.map((p) => (p.id === id ? { ...p, offer: false } : p))
    else if (head === 'printers' && req.method === 'DELETE') {
      sc.printers = id === self.id ? [] : sc.printers.filter((p) => p.id !== id)
      if (!sc.printers.some((p) => p.id === ID.plus5)) sc.found = [{ ...PRINTERS.plus5, offer: false }]
    } else if (route === 'share') Object.assign(share, body)
    else if (route === 'queue/take') {
      if (typeof body.file !== 'string' || !body.file) return send(400, { message: 'Choose a print and a slot for each filament.' })
      if (fake.printing()) return send(409, { message: 'A print is already running.' })
      if (take && take.stage !== 'failed') return send(409, { message: 'Another print is on its way here.' })
      startTake(body)
    } else if (route === 'queue/cancel') {
      if (take && take.stage !== 'failed') taking()
    } else if (route === 'queue/dismiss') {
      if (take?.stage === 'failed') take = null
    }
    else if (head === 'questions') {
      if (body.answers.some((a) => a.join && sc.questions[id]?.find((q) => q.id === a.id)?.join === false)) return send(400, { message: 'These two can only be kept apart.' })
      const answered = body.answers.map((a) => a.id)
      sc.questions[id] = (sc.questions[id] ?? []).filter((q) => !answered.includes(q.id))
    } else return send(404, { message: 'Not found.' })
    changed()
    return send(200, state())
  })

  fake.websocket('/vo-peers/api/v1/events', (ws) => {
    pages.add(ws)
    ws.on('close', () => pages.delete(ws))
    ws.send(JSON.stringify({ type: 'state', state: state() }))
    for (const [event, message] of sc.alerts) ws.send(JSON.stringify(alert(event, message)))
  })

  // ---- /printer/<ID>/, as the printer's nginx has it ----
  const target = (id) => (id === ID[paired()] && child ? port + 1 : null)
  const reaches = (id) => sc.printers?.some((p) => p.id === id)

  function pass(req, res, id, url) {
    if (!reaches(id)) return /text\/html/.test(req.headers.accept ?? '') ? res.writeHead(302, { Location: '/' }).end() : res.writeHead(403).end()
    const away = () => {
      if (res.headersSent) return res.destroy()
      // The address in the browser stays, as with nginx's error_page.
      const page = request({ port, path: '/valve-oil/away.html' }, (r) => (res.writeHead(502, { 'Content-Type': 'text/html', 'Cache-Control': 'no-store' }), r.pipe(res)))
      page.on('error', () => res.writeHead(502).end()).end()
    }
    const to = target(id)
    if (!to) return away()
    const on = request({ port: to, path: url, method: req.method, headers: req.headers }, (r) => {
      const { location } = r.headers
      res.writeHead(r.statusCode, { ...r.headers, ...(location?.startsWith('/') ? { location: `/printer/${id}${location}` } : {}) })
      r.pipe(res)
    })
    on.on('error', away)
    req.pipe(on)
  }

  fake.upgrade((req, socket, head) => {
    if (down) return (socket.destroy(), true)
    const passed = /^\/printer\/([0-9a-f-]{36})(\/.*)$/.exec(req.url)
    if (!passed) return false
    const to = reaches(passed[1]) && target(passed[1])
    if (!to) return (socket.destroy(), true)
    const on = connect(to, '127.0.0.1', () => {
      const headers = Object.entries(req.headers).map(([k, v]) => `${k}: ${v}\r\n`).join('')
      on.write(`GET ${passed[2]} HTTP/1.1\r\n${headers}\r\n`)
      on.write(head)
      on.pipe(socket).pipe(on)
    })
    on.on('error', () => socket.destroy())
    socket.on('error', () => on.destroy())
    passing.add(socket)
    socket.on('close', () => (passing.delete(socket), on.destroy()))
    return true
  })

  apply(second ? 'paired' : typeof args.peers === 'string' ? args.peers : 'none')
  // The printers' progress in the menu.
  setInterval(() => {
    const printing = sc.printers?.find((p) => p.id === ID[paired()])
    if (!printing?.online || !pages.size || printing.progress == null) return
    printing.progress = Math.min(1, printing.progress + 0.01)
    changed()
  }, 5000).unref()
  function setOutcome(name) {
    if (!TAKES.includes(name)) throw fake.rpcError(`Unknown outcome ${name}: use ${TAKES.join(', ')}`)
    outcome = name
    return `Printing another printer's print here: ${name}`
  }
  if (typeof args.take === 'string') setOutcome(args.take)
  fake.scenarioCommand('VO_TAKE', `Fake Moonraker: how printing another printer's print here goes: ${TAKES.join('|')}`, 'ok', setOutcome)
  fake.scenarioCommand('VO_PEERS', 'Switch the paired printers', 'paired', apply)
}
