// The printer's clock, read from Valve Oil's status service at start and then kept no more than a minute old while the
// page is shown, so a pick on the VO screen or in Fluidd reaches an open page. Every status answer carries the clock
// too, so while a screen polls the status the clock comes with it and isn't asked for on its own. Times follow it
// through the i18n clock store.
import { setClock } from '../i18n'
import { createStore } from '../lib/store'
import { parseClock, type ClockPick, type PrinterClock } from '../components/settings/clock'
import { VoStatusRequestError } from '../qidi/vo-status'
import { onStatusBody, statusReading, statusRequest } from './valve-oil'
import { pageHidden } from '../components/visibility'

/** How old the clock may get while the page is shown. */
export const READ_MS = 60_000

/** The printer's clock; null until the service says, and from an older Valve Oil without it. */
export const printerClock = createStore<PrinterClock | null>(null)

let readAt = -Infinity
/** When the clock was last asked for on its own, so a service that doesn't answer is asked no more often. */
let askedAt = -Infinity
let timer: ReturnType<typeof setTimeout> | undefined
let reading = false
/** An older Valve Oil, whose status service has no clock: the browser's clock stays, and nothing more is asked. */
let absent = false

function take(clock: PrinterClock | null) {
  if (!clock) return
  readAt = Date.now()
  const shown = printerClock.get()
  if (!shown || shown.hours !== clock.hours || shown.follows_zone !== clock.follows_zone || shown.country !== clock.country || shown.zone_hours !== clock.zone_hours) printerClock.set(clock)
  setClock(clock.hours)
  schedule()
}

/** Sets the next read for when the clock, or the last try to read it, is a minute old; none while the tab is hidden. */
function schedule() {
  clearTimeout(timer)
  timer = undefined
  if (absent || pageHidden()) return
  timer = setTimeout(() => void read(), Math.max(0, Math.max(readAt, askedAt) + READ_MS - Date.now()))
}

/** How long a read waits for a status answer on its way, which carries the clock too. */
const STATUS_WAIT_MS = 3000

async function read() {
  if (absent || pageHidden() || reading) return
  if (Date.now() - readAt < READ_MS) return schedule()
  if (statusReading()) {
    clearTimeout(timer)
    timer = setTimeout(() => void read(), STATUS_WAIT_MS)
    return
  }
  reading = true
  askedAt = Date.now()
  try {
    take(parseClock(await statusRequest('/clock')))
  } catch (e) {
    if (e instanceof VoStatusRequestError && e.status === 404) {
      absent = true
      stop()
    }
  } finally {
    reading = false
  }
  schedule()
}

// While the page is hidden, schedule() only clears the timer.
const onVisibility = () => (pageHidden() ? schedule() : void read())

let off: (() => void) | undefined
function stop() {
  clearTimeout(timer)
  timer = undefined
  document.removeEventListener('visibilitychange', onVisibility)
  off?.()
}

let started = false
/** Reads the printer's clock now, then whenever it is a minute old while the page is shown. */
export function startPrinterClock() {
  if (started) return
  started = true
  document.addEventListener('visibilitychange', onVisibility)
  off = onStatusBody((body) => take(parseClock(body)))
  void read()
}

/** Picks the printer's clock for every display. */
export async function pickClock(pick: ClockPick) {
  take(parseClock(await statusRequest('/clock', 'POST', undefined, { clock: pick })))
}
