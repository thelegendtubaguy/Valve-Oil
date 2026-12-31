// QIDI Box extras beyond the core fake's Box: Valve Oil's spool turning while a Box heats (vo_box_spool_roll), spool
// tags the Box read (info_from_rfid), the active tool (extrude_state), load and unload motion for all slots and each
// slot (vo_box_motion, VO_BOX_MOTION), the slots a print uses and ejecting another slot's filament while it prints
// (vo_box_spare_slots, VO_BOX_SLOT_EJECT), and more filaments for the core's list, which filaments.mjs serves as Valve
// Oil's filament library.
import { params } from './print-choice.mjs'

// More of QIDI's 01.01.07.01 filament list, beside the core fake's seven. Fields as the real file has them.
const entry = (id, vendor, type, nozzle, boxMax, extra = {}) => ({
  type,
  filament_id: id,
  nozzle_temperature: nozzle,
  box_temperature_range_high: [String(boxMax)],
  box_temperature_range_low: ['0'],
  filament_vendor: vendor,
  filament_is_support: '0',
  chamber_temperatures: '0',
  filament_dev_ams_drying_temperature: [String(boxMax || 45), String(boxMax || 45), String(boxMax || 45), String(boxMax || 45)],
  filament_dev_ams_drying_time: ['12', '12', '12', '12'],
  ...extra,
})
const EXTRA_FILAMENTS = {
  'QIDI PLA Rapido': entry('QFA03', 'QIDI', 'PLA', [190, 240], 0),
  'QIDI PLA-CF': entry('QFA10', 'QIDI', 'PLA-CF', [210, 250], 50),
  'QIDI ABS Rapido': entry('QFC01', 'QIDI', 'ABS', [240, 280], 65, { chamber_temperatures: '50' }),
  'QIDI ASA': entry('QFE01', 'QIDI', 'ASA', [240, 280], 65, { chamber_temperatures: '50' }),
  'QIDI PA12-CF': entry('QFG01', 'QIDI', 'PA12-CF', [280, 320], 65, { chamber_temperatures: '60' }),
  'QIDI PC/ABS-FR': entry('QFH01', 'QIDI', 'PC-ABS-FR', [260, 290], 65, { chamber_temperatures: '60' }),
  'QIDI Support For PLA': entry('QFS01', 'QIDI', 'PLA-S', [190, 230], 0, { filament_is_support: '1' }),
  'QIDI TPU 95A-HF': entry('QFD02', 'QIDI', 'TPU', [210, 240], 0),
  'Bambu PLA Basic': entry('QFA80', 'Bambu', 'PLA', [190, 240], 0),
  'Bambu PLA Matte': entry('QFA81', 'Bambu', 'PLA', [190, 240], 0),
  'Bambu PETG HF': entry('QFB80', 'Bambu', 'PETG', [230, 270], 45),
  'Bambu ASA': entry('QFE80', 'Bambu', 'ASA', [240, 280], 65),
  'Elegoo PLA': entry('QFA60', 'Elegoo', 'PLA', [190, 230], 0),
  'Elegoo PLA Silk': entry('QFA61', 'Elegoo', 'PLA', [200, 230], 0),
  'Elegoo PETG': entry('QFB60', 'Elegoo', 'PETG', [230, 260], 45),
  'Anycubic PLA': entry('QFA70', 'Anycubic', 'PLA', [190, 230], 0),
  'Anycubic PETG': entry('QFB70', 'Anycubic', 'PETG', [230, 260], 45),
  'Polymaker PolyLite PLA': entry('QFA50', 'Polymaker', 'PLA', [190, 230], 0),
  'HATCHBOX PLA': entry('QFA55', 'HATCHBOX', 'PLA', [190, 220], 0),
  'Overture PETG': entry('QFB40', 'Overture', 'PETG', [230, 260], 45),
  'Generic PLA': entry('QFA90', 'Generic', 'PLA', [190, 240], 0),
  'Generic PETG': entry('QFB90', 'Generic', 'PETG', [230, 270], 45),
  'Generic ABS': entry('QFC90', 'Generic', 'ABS', [240, 280], 65),
  'Generic PVA': entry('QFS90', 'Generic', 'PVA', [200, 230], 0, { filament_is_support: '1' }),
}
// vo_box_motion's settings, the same on every printer, with box_motion.py's limits.
const MOTION_LIMITS = {
  hub_speed: [10, 150, 'mm/s'],
  hub_accel: [20, 400, 'mm/s²'],
  fast_length: [100, 2000, 'mm'],
  fast_speed: [10, 150, 'mm/s'],
  approach_speed: [2, 40, 'mm/s'],
  load_accel: [20, 400, 'mm/s²'],
  unload_extruder_length: [20, 300, 'mm'],
  unload_speed: [10, 150, 'mm/s'],
  unload_accel: [20, 400, 'mm/s²'],
  park_length: [260, 1000, 'mm'],
  park_speed: [10, 150, 'mm/s'],
  park_accel: [20, 400, 'mm/s²'],
  feed_speed: [10, 26, 'mm/s'],
  feed_accel: [20, 100, 'mm/s²'],
  feed_length: [5, 120, 'mm'],
}
// Each printer's defaults (--box-motion max4|q2) differ only in the fast push, its path length. The Max 4 has measured
// its first Box's loads; the Q2 has measured none.
const DEFAULT_MOTION = { hub_speed: 125, hub_accel: 300, fast_speed: 125, approach_speed: 25, load_accel: 300, unload_extruder_length: 55, unload_speed: 125, unload_accel: 300, park_length: 260, park_speed: 125, park_accel: 300, feed_speed: 26, feed_accel: 40, feed_length: 18 }
const MOTION_PRINTERS = {
  max4: { defaults: { ...DEFAULT_MOTION, fast_length: 950 }, measured: { slot0: { fast_length: 976, unload_extruder_length: 61 }, slot1: { fast_length: 979 }, slot2: { fast_length: 976 }, slot3: { fast_length: 976 } } },
  q2: { defaults: { ...DEFAULT_MOTION, fast_length: 660 }, measured: {} },
}
const motionValid = (k, v) => Number.isInteger(v) && v >= MOTION_LIMITS[k][0] && v <= MOTION_LIMITS[k][1]
const motionWhy = (k, v) => (typeof v === 'number' && Number.isInteger(v) ? `${v} is outside ${MOTION_LIMITS[k][0]}–${MOTION_LIMITS[k][1]} ${MOTION_LIMITS[k][2]}` : `${JSON.stringify(v)} is not a whole number`)

