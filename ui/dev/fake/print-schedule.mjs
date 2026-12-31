// A print scheduled to start later (Valve Oil's vo_print_schedule), from the print dialog's Later and Home's Cancel
// schedule. `VO_PRINT_SCHEDULE FILE= AT= [SLOTS=] [MESH_PROFILE=] [POLAR_COOLER=]` schedules one, replacing any other,
// and refuses a time that has passed or is more than 7 days ahead and a print running or paused; `CANCEL=1` cancels
// it and `DISMISS=1` dismisses the notice. At its time the fake saves the slots, sends VO_PRINT_CHOICE, and starts the
// print, trying again every 30 seconds while the start is refused and dropping the schedule 10 minutes after its time.
// Once any other print has started, the schedule stays with `joins_queue: true`, and at its time becomes the queue's
// first entry (print-queue.mjs) without starting. `VO_PRINT_SCHEDULE_DROP REASON=missed|failed` drops the schedule (or a
// made-up one an hour ago) with that notice, for Home's notice.
import { params } from './print-choice.mjs'
import { startPrint } from './print-queue.mjs'

const OBJECT = 'vo_print_schedule'
const MAX_AHEAD = 7 * 24 * 3600
const GRACE = 10 * 60
const RETRY_MS = 30_000

export function install(fake) {
  const { set, rpcError, pushConsole, now } = fake
  let schedule = null
  let lastError = ''
  let starting = false
  let timer = null

  fake.status((status) => {
    status[OBJECT] = { file: '', at: null, joins_queue: false, notice: null }
  })
  fake.commands({
    VO_PRINT_SCHEDULE: 'Schedule a print to start at a set time',
    VO_PRINT_SCHEDULE_DROP: 'Fake Moonraker: drops the scheduled print with a notice: REASON=missed|failed',
  })

  function publish() {
    set(OBJECT, { file: schedule?.file ?? '', at: schedule?.at ?? null, joins_queue: schedule?.queued ?? false })
  }
  function clear() {
    schedule = null
    lastError = ''
    clearTimeout(timer)
    timer = null
    publish()
  }
  function drop(reason, message = '') {
    const { file, at } = schedule
    clear()
    set(OBJECT, { notice: { file, at, reason, message } })
    if (reason === 'failed') pushConsole(`!! The print of ${file} scheduled for ${new Date(at * 1000).toISOString()} didn't start: ${message}`)
  }
  function arm() {
    clearTimeout(timer)
    timer = schedule ? setTimeout(() => void check(), Math.max(0, Math.min(schedule.at - now(), 60) * 1000)) : null
  }

  async function check() {
    if (!schedule) return
    if (now() < schedule.at) return arm()
    if (schedule.queued) {
      fake.printQueue.putFirst(schedule.entry)
      return clear()
    }
    if (now() > schedule.at + GRACE) return lastError ? drop('failed', lastError) : drop('missed')
    if (fake.printing()) return void (timer = setTimeout(() => void check(), RETRY_MS))
    const { file } = schedule
    starting = true
    try {
      await startPrint(fake, schedule)
      pushConsole(`// Started ${file}, as scheduled`)
      set(OBJECT, { notice: null })
      clear()
    } catch (e) {
      lastError = e instanceof Error ? e.message : String(e)
      pushConsole(`// ${file} didn't start as scheduled: ${lastError}. Trying again in 30 seconds.`)
      timer = setTimeout(() => void check(), RETRY_MS)
    } finally {
      starting = false
    }
  }

  fake.gcode((C, _p, _words, line) => {
    if (C === 'VO_PRINT_SCHEDULE_DROP') {
      const reason = params(line).REASON ?? 'missed'
      if (!schedule) schedule = { file: 'calibration_cube.gcode', at: Math.round(now()) - 3600 }
      drop(reason, reason === 'failed' ? 'Filament is drying on the bed. Stop the dry first, from Home or with VO_BED_DRY_STOP.' : '')
      return true
    }
    if (C !== 'VO_PRINT_SCHEDULE') return false
    const p = params(line)
    if (p.CANCEL === '1') {
      if (schedule) pushConsole(`// Cancelled the scheduled print of ${schedule.file}`)
      clear()
      return true
    }
    if (p.DISMISS === '1') {
      set(OBJECT, { notice: null })
      return true
    }
    const file = (p.FILE ?? '').replace(/^\//, '')
    const at = Number(p.AT)
    if (!file || !Number.isFinite(at)) throw rpcError('VO_PRINT_SCHEDULE needs FILE= and AT=')
    if (at <= now()) throw rpcError('That time has passed. Choose a later one.')
    if (at > now() + MAX_AHEAD) throw rpcError('A print can be scheduled up to 7 days ahead.')
    if (fake.printing()) throw rpcError('A print is running. Schedule the next one when it has ended.')
    const slots = {}
    for (const pair of (p.SLOTS ?? '').split(',').filter(Boolean)) {
      const [tool, slot] = pair.split(':').map(Number)
      if (!Number.isInteger(tool) || !Number.isInteger(slot) || slot < 0 || slot > 16) throw rpcError('SLOTS takes tool:slot pairs, such as 0:3,1:16.')
      slots[tool] = slot
    }
    const mesh = p.MESH_PROFILE ?? null
    const polar = p.POLAR_COOLER == null ? null : Number(p.POLAR_COOLER)
    schedule = { file, at, slots, mesh, polar, queued: false, entry: fake.printQueue.entry(file, slots, mesh, polar) }
    lastError = ''
    publish()
    set(OBJECT, { notice: null })
    arm()
    pushConsole(`// ${file} will start at ${new Date(at * 1000).toLocaleString()}.`)
    return true
  })

  // Any other print's part is then on the bed, so the schedule no longer starts by itself.
  fake.wrap('printer.print.start', (p, ws, next) => {
    const result = next(p, ws)
    if (!starting) {
      set(OBJECT, { notice: null })
      if (schedule && !schedule.queued) {
        schedule = { ...schedule, queued: true }
        publish()
      }
    }
    return result
  })
}
