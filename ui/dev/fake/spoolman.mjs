// Where spools are kept: the printer's own spool library (spool-library.mjs) unless told otherwise, or a made-up
// Spoolman, with Moonraker's side of both and Valve Oil's vo_spool_library Klipper module giving each QIDI Box slot its
// spool (docs/spoolman.md).
//
//   --spools <n>        the library holds n more made-up spools, to page through
//   --spools off        spools are kept nowhere
//   --spoolman          Spoolman, and Moonraker forwards live spool changes
//   --spoolman legacy   Moonraker only answers proxy reads
//   --spoolman offline  Spoolman unreachable
//
// Settings -> Add-ons changes between them. `VO_SPOOLS CONNECTED=0` and `=1` stop the library, or take Spoolman away,
// and bring it back. While printing, the active spool uses about a gram every 10 s. In both, some slots start with
// spools, 1B is loaded, and 1A's and 1B's spools have tags. Spoolman's spool 12 and its filament have no weight, so
// Spoolman refuses to set the filament left on it.
//
// `VO_SPOOL_TAG SLOT=<n> TAG=<name>` stands in for vo_box_rfid's report of QIDI's read of a slot, as when a spool is
// inserted; without TAG the read found none. A tag with a spool brings it to the slot, and the tags `a1` and `b1` are
// 1A's and 1B's. In Spoolman a new tag clears the slot's spool and lists it as needing one. In the library the slot's
// untagged spool takes the tag, or a new one starts when the slot loads.
import { spoolLibrary } from './spool-library.mjs'

const EXTERNAL_SLOT = 16
const label = (slot) => (slot === EXTERNAL_SLOT ? 'External spool' : `${Math.floor(slot / 4) + 1}${'ABCD'[slot % 4]}`)
const days = (d) => new Date(Date.now() - d * 86400000).toISOString().replace(/\.\d+Z$/, 'Z')

const VENDORS = {
  qidi: { id: 1, registered: days(400), name: 'QIDI', empty_spool_weight: 180 },
  polymaker: { id: 2, registered: days(380), name: 'Polymaker', empty_spool_weight: 140 },
  esun: { id: 3, registered: days(300), name: 'eSUN', empty_spool_weight: 220 },
  elegoo: { id: 4, registered: days(200), name: 'Elegoo', empty_spool_weight: 160 },
}

const FILAMENTS = [
  { id: 1, vendor: 'qidi', name: 'PLA Basic', material: 'PLA', density: 1.24, color_hex: '1D1D1F', extruder: 220, bed: 60 },
  { id: 2, vendor: 'qidi', name: 'PLA Matte', material: 'PLA', density: 1.24, color_hex: 'F5D90A', extruder: 220, bed: 60 },
  { id: 3, vendor: 'qidi', name: 'PETG Tough', material: 'PETG', density: 1.27, color_hex: '2A78D6', extruder: 245, bed: 80 },
  { id: 4, vendor: 'polymaker', name: 'PolyTerra PLA', material: 'PLA', density: 1.31, color_hex: 'E87BA4', extruder: 215, bed: 55 },
  { id: 5, vendor: 'polymaker', name: 'PolyLite ASA', material: 'ASA', density: 1.07, color_hex: 'F0F0F0', extruder: 255, bed: 100 },
  { id: 6, vendor: 'esun', name: 'PLA+ Silk Dual', material: 'PLA', density: 1.23, color_hex: 'C9A227', multi_color_hexes: 'C9A227,B23A4B', extruder: 215, bed: 60 },
  { id: 7, vendor: 'esun', name: 'ABS+', material: 'ABS', density: 1.04, color_hex: 'B23A4B', extruder: 250, bed: 100 },
  { id: 8, vendor: 'elegoo', name: 'Rapid PETG', material: 'PETG', density: 1.27, color_hex: '1BAF7A', extruder: 240, bed: 75 },
  { id: 9, vendor: 'qidi', name: 'PLA-CF', material: 'PLA-CF', density: 1.21, color_hex: '3A3F47', extruder: 230, bed: 60 },
  { id: 10, vendor: 'elegoo', name: 'TPU 95A', material: 'TPU', density: 1.21, color_hex: 'EB6834', extruder: 230, bed: 45 },
  { id: 11, vendor: 'esun', name: 'PLA Sample', material: 'PLA', density: 1.24, color_hex: '6B8E23', extruder: 215, bed: 60, weight: null },
]