// vo_box_motion's effective values and problems, from the saved settings for all slots and each slot's own.
function motionStatus(defaults, settings, own, lengths) {
  const fields = Object.keys(MOTION_LIMITS)
  const problems = []
  const pick = (k, v, fallback, where) => {
    if (v == null) return fallback
    if (motionValid(k, v)) return v
    problems.push(`${k.toUpperCase()}${where}: ${motionWhy(k, v)}; using ${fallback}`)
    return fallback
  }
  const all = Object.fromEntries(fields.map((k) => [k, settings[k] ?? null]))
  const effective = Object.fromEntries(fields.map((k) => [k, pick(k, all[k], defaults[k], '')]))
  const slots = Object.fromEntries(
    Object.entries(own).map(([slot, values]) => {
      const n = slot.replace('slot', '')
      const mine = Object.fromEntries(fields.map((k) => [k, values[k] ?? null]))
      const tuned = (k) => (all[k] != null && motionValid(k, all[k]) ? effective[k] : (lengths[slot]?.[k] ?? effective[k]))
      const measured = Object.fromEntries(Object.entries(lengths[slot] ?? {}).map(([k, value]) => [k, { value, flows: 10, shortest: value + 25, longest: value + 40 }]))
      return [slot, { settings: mine, measured, effective: Object.fromEntries(fields.map((k) => [k, pick(k, mine[k], tuned(k), ` (slot ${n})`)])) }]
    }),
  )
  return {
    fields,
    limits: Object.fromEntries(fields.map((k) => [k, { min: MOTION_LIMITS[k][0], max: MOTION_LIMITS[k][1], unit: MOTION_LIMITS[k][2] }])),
    defaults,
    settings: all,
    effective,
    slots,
    problems,
  }
}

