// Skew profiles (Valve Oil's vo_skew) for Tune → Skew. `VO_SKEW_PROFILE SAVE=<name> XY=<ac>,<bd>,<ad> XZ= YZ=` saves
// one and chooses it, `REMOVE=` removes one, and `USE=` and `OFF=1` choose. A print is given the chosen one when its
// start ends, here at once, and keeps it. Start with none with `--skew none`. Nothing is corrected.
import { params } from './print-choice.mjs'

const OBJECT = 'vo_skew'
const PLANES = ['XY', 'XZ', 'YZ']
const PROFILES = { Calilantern: [-0.0689, 0.0172, -0.0038], 'Calilantern ASA': [-0.0912, 0.0304, 0.0088] }

function degrees(plane, text, rpcError) {
  const [ac, bd, ad] = text.split(',').map(Number)
  const side = Math.sqrt(2 * ac * ac + 2 * bd * bd - 4 * ad * ad) / 2
  const skew = (Math.tan(Math.PI / 2 - Math.acos((ac * ac - side * side - ad * ad) / (2 * side * ad))) * 180) / Math.PI
  if (!Number.isFinite(skew)) throw rpcError(`${plane} isn't a possible measurement. Copy the whole line from the calculator again.`)
  if (Math.abs(skew) > 1) throw rpcError(`${plane} is ${Math.abs(skew).toFixed(2)}° off, and a profile corrects up to 1°. Check the measurements, or square the printer's frame first.`)
  return Number(skew.toFixed(4))
}

export function install(fake) {
  const { state, set, rpcError } = fake
  const none = fake.args.skew === 'none'
  const profiles = new Map(none ? [] : Object.entries(PROFILES))
  let chosen = none ? '' : 'Calilantern'
  let given = null

  const factors = (name) => (name ? profiles.get(name).map((d) => (d * Math.PI) / 180) : [])
  const compute = () => ({
    profiles: [...profiles].sort(([a], [b]) => a.toLowerCase().localeCompare(b.toLowerCase())).map(([name, [xy, xz, yz]]) => ({ xy, xz, yz, name, removable: true })),
    profile: chosen,
    print_profile: given?.name ?? null,
    print_factors: given?.factors ?? [],
  })
  function follow(printing) {
    if (printing && !given) given = { name: chosen, factors: factors(chosen) }
    if (!printing) given = null
  }

  fake.status((status) => {
    given = null
    follow(['printing', 'paused'].includes(status.print_stats?.state))
    status[OBJECT] = compute()
  })
  fake.commands({ VO_SKEW_PROFILE: 'Save, remove, or choose the skew profile prints use' })
  fake.gcode((C, _p, _words, line) => {
    if (C !== 'VO_SKEW_PROFILE') return false
    const p = params(line)
    const known = (name) => {
      if (!profiles.has(name)) throw rpcError(`No skew profile named ${name}.`)
      return name
    }
    if (p.SAVE != null) {
      if (!PLANES.some((plane) => p[plane])) throw rpcError('The SET_SKEW line has no XY, XZ, or YZ. Copy the whole line from the calculator again.')
      const skew = PLANES.map((plane) => (p[plane] ? degrees(plane, p[plane], rpcError) : 0))
      profiles.set(p.SAVE.trim(), skew)
      chosen = p.SAVE.trim()
    } else if (p.REMOVE != null) {
      profiles.delete(known(p.REMOVE))
      if (chosen === p.REMOVE) chosen = ''
    } else if (p.USE != null) chosen = known(p.USE)
    else if (p.OFF === '1') chosen = ''
    else throw rpcError('VO_SKEW_PROFILE needs SAVE=, REMOVE=, USE=, or OFF=1.')
    set(OBJECT, compute())
    return true
  })
  setInterval(() => {
    const before = given
    follow(fake.printing())
    if (given !== before && state.status[OBJECT]) set(OBJECT, compute())
  }, 1000)
}