function filament(id) {
  const f = FILAMENTS.find((x) => x.id === id)
  return {
    id: f.id,
    registered: days(360 - f.id * 10),
    name: f.name,
    vendor: VENDORS[f.vendor],
    material: f.material,
    density: f.density,
    diameter: 1.75,
    weight: f.weight === undefined ? 1000 : f.weight,
    spool_weight: VENDORS[f.vendor].empty_spool_weight,
    color_hex: f.color_hex,
    ...(f.multi_color_hexes ? { multi_color_hexes: f.multi_color_hexes, multi_color_direction: 'coaxial' } : {}),
    settings_extruder_temp: f.extruder,
    settings_bed_temp: f.bed,
  }
}

// [id, filament, used g, first used days ago, last used days ago, location, lot, comment, archived]
const SEED = [
  [1, 1, 612.4, 40, 1, 'Box 1', 'QD2408-11', null],
  [2, 2, 188.9, 21, 0, 'Box 1', 'QD2410-03', null],
  [3, 3, 0, null, null, 'Shelf', null, null],
  [4, 4, 402.7, 90, 12, 'Shelf', 'PT-2231', 'Prints best at 210 °C'],
  [5, 5, 75.2, 6, 3, 'Box 2', null, null],
  [6, 6, 811.8, 120, 30, 'Dry box', null, 'Nearly empty'],
  [7, 7, 254.1, 60, 18, 'Dry box', 'ES-ABS-77', null],
  [8, 8, 33.6, 2, 2, 'Shelf', null, null],
  [9, 9, 499, 45, 7, 'External', null, 'Hardened nozzle only'],
  [10, 10, 120.5, 80, 50, 'Shelf', null, null],
  [11, 1, 1000, 200, 150, null, null, 'Used up', true],
  [12, 11, 0, null, null, 'Shelf', null, 'No weight in Spoolman'],
]
const spools = SEED.map(([id, f, used, first, last, location, lot, comment, archived = false]) => ({
  id,
  registered: days(220 - id * 5),
  filament: f,
  initial_weight: f === 11 ? null : 1000,
  used_weight: used,
  first_used: first == null ? null : days(first),
  last_used: last == null ? null : days(last),
  location,
  lot_nr: lot,
  comment,
  archived,
}))

const length = (g, f) => (g / f.density / ((Math.PI / 4) * f.diameter ** 2)) * 1000

/** The spool's initial weight, or else its filament's, as Spoolman works out what's left; null when it knows neither. */
const initialWeight = (s) => s.initial_weight ?? filament(s.filament).weight

/** A spool as Spoolman's API returns it, with its weights and lengths worked out. */
function view(s) {
  const f = filament(s.filament)
  const initial = initialWeight(s)
  const out = {
    id: s.id,
    registered: s.registered,
    filament: f,
    price: 22.99,
    initial_weight: s.initial_weight,
    spool_weight: f.spool_weight,
    used_weight: Math.round(s.used_weight * 100) / 100,
    remaining_weight: initial == null ? null : Math.max(0, Math.round((initial - s.used_weight) * 100) / 100),
    used_length: Math.round(length(s.used_weight, f) * 10) / 10,
    remaining_length: initial == null ? null : Math.max(0, Math.round(length(initial - s.used_weight, f) * 10) / 10),
    archived: s.archived,
    extra: {},
  }
  for (const k of ['first_used', 'last_used', 'location', 'lot_nr', 'comment']) if (s[k] != null) out[k] = s[k]
  return out
}

