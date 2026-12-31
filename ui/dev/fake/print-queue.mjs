// The prints waiting for the build plate (Valve Oil's vo_print_queue), with the module's own rules and refusals:
// printer.vo_print_queue.change adds, edits, moves, and removes them and adds more of the running print, .start answers
// that the plate is clear and starts one, and .wait skips or cancels a start that waits for a timelapse. Nothing else
// here starts a print. Each entry's slots, what it is missing, and `next` follow the fake's Box, so a slot emptied, a
// filament changed, Use QIDI Box, and a file deleted or uploaded again show as on a printer. Every print that starts is
// recorded as `last`. A timelapse the History plugin renders makes a start wait, as Moonraker tells Klipper of one.
//
// With it come vo_box_runout_continue's saved backups (backup_orders, backup_candidates, backup_editable) and
// VO_BOX_BACKUPS, since `takes_over` follows them and the runout setting.
//
// `--queue <state>`, or `VO_QUEUE NAME=<state>` from the console, sets the queue up:
//   none          empty (the default)
//   queued        three prints, the second with 3 copies
//   missing       the same, with the first one's spool gone from 1A
//   short         a first print whose spool in 1C is too light, and nothing that takes over until a backup is chosen
//   short-backup  the same, with 2D taking over from 1C
//   changed       the first one's file was uploaded again
//   video         a timelapse is saved for 20 seconds once a start is confirmed
//   away          a paired printer is taking a copy of the first and one of the second, to take back
import { params } from './print-choice.mjs'

const OBJECT = 'vo_print_queue'
const RUNOUT = 'vo_box_runout_continue'
const LAST = 'last'
const EXTERNAL = 16
const MAX_ENTRIES = 50
const MAX_COPIES = 100
const MAX_TOOLS = 16
const VIDEO_SECONDS = 20
const PROBLEMS = {
  file_missing: (file) => `${file} was deleted.`,
  file_changed: (file) => `${file} was uploaded again. Choose its slots.`,
  box_on: (file) => `Use QIDI Box is on now. Choose the slots for ${file}.`,
  box_off: (file) => `Use QIDI Box is off now. Turn it on, or choose the external spool for ${file}.`,
}
const STATES = ['none', 'queued', 'missing', 'short', 'short-backup', 'changed', 'video', 'away']
// [file, slots, copies]
const QUEUED = [
  ['phone_stand.gcode.3mf', { 0: 0, 1: 1, 2: 5 }, 1],
  ['cable_clip_x12.gcode', { 0: 2 }, 3],
  ['wall_hook.gcode', { 0: 0 }, 1],
]
const SHORT = ['enclosure_lid.gcode.3mf', { 0: 2 }, 1]
const MISSING_SLOT = 0
const LIGHT_SLOT = 2
const BACKUP_SLOT = 7

const quoted = (value) => `"${value.replace(/\\/g, '\\\\').replace(/"/g, '\\"')}"`
const isInt = (value, low, high) => Number.isInteger(value) && value >= low && value <= high
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b)
const label = (slot) => `${Math.floor(slot / 4) + 1}${'ABCD'[slot % 4]}`
const kindOf = (type) => type.toUpperCase().split(/\s+/).filter(Boolean).join(' ')

/** Starts a print with the choices made before it, as vo_print_starter does for a scheduled and a queued print. */
export async function startPrint(fake, { file, slots, mesh, polar }) {
  const lines = Object.entries(slots).map(([tool, slot]) => `SAVE_VARIABLE VARIABLE=value_t${tool} VALUE="'slot${slot}'"`)
  const words = [mesh != null ? `MESH_PROFILE=${quoted(mesh)}` : null, polar != null ? `POLAR_COOLER=${polar}` : null].filter(Boolean)
  if (words.length) lines.push(`VO_PRINT_CHOICE FILE=${quoted(file)} ${words.join(' ')}`)
  try {
    if (lines.length) await fake.handlers['printer.gcode.script']({ script: lines.join('\n') })
    await fake.handlers['printer.print.start']({ filename: file })
  } catch (e) {
    if (words.length) await Promise.resolve(fake.handlers['printer.gcode.script']({ script: 'VO_PRINT_CHOICE CLEAR=1' })).catch(() => {})
    throw e
  }
}