export function install(fake) {
  const { set, state, pushConsole, rpcError } = fake
  const st = () => state.status
  const vars = () => st().save_variables.variables
  let measured = {}

  // Added to the core's list, so slots and tag writes resolve them too.
  for (const [k, v] of Object.entries(EXTRA_FILAMENTS)) if (!(k in fake.filaments)) fake.filaments[k] = v

  fake.commands({
    ...Object.fromEntries(Array.from({ length: 16 }, (_, t) => [`T${t}`, 'G-Code macro'])),
    UNLOAD_FILAMENT_CONTROL: 'Unload a Box slot',
    EJECT_FILAMENT_CONTROL: 'Eject a Box slot',
    READ_RFID: "Read a Box slot's RFID tag",
    T_MANAGER: 'Change tool',
    VO_BOX_SLOT_EJECT: "Eject a Box slot's filament the print doesn't use",
  })

  fake.status((s) => {
    const v = s.save_variables.variables
    v.extrude_state = 1
    s.vo_box_spool_roll = { rolling: null }
    s.vo_box_spare_slots = { print_slots: null, moving: [], queued: [] }
    // 1A and 2B were set from their spools' tags.
    for (const [b, i] of [
      [0, 0],
      [1, 1],
    ]) {
      const info = s.box_extras?.boxes?.[b]?.filament_info?.[i]
      if (info) info.info_from_rfid = 1
    }
    // Eight slots, two Boxes. 2B has its own fast and approach speeds, and 1D a saved unload accel flows can't use.
    const printer = MOTION_PRINTERS[fake.args['box-motion'] ?? 'max4'] ?? MOTION_PRINTERS.max4
    const own = Object.fromEntries(Array.from({ length: 8 }, (_, i) => [`slot${i}`, {}]))
    own.slot5 = { fast_speed: 70, approach_speed: 20 }
    own.slot3 = { unload_accel: 'abc' }
    measured = { ...printer.measured }
    Object.assign(s.vo_box_motion, motionStatus(printer.defaults, {}, own, measured))
  })

  // VO_BOX_MOTION [SLOT=<n>] RESET=1 clears the settings and the measured lengths, and [SLOT=<n>] <KEY>=<value> saves: a number within the setting's limits, `default` for all slots, or
  // `global` for one slot. Nothing is saved unless every value is good.
  fake.gcode((C, _p, _words, line) => {
    if (C !== 'VO_BOX_MOTION') return false
    const p = params(line)
    const m = st().vo_box_motion
    const slot = p.SLOT != null ? `slot${p.SLOT}` : null
    if (slot && !m.slots[slot]) throw rpcError(`Unknown Box slot '${p.SLOT}'`)
    const clear = slot ? 'global' : 'default'
    const changes = {}
    for (const [K, raw] of Object.entries(p)) {
      if (K === 'SLOT') continue
      if (K === 'RESET') {
        for (const k of m.fields) changes[k] = null
        if (slot) delete measured[slot]
        else measured = {}
        continue
      }
      const k = K.toLowerCase()
      const lim = MOTION_LIMITS[k]
      if (!lim) throw rpcError(`Unknown Box motion setting ${K}`)
      if (raw.toLowerCase() === clear) {
        changes[k] = null
        continue
      }
      const n = Number(raw)
      if (!/^\d+$/.test(raw) || n < lim[0] || n > lim[1]) throw rpcError(`${K} must be a whole number from ${lim[0]} to ${lim[1]} ${lim[2]}, or ${clear}`)
      changes[k] = n
    }
    if (!Object.keys(changes).length) {
      pushConsole(`// Box motion: ${m.fields.map((k) => `${k.toUpperCase()}=${m.effective[k]}`).join(' ')}`)
      return true
    }
    const own = Object.fromEntries(Object.entries(m.slots).map(([key, v]) => [key, v.settings]))
    const settings = slot ? m.settings : { ...m.settings, ...changes }
    if (slot) own[slot] = { ...own[slot], ...changes }
    else if (p.RESET) for (const key of Object.keys(own)) own[key] = {}
    const next = motionStatus(m.defaults, settings, own, measured)
    set('vo_box_motion', { settings: next.settings, effective: next.effective, slots: next.slots, problems: next.problems })
    pushConsole(slot ? `// Box motion for slot ${p.SLOT} saved.` : '// Box motion saved for all slots.')
    return true
  })
  // VO_RETRACT pulls the loaded slot back with the extruder. `VO_BOX_FEED_STOPPED` stops the loaded slot's feed as an
  // empty buffer does with no print running, and VO_BOX_FEED_RETRY starts it again.
  fake.commands({ VO_RETRACT: 'Retract the filament at the toolhead', VO_BOX_FEED_RETRY: 'Feed the loaded Box slot again' })
  fake.gcode((C, p) => {
    if (C === 'VO_RETRACT') pushConsole(`// Retracted ${p.LENGTH} mm.`)
    else if (C === 'VO_BOX_FEED_RETRY') set('vo_box_motion', { feed_stopped: null })
    else if (C === 'VO_BOX_FEED_STOPPED') {
      const slot = /^slot(\d+)$/.exec(st().save_variables.variables.slot_sync)
      if (!slot) throw rpcError('VO_BOX_FEED_STOPPED: no Box slot is loaded.')
      set('vo_box_motion', { feed_stopped: Number(slot[1]) })
    } else return false
    return true
  })
  // VO_BOX_SLOT_EJECT SLOT=<n>: backs a slot the print doesn't use out of its inlet in 3 seconds, while printing.
  fake.gcode((C, p) => {
    if (C !== 'VO_BOX_SLOT_EJECT') return false
    const slot = Number(p.SLOT)
    const spare = st().vo_box_spare_slots
    if (st().print_stats.state !== 'printing') throw rpcError('VO_BOX_SLOT_EJECT runs only while printing')
    if (spare.print_slots?.includes(slot)) throw rpcError(`Slot ${slot} is in the print`)
    if (st()[`box_stepper slot${slot}`]?.runout_button !== 0) throw rpcError(`Slot ${slot} has no filament`)
    set('vo_box_spare_slots', { moving: [...spare.moving, slot] })
    set('vo_box_motion', { busy: true })
    setTimeout(() => {
      set(`box_stepper slot${slot}`, { runout_button: 1 })
      set('vo_box_spare_slots', { moving: st().vo_box_spare_slots.moving.filter((m) => m !== slot) })
      if (!st().vo_box_spare_slots.moving.length) set('vo_box_motion', { busy: false })
      pushConsole(`// Ejected slot ${slot}.`)
    }, 3000)
    return true
  })

  // Keep derived status in step with what the core changes: while a Box heater has a target, each of its empty slots
  // turns its spool in turn.
  let tick = 0
  setInterval(() => {
    const s = st()
    if (!s.save_variables) return
    tick++
    let rolling = null
    if (tick % 8 < 3) {
      const empty = []
      for (let b = 1; b <= Number(vars().box_count ?? 0); b++) {
        if (!(s[`heater_generic heater_box${b}`]?.target > 0)) continue
        for (let i = 0; i < 4; i++) if (s[`box_stepper slot${(b - 1) * 4 + i}`]?.runout_button === 1) empty.push(`${b}${'ABCD'[i]}`)
      }
      if (empty.length) rolling = empty[Math.floor(tick / 8) % empty.length]
    }
    const r = s.vo_box_spool_roll
    if (r && r.rolling !== rolling) set('vo_box_spool_roll', { rolling })
    // The scenarios' prints use 1B and 2B.
    const spare = s.vo_box_spare_slots
    const printSlots = fake.printing() ? [1, 5] : null
    if (spare && JSON.stringify(spare.print_slots) !== JSON.stringify(printSlots)) set('vo_box_spare_slots', { print_slots: printSlots })
  }, 1000)
}