export function install(fake) {
  const { args, set, broadcast, pushConsole, rpcError } = fake
  // As vo_spool_library names the places, or null for Off.
  let place = 'spoolman' in args ? 'spoolman' : args.spools === 'off' ? null : 'library'
  const spoolman = () => place === 'spoolman'
  const mode = typeof args.spoolman === 'string' && !args.spoolman.startsWith('--') ? args.spoolman : 'live'
  let reachable = mode !== 'offline'
  let active = null
  const announce = (event) => broadcast('notify_vo_spool_library_changed', [event])
  const library = spoolLibrary(Number(args.spools) || 0, (event) => {
    if (place !== 'library' || !reachable) return
    announce(event)
    // Moonraker's patch has Klipper take a deleted spool off its slot.
    if (event.type === 'deleted') forget(event.payload.id)
  })
  // vo_spool_library_spools, the slots' spools in the library, and the spool each tag belongs to.
  let librarySlots = { ...library.slots }
  const libraryTags = { a1: 1, b1: 2 }
  // vo_spoolman_spools, the slots' spools in Spoolman.
  let slots = spoolman() ? { slot0: 1, slot1: 2, slot4: 5, slot16: 9 } : {}
  // vo_spoolman_tags: the spool each tag belongs to, and the tag last read in each slot ('' for none).
  let links = spoolman() ? { a1: 1, b1: 2 } : {}
  let slotTags = { slot0: 'a1', slot1: 'b1' }
  // vo_spoolman_untracked: the new tag each slot was set to go without a spool for (Without tracking).
  let untracked = {}
  let synced = null
  const st = () => fake.state.status
  const vars = () => st().save_variables?.variables ?? {}

  function loadedSlot() {
    const v = vars()
    if (v.enable_box !== 1 || !st().box_extras || !(Number(v.box_count) > 0)) return EXTERNAL_SLOT
    const m = /^slot(\d+)$/.exec(String(v.last_load_slot ?? 'slot16'))
    return m && Number(m[1]) <= EXTERNAL_SLOT ? Number(m[1]) : null
  }
  let autoCreate = false
  let startingWeight = 0
  let locations = false
  const needsSpool = () =>
    !spoolman() ? [] : autoCreate || Object.keys(slots).length || Object.keys(links).length
      ? Object.keys(slotTags)
          .filter((k) => slotTags[k] && !(slotTags[k] in links) && !(k in slots) && untracked[k] !== slotTags[k])
          .sort((a, b) => Number(a.slice(4)) - Number(b.slice(4)))
      : []
  const moduleStatus = () => {
    const slot = loadedSlot()
    if (place) last = place
    return {
      place, loaded_slot: slot == null ? null : `slot${slot}`, spools: { ...(last === 'library' ? librarySlots : slots) }, needs_spool: needsSpool(),
      auto_create: spoolman() && autoCreate, starting_weight: startingWeight, locations: last === 'library' ? null : locations,
    }
  }
  // Off keeps the spools of the place before it.
  let last = place

  // ---- the library's slots ----
  function slotFilament(key) {
    const id = vars()[`filament_${key}`]
    const color = vars()[`color_${key}`]
    const [name, f] = Object.entries(fake.filaments).find(([, f]) => f.filament_id === id) ?? []
    return { library: f ? id : null, vendor: f?.filament_vendor ?? null, name: name ?? null, material: f?.type ?? null, colors: [color ?? []].flat() }
  }
  const saveLibrary = (next) => {
    librarySlots = next
    set('save_variables', { variables: { ...vars(), vo_spool_library_spools: { ...next } } })
    sync()
  }
  function forget(id) {
    const key = Object.keys(librarySlots).find((k) => librarySlots[k] === id)
    if (key) saveLibrary(Object.fromEntries(Object.entries(librarySlots).filter(([k]) => k !== key)))
  }
  // The library answers a moment later, and not at all while it's stopped.
  const asked = {}
  function ask(key, answer) {
    const turn = (asked[key] = {})
    setTimeout(() => {
      if (asked[key] !== turn) return
      delete asked[key]
      if (place !== 'library' || !reachable) return
      const id = answer()
      if (id == null || librarySlots[key] === id) return
      const previous = librarySlots[key]
      const next = { ...librarySlots }
      give(next, key, id)
      saveLibrary(next)
      if (previous) library.left(previous)
    }, 400)
  }
  const startSpool = (key) => {
    const tag = slotTags[key]
    const id = library.start(slotFilament(key), !!tag)
    if (tag) libraryTags[tag] = id
    return id
  }
  // What Klipper checks twice a second: a loaded slot without a spool, a slot that empties, and a corrected filament.
  const seen = {}
  function followSlots() {
    const loaded = loadedSlot()
    for (let slot = 0; slot <= EXTERNAL_SLOT; slot++) {
      const key = `slot${slot}`
      const filament = JSON.stringify(slotFilament(key))
      const present = slot === EXTERNAL_SLOT || st()[`box_stepper ${key}`]?.runout_button === 0
      const before = seen[key]
      seen[key] = { filament, present }
      const id = librarySlots[key]
      if (before?.present && !present && slot !== loaded && id) {
        slotTags[key] = ''
        forget(id)
        library.left(id)
      } else if (!id && slot === loaded && present && !asked[key]) ask(key, () => startSpool(key))
      else if (id && before && before.filament !== filament && reachable) library.setFilament(id, JSON.parse(filament))
    }
  }
  function libraryCommand(p) {
    if (p.FORGET != null) return forget(Number(p.FORGET))
    if (p.RESET === '1') return saveLibrary({})
    const slot = p.SLOT != null ? Number(p.SLOT) : loadedSlot()
    if (!(Number.isInteger(slot) && slot >= 0 && slot <= EXTERNAL_SLOT)) throw rpcError("Error on 'VO_SPOOL_LIBRARY': SLOT must be between 0 and 16")
    const key = `slot${slot}`
    if (p.NEW === '1') return ask(key, () => startSpool(key))
    if (p.SPOOL === '0') return forget(librarySlots[key])
    if (p.SPOOL != null) {
      const id = Number(p.SPOOL)
      return ask(key, () => {
        if (!library.has(id)) return null
        if (slotTags[key]) libraryTags[slotTags[key]] = id
        library.keep(id)
        return id
      })
    }
    pushConsole(['// Spools:', ...Object.entries(librarySlots).map(([k, id]) => `// ${label(Number(k.slice(4)))}: spool ${id}`)].join('\n'))
  }
  function libraryTag(key, tag) {
    slotTags[key] = tag
    if (!tag) return
    ask(key, () => {
      if (library.has(libraryTags[tag])) return libraryTags[tag]
      if (!librarySlots[key]) return null
      library.keep(librarySlots[key])
      return (libraryTags[tag] = librarySlots[key])
    })
  }
  /** Weighs a slot's spool in the library at `grams` left, starting one where the slot has none. */
  fake.slotSpool = (slot, grams) => {
    if (place !== 'library') return
    const key = `slot${slot}`
    if (!librarySlots[key]) saveLibrary({ ...librarySlots, [key]: startSpool(key) })
    library.answer('PATCH', `/v1/spool/${librarySlots[key]}`, '', { initial_weight: 1000, remaining_weight: grams })
  }
  // A spool is in one slot at a time: giving it to a slot takes it off the others, whose labels are returned.
  function give(next, key, spool) {
    const moved = Object.keys(next).filter((k) => k !== key && next[k] === spool)
    for (const k of moved) delete next[k]
    next[key] = spool
    return moved.map((k) => label(Number(k.slice(4))))
  }

  function setActive(id) {
    if (active === id) return
    active = id
    broadcast('notify_active_spool_set', [{ spool_id: id }])
  }

  // As vo_spool_library does twice a second: the loaded slot's spool becomes the active one, when any slot has a spool.
  function sync() {
    if (!st().save_variables) return
    const status = moduleStatus()
    const prev = st().vo_spool_library
    if (!prev || JSON.stringify(prev) !== JSON.stringify(status)) set('vo_spool_library', status)
    if (place === 'library') return setActive(status.spools[status.loaded_slot] ?? null)
    if (!place || status.loaded_slot == null) return (synced = null)
    if (!Object.keys(slots).length && !Object.keys(links).length) {
      // Clearing the last spool or tag makes no spool active; after that the active spool is left alone.
      if (synced != null) setActive(null)
      return (synced = null)
    }
    const key = `${status.loaded_slot}:${slots[status.loaded_slot] ?? 0}`
    if (synced === key) return
    synced = key
    setActive(slots[status.loaded_slot] ?? null)
  }
  setInterval(() => {
    if (!st().save_variables) return
    if (place === 'library') followSlots()
    sync()
  }, 500)

  function save(next) {
    slots = next
    set('save_variables', { variables: { ...vars(), vo_spoolman_spools: { ...slots }, vo_spoolman_tags: { links: { ...links }, slots: { ...slotTags } } } })
    sync()
  }

  fake.status((status) => {
    status.save_variables.variables.vo_spoolman_spools = { ...slots }
    status.save_variables.variables.vo_spoolman_tags = { links: { ...links }, slots: { ...slotTags } }
    status.save_variables.variables.vo_spool_library_spools = { ...librarySlots }
    status.vo_spool_library = { ...moduleStatus(), loaded_slot: null }
    for (const key of Object.keys(seen)) delete seen[key]
    queueMicrotask(sync)
  })

  fake.commands({
    VO_SPOOL_LIBRARY: 'Set or list the spool for each QIDI Box slot',
    VO_SPOOL_TAG: "Fake: a QIDI read of a slot's spool tag (SLOT=, TAG= or none)",
    VO_SPOOLS: 'Fake: stop the spool library, or take Spoolman away (CONNECTED=0), or bring it back',
  })

  fake.gcode(async (C, p) => {
    if (C === 'VO_SPOOL_LIBRARY') {
      if (p.LOCATIONS != null) {
        locations = p.LOCATIONS === '1'
        sync()
        return true
      }
      if (place === 'library') return libraryCommand(p), true
      if (p.AUTO_CREATE != null) {
        autoCreate = p.AUTO_CREATE === '1'
        startingWeight = autoCreate ? Number(p.WEIGHT ?? 0) : 0
        sync()
        return true
      }
      if (p.RESET === '1') {
        const following = synced != null
        links = {}
        slotTags = {}
        untracked = {}
        save({})
        pushConsole(`// Spoolman: cleared every slot's spool and every tag's spool. ${following ? 'No spool is active. ' : ''}The active spool no longer follows the loaded slot.`)
        return true
      }
      if (p.SPOOL == null) {
        const keys = Object.keys(slots).sort((a, b) => Number(a.slice(4)) - Number(b.slice(4)))
        if (!keys.length) pushConsole("// Spoolman: no slot has a spool, so the active spool doesn't follow the loaded slot. Set one with VO_SPOOL_LIBRARY SLOT=<n> SPOOL=<id>.")
        else {
          const loaded = loadedSlot()
          const lines = ['Spoolman spools:', ...keys.map((k) => `${label(Number(k.slice(4)))}: spool ${slots[k]}`)]
          if (loaded != null) lines.push(`Loaded: ${label(loaded)}, ${slots[`slot${loaded}`] ? `spool ${slots[`slot${loaded}`]}` : 'no spool'}`)
          if (!spoolman()) lines.push("Moonraker's Spoolman integration isn't connected; add [spoolman] to moonraker.conf.")
          pushConsole(lines.map((l) => `// ${l}`).join('\n'))
        }
        return true
      }
      const spool = Number(p.SPOOL)
      let slot = p.SLOT != null ? Number(p.SLOT) : loadedSlot()
      if (!Number.isInteger(spool) || spool < 0) throw rpcError(`Error on 'VO_SPOOL_LIBRARY': SPOOL must have minimum of 0`)
      if (p.SLOT != null && !(Number.isInteger(slot) && slot >= 0 && slot <= EXTERNAL_SLOT)) throw rpcError(`Error on 'VO_SPOOL_LIBRARY': SLOT must be between 0 and 16`)
      if (slot == null) throw rpcError('Spoolman: no slot is recorded as loaded; name one with SLOT=')
      const next = { ...slots }
      const key = `slot${slot}`
      const waiting = needsSpool().includes(key)
      delete untracked[key]
      let moved = []
      if (spool) {
        moved = give(next, key, spool)
        if (slotTags[key]) {
          for (const tag of Object.keys(links)) if (links[tag] === spool) delete links[tag]
          links[slotTags[key]] = spool
        }
      } else if (waiting) untracked[key] = slotTags[key]
      else delete next[key]
      save(next)
      pushConsole(
        spool
          ? `// Spoolman: ${label(slot)} is spool ${spool}${moved.length ? `; taken off ${moved.join(', ')}` : ''}.`
          : waiting
            ? `// Spoolman: ${label(slot)} goes without a spool. It asks for one again when it reads another tag.`
            : `// Spoolman: ${label(slot)} has no spool.`,
      )
      return true
    }
    if (C === 'VO_SPOOL_TAG') {
      const slot = Number(p.SLOT)
      if (!(Number.isInteger(slot) && slot >= 0 && slot < EXTERNAL_SLOT)) throw rpcError(`Error on 'VO_SPOOL_TAG': SLOT must be between 0 and 15`)
      const key = `slot${slot}`
      const tag = p.TAG ?? ''
      if (place === 'library') return libraryTag(key, tag), true
      const previous = slotTags[key]
      const next = { ...slots }
      if (tag) for (const k of Object.keys(slotTags)) if (slotTags[k] === tag) slotTags[k] = ''
      slotTags[key] = tag
      let message = null
      if (!tag) {
        // A read with no tag changes no spool.
      } else if (tag in links) {
        if (next[key] !== links[tag]) {
          const moved = give(next, key, links[tag])
          message = `Spoolman: ${label(slot)} is spool ${links[tag]}, from its tag${moved.length ? `; taken off ${moved.join(', ')}` : ''}.`
        }
      } else if (tag === previous && key in next) links[tag] = next[key]
      else if (key in next) {
        message = `Spoolman: ${label(slot)} has a spool with a new tag, so it's no longer spool ${next[key]}. Choose its spool with Change spool, or VO_SPOOL_LIBRARY SLOT=${slot} SPOOL=<id>.`
        delete next[key]
      } else if (Object.keys(next).length || Object.keys(links).length) message = `Spoolman: ${label(slot)} has a spool with a new tag. Choose its spool with Change spool, or VO_SPOOL_LIBRARY SLOT=${slot} SPOOL=<id>.`
      save(next)
      if (message) pushConsole(`// ${message}`)
      return true
    }
    if (C === 'VO_SPOOLS') {
      reachable = p.CONNECTED !== '0'
      broadcast('notify_spoolman_status_changed', [{ spoolman_connected: reachable }])
      pushConsole(`// Fake ${spoolman() ? 'Spoolman' : 'spool library'} ${reachable ? 'reachable' : 'unreachable'}.`)
      return true
    }
    return false
  })

  const port = Number(args.port ?? 7125)
  const demo = `http://127.0.0.1:${port}/spoolman`
  let server = spoolman() ? demo : null
  const keeps = () => ({ library: 'printer', spoolman: 'spoolman' })[place] ?? 'off'

  fake.http(async (req, res, path) => {
    const setup = '/vo-addons/api/addons/spoolman'
    if (path !== setup && path !== `${setup}/configure`) return false
    const printerBusy = fake.printing() || st().idle_timeout?.state === 'Printing'
    const send = (code, body) => {
      res.writeHead(code, { 'Content-Type': 'application/json' })
      res.end(JSON.stringify(body))
      return true
    }
    if (req.method === 'POST' && path !== setup) {
      if (req.headers['x-valve-oil'] !== 'addons') return send(403, { error: 'Missing X-Valve-Oil header.' })
      if (printerBusy) return send(409, { error: 'Where spools are kept can be changed only while the printer is idle.' })
      let raw = ''
      for await (const chunk of req) raw += chunk
      let body
      try { body = JSON.parse(raw) } catch { return send(400, { error: 'Expected a JSON request.' }) }
      if (body?.previous !== (place === 'library' ? 'printer' : server)) return send(409, { error: 'Where spools are kept changed. Reload this page before trying again.' })
      if (body.server === undefined) return send(400, { error: 'Enter an HTTP or HTTPS address without credentials, a query, or a fragment.' })
      if (body.server !== null && body.server !== 'printer' && body.server !== demo) return send(502, { error: "The printer couldn't reach Spoolman at that address." })
      await fake.sleep(1500)
      place = body.server === null ? null : body.server === 'printer' ? 'library' : 'spoolman'
      server = spoolman() ? demo : null
      active = null
      reachable = true
      sync()
      fake.closeMoonrakerSockets()
    } else if (req.method !== 'GET' || path !== setup) return send(405, { error: 'Method not allowed.' })
    return send(200, { keeps: keeps(), server, connected: spoolman() && reachable, printer_busy: printerBusy })
  })

  fake.wrap('server.info', async (p, ws, next) => {
    const info = await next(p, ws)
    return place ? { ...info, components: [...info.components, spoolman() ? 'spoolman' : 'vo_spool_library'] } : info
  })
  fake.wrap('server.config', async (p, ws, next) => {
    const r = await Promise.resolve()
      .then(() => next(p, ws))
      .catch(() => ({ config: {}, orig: {}, files: [] }))
    return spoolman() ? { ...r, config: { ...r.config, spoolman: { server, sync_rate: 5 } } } : r
  })

  const proxyError = (status_code, message) => ({ response: null, error: { status_code, message } })
  fake.handle({
    // Valve Oil's patched Moonraker says it forwards spool changes; legacy is one that doesn't.
    'server.spoolman.status': () => ({ spoolman_connected: reachable, pending_reports: [], spool_id: active, ...(mode === 'legacy' ? {} : { vo_spool_changes: true }) }),
    'server.spoolman.get_spool_id': () => ({ spool_id: active }),
    'server.spoolman.post_spool_id': async (p) => {
      const id = p.spool_id == null ? null : Number(p.spool_id)
      setActive(id)
      // Valve Oil's Moonraker patch: a spool picked while a Box slot is loaded becomes that slot's spool.
      if (spoolman() && loadedSlot() != null) {
        const slot = loadedSlot()
        const next = { ...slots }
        if (id) next[`slot${slot}`] = id
        else delete next[`slot${slot}`]
        save(next)
        pushConsole(id ? `// Spoolman: ${label(slot)} is spool ${id}.` : `// Spoolman: ${label(slot)} has no spool.`)
      }
      return { spool_id: id }
    },
    'server.spoolman.proxy': async (p) => {
      if (!reachable) return proxyError(503, 'Spoolman server not reachable')
      const method = (p.request_method ?? 'GET').toUpperCase()
      const [path, query = ''] = String(p.path ?? '').split('?')
      await fake.sleep(120)
      if (place === 'library') return library.answer(method, path, p.query ?? query, p.body)
      if (method === 'PATCH') {
        // Setting the filament left, as Spool selection does: Spoolman takes remaining_weight only when it knows the
        // spool's or its filament's initial weight, and records it as the weight used.
        const id = /^\/v1\/spool\/(\d+)$/.exec(path)?.[1]
        const s = id && spools.find((x) => x.id === Number(id))
        if (!s) return proxyError(404, id ? `No spool with ID ${id} found.` : 'Not Found')
        const grams = p.body?.remaining_weight
        if (Object.keys(p.body ?? {}).join() !== 'remaining_weight') return proxyError(400, 'The fake Spoolman only sets remaining_weight')
        if (typeof grams !== 'number' || !(grams >= 0)) return proxyError(422, 'remaining_weight must be a number of at least 0')
        const initial = initialWeight(s)
        if (initial == null) return proxyError(400, 'remaining_weight can only be set when the spool or its filament has a weight.')
        s.used_weight = Math.max(0, initial - grams)
        if (mode !== 'legacy') announce({ type: 'updated', resource: 'spool', date: new Date().toISOString().replace(/\.\d+Z$/, 'Z'), payload: view(s) })
        return { response: view(s), error: null }
      }
      if (method !== 'GET') return proxyError(405, 'The fake Spoolman only answers GET and PATCH')
      if (path === '/v1/info') return { response: { version: '0.22.1', debug_mode: false, automatic_backups: true, data_dir: '/home/app/.local/share/spoolman', logs_dir: '/home/app/.local/share/spoolman', backups_dir: '/home/app/.local/share/spoolman/backups', db_type: 'sqlite', git_commit: 'fake', build_date: '2025-06-01T00:00:00Z' }, error: null }
      if (path === '/v1/spool') {
        const archived = /allow_archived=true/.test(query + (p.query ?? ''))
        return { response: spools.filter((s) => archived || !s.archived).map(view), error: null }
      }
      const m = /^\/v1\/spool\/(\d+)$/.exec(path)
      if (m) {
        const s = spools.find((x) => x.id === Number(m[1]))
        return s ? { response: view(s), error: null } : proxyError(404, `No spool with ID ${m[1]} found.`)
      }
      return proxyError(404, 'Not Found')
    },
  })

  // Only explicit management links open Spoolman in the browser.
  fake.http(async (req, res, path) => {
    if (path !== '/spoolman' && !path.startsWith('/spoolman/')) return false
    if (!reachable) return req.socket.destroy(), true

    const id = /\/spool\/show\/(\d+)$/.exec(path)?.[1]
    res.writeHead(200, { 'Content-Type': 'text/html' })
    res.end(`<!doctype html><title>Fake Spoolman</title><body style="font-family:sans-serif;background:#111;color:#eee;padding:2rem"><h1>Fake Spoolman</h1><p>${id ? `Spool #${id}` : 'Spools'}</p></body>`)
    return true
  })

  // Filament used while printing, charged to the active spool as Moonraker reports it to Spoolman.
  setInterval(() => {
    if (!reachable || active == null || st().print_stats?.state !== 'printing') return
    if (place === 'library') return library.use(active, 0.2)
    const s = spools.find((x) => x.id === active)
    const initial = s && initialWeight(s)
    if (!s || (initial != null && s.used_weight >= initial)) return
    s.used_weight = initial == null ? s.used_weight + 0.2 : Math.min(initial, s.used_weight + 0.2)
    s.last_used = new Date().toISOString().replace(/\.\d+Z$/, 'Z')
    s.first_used ??= s.last_used
    if (mode !== 'legacy') announce({ type: 'updated', resource: 'spool', date: s.last_used, payload: view(s) })
  }, 2000)
}
