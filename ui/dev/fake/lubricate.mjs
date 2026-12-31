// Oiling the rods and greasing the screws (Valve Oil's vo_lubricate), for Control → Lubricate and Home's line.
// `VO_LUBRICATE JOB=<rods|screws>` homes, parks at the chute, and moves the bed, then `MOVE=spread`, or `MOVE=down` and
// `MOVE=up`, make the job's moves, a few seconds each here. They're refused as on the printer, and
// `printer.vo_lubricate.stop` ends one. `VO_LUBRICATE_RECORD` records, undoes, skips, and sets the reminder. Pick the
// dates with `--lubricate <state>` or `VO_LUBRICATE_STATE NAME=<state>`: `due` (the rods, oiled 36 days ago, and not the
// screws), `both`, `none` (neither, the default), `new` (no date recorded, both due), or `absent` (an older Valve Oil;
// flag only).
const OBJECT = 'vo_lubricate'
const DAY = 86400
const CHOICES = { rods: [0, 14, 28, 60], screws: [0, 30, 60, 90] }
const CHUTE = [135, 403]
const X = [20, 382]
const Y = [5, 379]
const TOP = 5
const BOTTOM = 332
const TICK = 100

export function install(fake) {
  const { args, set, now, rpcError, sleep } = fake
  if (args.lubricate === 'absent') return
  let ready = null
  let stopping = false
  let jobs

  const ago = (days) => Math.round(now() - days * DAY)
  function dates(name) {
    const job = (done, days, due) => ({ done, days, due, undo: false, before: null })
    jobs = {
      due: { rods: job(ago(36), 28, true), screws: job(ago(40), 90, false) },
      both: { rods: job(ago(36), 28, true), screws: job(ago(100), 90, true) },
      new: { rods: job(null, 28, true), screws: job(null, 90, true) },
      none: { rods: job(ago(12), 28, false), screws: job(ago(40), 90, false) },
    }[name]
    if (!jobs) throw rpcError('NAME must be due, both, new, or none.')
  }
  const publish = (extra = {}) => set(OBJECT, { job: ready?.job ?? null, next: ready?.next ?? null, ...Object.fromEntries(Object.entries(jobs).map(([name, { before: _, ...job }]) => [name, job])), ...extra })
  function record(name) {
    const { before: _, ...before } = jobs[name]
    jobs[name] = { ...before, done: Math.round(now()), due: false, undo: true, before }
  }

  fake.status((status) => {
    dates(args.lubricate ?? 'none')
    status[OBJECT] = { job: null, moving: null, stopping: false, next: null, covered: { x: null, y: null, z: null } }
    for (const [name, { before: _, ...job }] of Object.entries(jobs)) status[OBJECT][name] = job
  })
  fake.commands({
    VO_LUBRICATE: 'Get ready to oil the rods or grease the screws, or make the next move: JOB=<rods|screws> [MOVE=<spread|down|up>]',
    VO_LUBRICATE_RECORD: 'Record the rods as oiled or the screws as greased: JOB=<rods|screws> [UNDO=1] [SKIP=1] [EVERY=<days>]',
    VO_LUBRICATE_STATE: 'Fake Moonraker: sets when the rods and screws were last done: NAME=due|both|new|none',
  })

  /** Moves one axis there, noting what it covers. */
  async function go(axis, end, seconds) {
    const index = 'xyz'.indexOf(axis)
    const position = [...fake.state.status.toolhead.position]
    const start = position[index]
    const steps = Math.max(1, Math.round((seconds * 1000) / TICK))
    for (let i = 1; i <= steps; i++) {
      if (stopping) throw new Error('stopped')
      await sleep(TICK)
      position[index] = start + ((end - start) * i) / steps
      const covered = { ...fake.state.status[OBJECT].covered }
      const [low, high] = covered[axis] ?? [start, start]
      covered[axis] = [Math.min(low, position[index]), Math.max(high, position[index])]
      set('toolhead', { position: [...position] })
      set('motion_report', { live_position: [...position] })
      set(OBJECT, { covered })
    }
  }
  const uncovered = () => set(OBJECT, { covered: { x: null, y: null, z: null } })

  const MOVES = {
    async ready(job) {
      ready = null
      uncovered()
      if (fake.state.status.toolhead.homed_axes !== 'xyz') {
        await sleep(1500)
        set('toolhead', { homed_axes: 'xyz', position: [195, 195, 10, 0] })
      }
      await go('x', 116, 0.6)
      await go('y', CHUTE[1], 0.6)
      await go('z', job === 'screws' ? TOP : BOTTOM / 2, 1.5)
      uncovered()
      ready = { job, next: job === 'rods' ? 'spread' : 'down' }
    },
    async spread() {
      await go('y', 195, 0.6)
      uncovered()
      for (const x of [X[0], X[1], X[0], X[1], 195]) await go('x', x, 1.2)
      for (const y of [Y[0], Y[1], Y[0], Y[1]]) await go('y', y, 1.2)
      record('rods')
      ready = null
    },
    async down() {
      await go('z', BOTTOM, 3)
      ready = { job: 'screws', next: 'up' }
    },
    async up() {
      await go('z', TOP, 3)
      record('screws')
      ready = null
    },
  }

  fake.gcode(async (C, p) => {
    if (C === 'VO_LUBRICATE_STATE') {
      dates(String(p.NAME ?? '').toLowerCase())
      publish()
      return true
    }
    if (C !== 'VO_LUBRICATE' && C !== 'VO_LUBRICATE_RECORD') return false
    const job = String(p.JOB ?? '').toLowerCase()
    if (!CHOICES[job]) throw rpcError('JOB must be rods or screws.')
    if (C === 'VO_LUBRICATE_RECORD') {
      if (p.EVERY != null) {
        const days = Number(p.EVERY)
        if (!CHOICES[job].includes(days)) throw rpcError(`EVERY must be ${CHOICES[job].join(', ')}.`)
        Object.assign(jobs[job], { days, due: days > 0 && jobs[job].done != null && now() >= jobs[job].done + days * DAY })
      } else if (p.UNDO) {
        if (!jobs[job].before) throw rpcError('There is nothing to undo.')
        jobs[job] = { ...jobs[job].before, days: jobs[job].days, undo: false, before: null }
      } else if (p.SKIP) jobs[job].due = false
      else {
        record(job)
        ready = null
      }
      publish()
      return true
    }
    const move = String(p.MOVE ?? '').toLowerCase() || 'ready'
    if (fake.printing()) throw rpcError("The printer can't move for this while a print is printing or paused.")
    if (fake.state.status.vo_bed_dry?.end_time != null) throw rpcError("The printer can't move for this while filament dries on the bed.")
    if (move !== 'ready' && !(ready?.job === job && ready.next === move)) throw rpcError(`The printer isn't ready for that. Send VO_LUBRICATE JOB=${job} first.`)
    stopping = false
    publish({ job, moving: move, stopping: false })
    try {
      await MOVES[move](job)
    } catch (e) {
      if (!stopping) throw e
    } finally {
      stopping = false
      publish({ moving: null, stopping: false })
    }
    return true
  })
  fake.handle({ 'printer.vo_lubricate.stop': async () => {
    const running = fake.state.status[OBJECT].moving != null
    if (running) {
      stopping = true
      set(OBJECT, { stopping: true })
    }
    return { stopping: running }
  } })
}