export function install(fake) {
  const { set, state, rpcError } = fake
  const st = () => state.status
  const vars = () => st().save_variables.variables
  let nextId = 0x5e10
  const newId = () => (nextId++).toString(16).padStart(8, '0')
  let entries = []
  // Copies set aside for a paired printer, each with its place among the entries.
  let away = []
  const awayTo = fake.args['peers-of'] != null ? 'Max 4' : 'Garage Max 4'
  const newPlate = () => Math.random().toString(16).slice(2, 10)
  let plate = newPlate()
  let last = null
  let saving = null
  let stopSaving = null
  let waiting = null
  let error = ''
  let starting = false
  let setup = 'none'

  // ---- the Box ----
  const boxCount = () => Math.max(0, Math.min(4, Number(vars().box_count) || 0))
  const boxOn = () => {
    const on = (name) => ['1', 'true'].includes(String(vars()[name] ?? 0).trim().toLowerCase())
    if (!boxCount()) return false
    return on('enable_box') ? !on('vo_box_on_for_runout') : on('vo_box_off_for_external_tool')
  }
  const info = (slot) => (slot === EXTERNAL ? st().multi_color_controller?.extra?.filament_info : st().box_extras?.boxes?.[Math.floor(slot / 4)]?.filament_info?.[slot % 4]) ?? {}
  /** A slot's type, name, vendor, and color, for showing. */
  const filament = (slot) => {
    const f = info(slot)
    return { type: f.filament_type ?? '', name: f.filament_str ?? '', vendor: f.vendor_str ?? '', color: String(f.color_rgb_str?.[0] ?? '').toUpperCase() }
  }
  /** What QIDI saved for the slot's filament: its filament, vendor, and color. */
  const held = (slot) => [vars()[`filament_slot${slot}`] ?? info(slot).filament_id ?? '', vars()[`vendor_slot${slot}`] ?? info(slot).vendor_str ?? '', [vars()[`color_slot${slot}`] ?? info(slot).color_rgb_str ?? ''].flat()[0] ?? ''].map(String)
  const loaded = () => {
    const tangled = st()[RUNOUT]?.tangled ?? []
    return Array.from({ length: boxCount() * 4 }, (_, slot) => slot).filter((slot) => !tangled.includes(slot) && st()[`box_stepper slot${slot}`]?.runout_button === 0)
  }

  // ---- entries ----
  /** Each G-code file's size and time, which tell one uploaded again. */
  const stamps = () => new Map(fake.handlers['server.files.list']({ root: 'gcodes' }).map((f) => [f.path, `${f.size}:${f.modified}`]))
  const tool = (slot) => (slot == null ? { slot: null, held: ['', '', ''], filament: { type: '', name: '', vendor: '', color: '' } } : { slot, held: held(slot), filament: filament(slot) })
  const make = (file, slots, mesh = null, polar = null, copies = 1) => ({ id: newId(), file, stamp: stamps().get(file) ?? '', copies, tools: Object.fromEntries(Object.entries(slots).map(([t, slot]) => [t, tool(slot)])), mesh, polar })

  function problem(entry, stamp) {
    if (stamp == null) return 'file_missing'
    if (stamp !== entry.stamp) return 'file_changed'
    const tools = Object.values(entry.tools)
    if (!tools.length) return boxOn() ? 'box_on' : ''
    return boxOn() || tools.every((t) => t.slot === EXTERNAL) ? '' : 'box_off'
  }

  /** The slot each tool prints from now, and the tools without one, as the module's _slots. */
  function slotsNow(entry, present = loaded()) {
    const now = {}
    const missing = []
    const there = (slot) => slot === EXTERNAL || present.includes(slot)
    for (const [t, { slot, held: was }] of Object.entries(entry.tools)) {
      if (slot == null) missing.push(t)
      else if (there(slot) && same(held(slot), was)) now[t] = slot
    }
    const used = new Set(Object.values(now))
    const moved = {}
    for (const [t, { slot, held: was }] of Object.entries(entry.tools)) {
      if (slot == null || t in now) continue
      if (!(slot in moved)) {
        const known = slot !== EXTERNAL && [was[0], was[2]].every((part) => !['', '0', 'None'].includes(part))
        moved[slot] = known ? (present.find((other) => !used.has(other) && same(held(other), was)) ?? null) : null
        if (moved[slot] != null) used.add(moved[slot])
      }
      if (moved[slot] == null) missing.push(t)
      else now[t] = moved[slot]
    }
    return { now, missing: missing.sort((a, b) => a - b) }
  }

  function shown(entry, files, present) {
    const { now, missing } = slotsNow(entry, present)
    return {
      id: entry.id,
      file: entry.file,
      copies: entry.copies,
      slots: Object.fromEntries(Object.entries(entry.tools).map(([t, { slot }]) => [t, now[t] ?? slot])),
      missing,
      filaments: Object.fromEntries(Object.entries(entry.tools).map(([t, x]) => [t, x.filament])),
      problem: problem(entry, files.get(entry.file)),
      mesh_profile: entry.mesh,
      polar_cooler: entry.polar,
    }
  }

  // ---- what takes over at a runout ----
  const orders = () => vars().vo_box_backups ?? {}
  const available = () => {
    const spare = st().vo_box_spare_slots
    const busy = [...(spare?.moving ?? []), ...(spare?.queued ?? [])]
    return loaded().filter((slot) => !busy.includes(slot) && filament(slot).type)
  }
  function takesOver(slot, queued) {
    const usable = available()
    const mode = st()[RUNOUT]?.mode ?? 'type_color'
    const chain = []
    let ran = slot
    let order = orders()[slot] ?? null
    for (;;) {
      const from = filament(ran)
      if ((!order && mode === 'pause') || !from.type) return chain
      const rank = (n) => (from.name && from.color && !same({ ...filament(n), type: '' }, { ...from, type: '' }) ? 2 : 0) + (queued.has(n) ? 1 : 0)
      const next = (order ?? [...usable].sort((a, b) => rank(a) - rank(b) || a - b)).find(
        (n) => n !== slot && !chain.includes(n) && usable.includes(n) && kindOf(filament(n).type) === kindOf(from.type) && (order || mode === 'type' || (from.color && filament(n).color === from.color)),
      )
      if (next == null) return chain
      chain.push(next)
      if (order) order = order.slice(order.indexOf(next) + 1)
      else order = orders()[next] ?? null
      ran = next
    }
  }
  const backupsEditable = () => !fake.printing() && boxCount() > 0
  const backupCandidates = () => {
    const usable = available()
    return Object.fromEntries(usable.map((slot) => [slot, usable.filter((n) => n !== slot && kindOf(filament(n).type) === kindOf(filament(slot).type))]))
  }

  // ---- status ----
  const setChanged = (object, fields) => {
    const changed = Object.fromEntries(Object.entries(fields).filter(([key, value]) => !same(st()[object]?.[key], value)))
    if (Object.keys(changed).length) set(object, changed)
  }
  function publish() {
    if (!st()[OBJECT] || !st().save_variables) return
    const files = stamps()
    const present = loaded()
    const list = entries.map((entry) => shown(entry, files, present))
    const queued = new Set(list.flatMap((e) => Object.entries(e.slots).filter(([t]) => !e.missing.includes(t)).map(([, slot]) => slot)))
    setChanged(OBJECT, {
      entries: list,
      away: away.map(({ take, name, entry, place }) => ({ take, id: entry.id, file: entry.file, printer: 'paired', name, place: Math.min(place, entries.length), filaments: Object.fromEntries(Object.entries(entry.tools).map(([t, x]) => [t, x.filament])) })),
      plate,
      next: list.find((e) => !e.problem && !e.missing.length)?.id ?? null,
      last: last && shown(last, files, present),
      takes_over: Object.fromEntries(present.map((slot) => [slot, takesOver(slot, queued)])),
      saving,
      waiting: waiting && { id: waiting.id, file: waiting.file },
      error,
    })
    if (st()[RUNOUT]) setChanged(RUNOUT, { backup_orders: orders(), backup_editable: backupsEditable(), backup_candidates: backupsEditable() ? backupCandidates() : {} })
  }
  setInterval(publish, 500)

  // ---- changes ----
  function choices(p, entry) {
    const copies = p.copies ?? entry.copies
    if (!isInt(copies, 1, MAX_COPIES)) throw rpcError(`Copies go from 1 to ${MAX_COPIES}.`)
    const mesh = p.mesh_profile !== undefined ? p.mesh_profile : entry.mesh
    const polar = p.polar_cooler !== undefined ? p.polar_cooler : entry.polar
    if (!(mesh === null || typeof mesh === 'string') || !(polar === null || isInt(polar, 0, 1))) throw rpcError('mesh_profile is a name and polar_cooler 0 or 1.')
    if (mesh && !(mesh in (st().bed_mesh?.profiles ?? {}))) throw rpcError(`No saved bed mesh is named '${mesh}'.`)
    if (polar !== null && !st()['output_pin polar_cooler']) throw rpcError('This printer has no polar cooler.')
    const next = { ...entry, copies, mesh, polar }
    if (p.slots == null && entry.stamp !== null) return next
    const slots = p.slots ?? {}
    if (typeof slots !== 'object' || Array.isArray(slots) || !Object.entries(slots).every(([t, slot]) => /^\d+$/.test(t) && Number(t) < MAX_TOOLS && (slot === null || isInt(slot, 0, EXTERNAL)))) throw rpcError('slots names a slot for each tool.')
    const stamp = stamps().get(entry.file)
    if (stamp == null) throw rpcError(`No file named ${entry.file}.`)
    return { ...next, stamp, tools: Object.fromEntries(Object.entries(slots).map(([t, slot]) => [t, tool(slot)])) }
  }
  function fresh(p) {
    const file = typeof p.file === 'string' ? p.file.replace(/^\/+/, '') : ''
    if (!file || ['.', '..'].includes(file.split('/')[0])) throw rpcError("file is a G-code file's path.")
    return choices(p, { id: newId(), file, stamp: null, copies: 1, tools: {}, mesh: null, polar: null })
  }
  const indexOf = (id) => {
    const index = entries.findIndex((entry) => entry.id === id)
    if (index < 0) throw rpcError('That print is no longer in the queue.')
    return index
  }
  const full = () => {
    if (entries.length >= MAX_ENTRIES) throw rpcError(`The queue holds ${MAX_ENTRIES} prints.`)
  }
  /** Copies of the running print, first in the queue, with those of it that already are. */
  function more(copies) {
    if (!fake.printing() || !last) throw rpcError('No print is running to print more of.')
    const [first, ...rest] = entries
    const joins = first && ['file', 'stamp', 'tools', 'mesh', 'polar'].every((key) => same(first[key], last[key]))
    if (!isInt(copies, 1, MAX_COPIES - (joins ? first.copies : 0))) throw rpcError(`The queue holds up to ${MAX_COPIES} copies of a print.`)
    if (!joins) full()
    const entry = joins ? { ...first, copies: first.copies + copies } : { ...last, id: newId(), copies }
    entries = joins ? [entry, ...rest] : [entry, ...entries]
    return entry
  }
  function change(p) {
    let entry
    if (p.action === 'give_back') {
      const copy = away.find((a) => a.take === p.take)
      away = away.filter((a) => a !== copy)
      const same = entries.find((e) => e.id === copy?.entry.id)
      if (same) entries = entries.map((e) => (e === same ? { ...e, copies: e.copies + 1 } : e))
      else if (copy) entries = entries.toSpliced(copy.place, 0, { ...copy.entry, copies: 1 })
      publish()
      return { ok: true }
    }
    if (p.action === 'add') {
      full()
      entry = fresh(p)
      entries = [...entries, entry]
    } else if (['edit', 'move', 'remove'].includes(p.action)) {
      const index = indexOf(p.id)
      const next = [...entries]
      ;[entry] = next.splice(index, 1)
      if (p.action === 'edit') next.splice(index, 0, (entry = choices(p, entry)))
      if (p.action === 'move') {
        if (!isInt(p.to, 0, MAX_ENTRIES)) throw rpcError('to is a place in the queue.')
        next.splice(p.to, 0, entry)
      }
      entries = next
    } else if (p.action === 'more') entry = more(p.copies)
    else throw rpcError('action is add, edit, move, remove, or more.')
    publish()
    return { id: entry.id }
  }

  // ---- starts ----
  function startable(id, entry) {
    if (fake.printing()) throw rpcError('A print is already running.')
    if (id === LAST && !last) throw rpcError('There is no print to run again.')
    const print = entry ?? (id === LAST ? last : entries[indexOf(id)])
    const why = problem(print, stamps().get(print.file))
    if (why) throw rpcError(PROBLEMS[why](print.file))
    const { missing } = slotsNow(print)
    if (missing.length) throw rpcError(`Choose a slot for ${missing.map((t) => `T${t}`).join(', ')}.`)
    return print
  }
  // As Klipper's G-code lock: a second answer waits here while the first starts its print.
  let lock = Promise.resolve()
  function confirmed(id, entry, wait = null) {
    const run = lock.then(async () => {
      if (waiting !== wait) {
        if (!wait) throw rpcError(`${waiting.file} already waits for the timelapse.`)
        return
      }
      const print = startable(id, entry)
      waiting = null
      starting = true
      try {
        await startPrint(fake, { file: print.file, slots: slotsNow(print).now, mesh: print.mesh, polar: print.polar })
      } finally {
        starting = false
      }
      if (id === LAST) return
      const rest = { ...print, copies: print.copies - 1 }
      const at = entry ? 0 : entries.findIndex((e) => e.id === id)
      entries = entries.filter((e) => e.id !== print.id)
      if (rest.copies) entries.splice(Math.max(0, at), 0, rest)
    })
    lock = run.catch(() => {}).then(publish)
    return run
  }
  async function start(p) {
    const id = p.id ?? null
    const entry = id == null ? fresh(p) : null
    if (waiting) throw rpcError(`${waiting.file} already waits for the timelapse.`)
    if (p.plate != null && p.plate !== plate) throw rpcError('Another print started since the build plate was cleared.')
    error = ''
    if (setup === 'video' && saving == null) {
      startable(id, entry)
      video()
    }
    if (saving == null) {
      await confirmed(id, entry)
      publish()
      return { waiting: false }
    }
    waiting = { id, entry, file: startable(id, entry).file, skipped: false }
    publish()
    return { waiting: true }
  }
  function wait({ action }) {
    if (!['skip', 'cancel'].includes(action)) throw rpcError('action is skip or cancel.')
    if (!waiting) throw rpcError('No print is waiting for a timelapse.')
    if (action === 'cancel') waiting = null
    else if (!waiting.skipped) {
      waiting.skipped = true
      stopSaving?.()
    }
    publish()
    return {}
  }

  /** Moonraker's word on a timelapse it saves: its percent, and how to give it up, or null once it has ended. */
  fake.timelapseSaving = (progress, stop = null) => {
    saving = progress
    stopSaving = stop
    publish()
    const wait = waiting
    if (progress != null || !wait) return
    confirmed(wait.id, wait.entry, wait).catch((e) => {
      if (waiting !== wait) return
      waiting = null
      error = e.message
      publish()
    })
  }
  function video() {
    let seconds = 0
    const end = () => {
      clearInterval(timer)
      fake.timelapseSaving(null)
    }
    const timer = setInterval(() => (++seconds >= VIDEO_SECONDS ? end() : fake.timelapseSaving(Math.round((seconds / VIDEO_SECONDS) * 100), end)), 1000)
    fake.timelapseSaving(0, end)
  }

  fake.handle({ 'printer.vo_print_queue.change': change, 'printer.vo_print_queue.start': start, 'printer.vo_print_queue.wait': wait })

  /** What the running print started with, for printing it again. Null for a file whose tools nobody knows. */
  function record(filename) {
    const file = String(filename ?? '').replace(/^\/+/, '')
    if (!stamps().has(file)) {
      // QIDI's power-loss resume prints its own copy of the file, which is the same print.
      if (last?.file.split('/').pop() !== file.split('/').pop()) last = null
      return
    }
    const choice = st().vo_print_choice ?? {}
    const used = boxOn() ? (fake.handlers['server.files.metadata']({ filename: file }).used_extruders ?? []) : []
    const slots = Object.fromEntries(
      used.map((t) => {
        const slot = Number(/^slot(\d+)$/.exec(vars()[`value_t${t}`])?.[1] ?? t)
        return [t, slot < boxCount() * 4 ? slot : EXTERNAL]
      }),
    )
    last = boxOn() && !used.length ? null : { ...make(file, slots, choice.mesh_profile ?? null, choice.polar_cooler ?? null), id: LAST }
  }
  // Not async, so a refused start still throws to its caller at once.
  fake.wrap('printer.print.start', (p, ws, next) => {
    const result = next(p, ws)
    error = ''
    plate = newPlate()
    // The plate isn't clear any more for a print that waits.
    if (!starting) waiting = null
    record(p.filename)
    publish()
    return result
  })

  // ---- for the schedule ----
  fake.printQueue = {
    /** An entry with what its slots hold now. */
    entry: make,
    putFirst(entry) {
      entries = [entry, ...entries.filter((e) => e.id !== entry.id)]
      publish()
    },
  }

  // ---- states ----
  // What the state in use changed on the printer, put back by the next one.
  let restore = () => {}
  function arrange() {
    if (setup === 'missing') {
      const slot = `box_stepper slot${MISSING_SLOT}`
      set(slot, { runout_button: 1 })
      restore = () => set(slot, { runout_button: 0 })
    } else if (setup.startsWith('short')) {
      const mode = setup === 'short' ? 'pause' : 'type_color'
      const runout = (value) => {
        set('save_variables', { variables: { ...vars(), vo_box_runout: value, vo_box_backups: {} } })
        set(RUNOUT, { mode: value })
      }
      runout(mode)
      fake.slotSpool?.(LIGHT_SLOT, 12)
      fake.slotSpool?.(BACKUP_SLOT, 900)
      restore = () => {
        runout('type_color')
        fake.slotSpool?.(LIGHT_SLOT, 900)
      }
    }
  }
  function apply(name) {
    if (!STATES.includes(name)) throw rpcError(`Unknown queue state ${name}: use ${STATES.join(', ')}`)
    restore()
    restore = () => {}
    setup = name
    waiting = null
    error = ''
    const prints = name === 'none' ? [] : name.startsWith('short') ? [SHORT, ...QUEUED] : QUEUED
    entries = prints.map(([file, slots, copies]) => make(file, slots, null, null, copies))
    if (name === 'changed') entries[0].stamp = 'the file before'
    away = []
    if (name === 'away') {
      const [first, second, ...rest] = entries
      away = [{ take: 'take-1', name: awayTo, entry: first, place: 0 }, { take: 'take-2', name: awayTo, entry: second, place: 1 }]
      entries = [{ ...second, copies: second.copies - 1 }, ...rest]
    }
    arrange()
    publish()
    return `Print queue: ${name}`
  }
  fake.scenarioCommand('VO_QUEUE', `Fake Moonraker: sets the print queue up: ${STATES.join('|')}`, 'queued', apply)

  let ready = false
  fake.status((status) => {
    status[OBJECT] = { entries: [], away: [], plate, next: null, last: null, takes_over: {}, saving: null, waiting: null, error: '' }
    // Once every plugin has added its objects.
    queueMicrotask(() => {
      if (ready) arrange()
      else apply(fake.args.queue ?? 'none')
      ready = true
      const print = st().print_stats
      if (print.filename && print.state !== 'standby') record(print.filename)
      publish()
    })
  })

  // VO_BOX_BACKUPS SLOT=<n> ORDER=<slot>,...|clear, between prints, from loaded slots of the same filament type.
  fake.commands({ VO_BOX_BACKUPS: "Set a Box slot's backup order" })
  fake.gcode((C, _p, _words, line) => {
    if (C !== 'VO_BOX_BACKUPS') return false
    if (!backupsEditable()) throw rpcError('Choose Box backups between prints.')
    const p = params(line)
    const slot = Number(p.SLOT)
    if (!isInt(slot, 0, boxCount() * 4 - 1)) throw rpcError(`Error on 'VO_BOX_BACKUPS': SLOT must be between 0 and ${boxCount() * 4 - 1}`)
    const next = { ...orders() }
    if ((p.ORDER ?? '').toLowerCase() === 'clear') delete next[slot]
    else {
      const order = (p.ORDER ?? '').split(',').map(Number)
      const candidates = backupCandidates()[slot] ?? []
      if (!order.length || new Set(order).size !== order.length || !order.every((n) => candidates.includes(n))) throw rpcError(`Choose different loaded Box slots of the same filament type as ${label(slot)}.`)
      next[slot] = order
    }
    set('save_variables', { variables: { ...vars(), vo_box_backups: next } })
    publish()
    return true
  })
}
