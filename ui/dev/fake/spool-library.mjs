// The printer's spool library as vo-services keeps it (rust/vo-services/src/filaments/), for spoolman.mjs, which stands
// in for Moonraker's and Klipper's side of it. It answers the calls Moonraker's proxy passes on, in Spoolman's shapes,
// and holds `count` made-up earlier spools besides its few named ones.

const iso = (ms) => new Date(ms).toISOString().replace(/\.\d+Z$/, 'Z')
const HOUR = 3600_000
const DENSITY = { PLA: 1.24, PETG: 1.27, ABS: 1.04, ASA: 1.07, TPU: 1.21 }

// [library ID, brand, name, material, colors, starting weight, used, hours since used]
const NAMED = [
  // In slots 1A, 1B, 2A, 2B, 2C, and the external spool: with and without a weight, used up, and a large use. 1C and 2D
  // have filament that hasn't been counted yet.
  ['QFA01', 'QIDI', 'QIDI PLA Basic', 'PLA', ['1D1D1F'], null, 85.4, 5],
  ['QFA02', 'QIDI', 'QIDI PLA Matte', 'PLA', ['F2EFE8'], 1000, 84.6, 0],
  ['QFC20', 'Bambu', 'Bambu ABS', 'ABS', ['8A8F98'], 1000, 1031, 30],
  ['QFA40', 'Overture', 'Overture PLA Silk', 'PLA', ['2F6BFF'], null, 1234.5, 26],
  ['QFD01', 'Generic', 'Generic TPU 95A', 'TPU', ['E5484D'], 500, 120, 50],
  ['QFA01', 'QIDI', 'QIDI PLA Basic', 'PLA', ['F5D90A'], 1000, 12.3, 49],
  // Renamed in the filament library since.
  ['QFJ00', 'Fennec', 'Fennec PETG', 'PETG', ['1BAF7A'], 1000, 640, 90],
  // Deleted from the filament library since, so it has no ID.
  [null, 'Prusament', 'Prusament PETG Galaxy Black', 'PETG', ['26262B'], 1000, 333, 200],
  ['QFA40', 'Overture', 'Overture PLA Silk', 'PLA', ['C9A227', 'B23A4B'], 1000, 811, 400],
  [null, null, null, null, ['EB6834'], null, 40, 700],
  // Started on a paired Plus 5, which has it as its #17.
  ['QFB12', 'Polymaker', 'Polymaker PETG', 'PETG', ['3AA0FF'], 1000, 220, 8, { id: '22222222-2222-4222-8222-222222222222', name: 'Plus 5', spool: 17 }],
]
// In a paired Plus 5's slots: the spool it started, and two only it knows, which `there=1` asks for.
const PLUS5 = { id: '22222222-2222-4222-8222-222222222222', name: 'Plus 5' }
const THERE = [
  { id: -65, slot: 0, hours: 3, filament: ['QFL20', 'Polymaker', 'Polymaker PLA', 'PLA', '26A69A'] },
  { id: -81, slot: 16, hours: 60, filament: [null, 'Sunlu', 'Sunlu TPU', 'TPU', 'D81B60'] },
]
const SLOTS = { slot0: 1, slot1: 2, slot4: 3, slot5: 4, slot6: 5, slot16: 6 }

