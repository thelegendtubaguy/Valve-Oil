// Why a print paused without the operator asking, as Valve Oil's vo_load_alert reports it once the pause settles. The
// operator's own pause reports none. A Box slot runout and the print start's spool question have screens of their
// own, and so does any runout vo_box_runout_continue offers choices for, so Home's card shows only the others. A Box
// that paused the print with no failed step to retry says why itself (vo_box_motion's pause_error), which goes first.
import type { Status } from './printer'
import { qidiBoxErrorText, qidiBoxPauseError } from '../qidi/qidi-box-task'
import { startSpoolChoicePending } from './start-spool-choice'
import { record } from '../lib/json'

const CARD_REASONS = ['external_runout', 'reload_failed', 'box_step', 'box_buffer', 'step_loss', 'z_offset', 'paused_by_print'] as const

export type PauseReasonCode = (typeof CARD_REASONS)[number]

export interface PauseReason {
  reason: PauseReasonCode | 'box_error'
  /** QIDI's Box step the Box stopped on (EXT_CUT, ...) for box_step, else ''. */
  step: string
  /** The Box's own words for box_error, or why the Z offset wasn't measured for z_offset. */
  error?: string
}

/** The reason Home's pause card shows, or null. */
export function pauseReason(status: Status): PauseReason | null {
  if (status.print_stats?.state !== 'paused' || status.vo_box_runout_continue?.runout === true) return null
  if (startSpoolChoicePending(status)) return null
  const boxError = qidiBoxPauseError(status)
  if (boxError) return { reason: 'box_error', step: '', error: qidiBoxErrorText(boxError) }
  const pause = record(status.vo_load_alert?.pause)
  const reason = CARD_REASONS.find((r) => r === pause.reason)
  if (!reason) return null
  const error = typeof pause.error === 'string' && pause.error ? { error: pause.error } : {}
  return { reason, step: typeof pause.step === 'string' ? pause.step : '', ...error }
}
