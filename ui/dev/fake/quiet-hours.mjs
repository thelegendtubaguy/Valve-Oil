// Quiet hours (Valve Oil's vo_quiet_hours), for Settings → Alerts' Quiet hours card and the Tune panel's notice. Its
// status follows the saved variables, the hour in the printer's time zone, and the print, as the module's does: active
// while quiet hours are on and the hour is inside the window, and slowing while a print prints in it below 100%. Set
// the hours around the current one to see it. The fake doesn't slow the print or quiet the fan, lights, or beeper.
const OBJECT = 'vo_quiet_hours'
const TRUE_WORDS = ['1', 'true', 'yes', 'on', 'enable', 'enabled']

function read(variables) {
  const raw = variables.vo_quiet_hours
  const on = typeof raw === 'string' ? TRUE_WORDS.includes(raw.trim().toLowerCase()) : raw != null && Number(raw) !== 0
  const hour = (v, fallback) => (Number.isInteger(v) && v >= 0 && v <= 23 ? v : fallback)
  const speed = Number(variables.vo_quiet_hours_speed)
  return {
    on,
    start: hour(variables.vo_quiet_hours_start, 22),
    end: hour(variables.vo_quiet_hours_end, 8),
    speed: Number.isFinite(speed) ? Math.round(Math.min(100, Math.max(50, speed))) : 75,
  }
}

export function install(fake) {
  const { state, set } = fake

  function compute(status) {
    const { on, start, end, speed } = read(status.save_variables?.variables ?? {})
    const hour = fake.printerHour()
    const inside = start < end ? start <= hour && hour < end : start > end && (hour >= start || hour < end)
    const active = on && inside
    return { active, slowing: active && speed < 100 && status.print_stats?.state === 'printing', speed }
  }

  fake.status((status) => {
    // Valve Oil's beeper, which quiet hours keep silent.
    status.vo_beeper ??= {}
    status[OBJECT] = compute(status)
  })

  setInterval(() => {
    const status = state.status
    if (!status[OBJECT]) return
    const next = compute(status)
    const now = status[OBJECT]
    if (next.active !== now.active || next.slowing !== now.slowing || next.speed !== now.speed) set(OBJECT, next)
  }, 1000)
}