export function spoolLibrary(count, changed) {
  const now = Date.now()
  const spools = new Map()
  let nextId = 1
  const add = ([library, vendor, name, material, colors, start, used, hours, from]) => {
    const last = hours == null ? null : now - hours * HOUR
    const spool = { id: nextId++, filament: { library, vendor, name, material, colors }, start, used, first: last && last - 40 * HOUR, last, loose: false, from }
    spools.set(spool.id, spool)
    return spool
  }
  NAMED.forEach(add)
  const kinds = NAMED.filter(([library, , , , , , , , from]) => library && !from)
  for (let i = 0; i < count; i++) {
    const [library, vendor, name, material] = kinds[(i * 5) % kinds.length]
    add([library, vendor, name, material, [((i * 2654435761) & 0xffffff).toString(16).padStart(6, '0').toUpperCase()], i % 3 ? 1000 : null, (i * 37) % 1000, 800 + i])
  }

  function view(s) {
    const { library, vendor, name, material, colors } = s.filament
    const registered = iso(s.first ?? 0)
    return {
      id: s.id, archived: false, registered, ...(s.from ? { started_on: s.from } : {}),
      ...(s.first ? { first_used: iso(s.first) } : {}), ...(s.last ? { last_used: iso(s.last) } : {}),
      ...(s.start != null ? { initial_weight: s.start, remaining_weight: Math.max(0, s.start - s.used) } : {}),
      used_weight: s.used,
      filament: {
        id: Math.abs(s.id), registered, density: DENSITY[material] ?? 1.24, diameter: 1.75,
        ...(name ? { name } : {}), ...(material ? { material } : {}), ...(vendor ? { vendor: { id: Math.abs(s.id), registered, name: vendor } } : {}),
        ...(colors.length > 1 ? { multi_color_hexes: colors.join(',') } : colors.length ? { color_hex: colors[0] } : {}),
        ...(library ? { external_id: library } : {}),
      },
    }
  }
  const send = (type, s) => changed({ type, resource: 'spool', date: iso(Date.now()), payload: view(s) })
  const refuse = (status_code, message) => ({ response: null, error: { status_code, message } })

  function page(query) {
    const q = (query.get('search') ?? '').toLowerCase()
    const material = query.get('material')
    const limit = Math.min(200, Number(query.get('limit') ?? 50))
    const [last, id] = (/^(\d+)-(-?\d+)$/.exec(query.get('before') ?? '')?.slice(1) ?? [Infinity, Infinity]).map(Number)
    const there = query.get('there') === '1' ? THERE.map((t) => { const [library, vendor, name, material, color] = t.filament; return { id: t.id, filament: { library, vendor, name, material, colors: [color] }, start: null, used: 0, first: null, last: now - t.hours * HOUR, at: { ...PLUS5, slot: t.slot } } }) : []
    const rows = [...spools.values(), ...there]
      .filter((s) => !s.loose && ((s.last ?? 0) < last || ((s.last ?? 0) === last && s.id < id)))
      .filter((s) => !material || s.filament.material === material)
      .filter((s) => !q || [`#${s.id}`, s.from ? `#${s.from.spool}` : null, s.filament.vendor, s.filament.name, s.filament.material].some((v) => v?.toLowerCase().includes(q)))
      .sort((a, b) => (b.last ?? 0) - (a.last ?? 0) || b.id - a.id)
    const shown = rows.slice(0, limit)
    const end = shown.at(-1)
    const at = (s) => s.at ?? (there.length && s.from ? { ...PLUS5, slot: 2 } : null)
    return { spools: shown.map((s) => ({ ...view(s), id: s.id, ...(s.at ? { last_used: undefined } : {}), ...(at(s) ? { loaded_on: at(s) } : {}) })), next: rows.length > limit ? `${end.last ?? 0}-${end.id}` : null }
  }

  return {
    slots: SLOTS,
    /** Answers a proxied request as Moonraker passes it back. */
    answer(method, path, query, body) {
      const ok = (response) => ({ response, error: null })
      if (path === '/v1/info') return ok({ version: 'fake' })
      if (path === '/v1/spool' && method === 'GET') return ok(page(new URLSearchParams(query)))
      if (path === '/v1/material') return ok([...new Set([...spools.values()].map((s) => s.filament.material).filter(Boolean))].sort())
      if (path === '/v1/color') {
        const colors = {}
        for (const { filament: f, loose } of [...spools.values()].sort((a, b) => (b.last ?? 0) - (a.last ?? 0))) if (f.library && !loose) colors[f.library] = [...new Set([...(colors[f.library] ?? []), ...f.colors])].slice(0, 64)
        return ok(colors)
      }
      const id = Number(/^\/v1\/spool\/(\d+)$/.exec(path)?.[1])
      const s = spools.get(id)
      if (!s) return refuse(404, id ? `No spool ${id}.` : 'Not Found')
      if (method === 'GET') return ok(view(s))
      if (method === 'DELETE') {
        spools.delete(id)
        send('deleted', s)
        return ok({ message: 'Success' })
      }
      if (method !== 'PATCH') return refuse(405, 'Method not allowed')
      const start = body?.initial_weight ?? s.start ?? body.remaining_weight + s.used
      if (body.remaining_weight > start) return refuse(400, "What's left can't be more than the starting weight.")
      if (body.remaining_weight != null) s.used = start - body.remaining_weight
      Object.assign(s, { start, loose: false })
      send('updated', s)
      return ok(view(s))
    },
    /** A new spool with a slot's filament. Without a tag it's dropped when it leaves the slot, unless it has a weight. */
    start(filament, tagged) {
      const s = add([filament.library, filament.vendor, filament.name, filament.material, filament.colors, null, 0, null])
      s.loose = !tagged
      send('added', s)
      return s.id
    },
    has: (id) => spools.has(id),
    keep: (id) => spools.get(id) && (spools.get(id).loose = false),
    left(id) {
      const s = spools.get(id)
      if (s?.loose) this.answer('DELETE', `/v1/spool/${id}`)
    },
    setFilament(id, filament) {
      const s = spools.get(id)
      if (!s) return
      s.filament = filament
      send('updated', s)
    },
    use(id, grams) {
      const s = spools.get(id)
      if (!s) return
      s.used += grams
      s.last = Date.now()
      s.first ??= s.last
      send('updated', s)
    },
  }
}
