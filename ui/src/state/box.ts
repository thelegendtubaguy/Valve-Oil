// QIDI Box state for the UI, derived with the logic ported from the Fluidd fork (src/qidi/). The derivation and the
// commands are in box-model.ts, which has no import-time side effects; this file adds the stores and hooks.
import { useEffect, useMemo } from 'react'
import { createStore, deepEqual, useStore } from '../lib/store'
import { printer, printerNow, usePrinter, type PrinterState } from './printer'
import { useTicking } from '../lib/browser'
import { session } from '../lib/page'
import { ensureFilamentLists, filamentLists } from './filament-library'
import { QIDI_BOX_EXTERNAL_SLOT, qidiBoxSlotLabel, type QidiBoxSlot } from '../qidi/qidi-box'
import { qidiBoxSlotMoving, qidiBoxTask } from '../qidi/qidi-box-task'
import { blankTagQuestion, blankTagQuestions, deriveBox, heatLeft, runOutRest, sentRuns, TAG_FORMAT_KEY, tagFormat, type BlankTagQuestion, type BoxClimate, type BoxSent, type BoxState, type Lists } from './box-model'
import { useCheckedItem } from './database'
import { record, strings } from '../lib/json'

export { QIDI_BOX_EXTERNAL_SLOT, qidiBoxSlotLabel }
export type { QidiBoxSlot }
export { slotTagLabel, tagSets } from './box-model'
export type { SlotTagFormat, TagFormat } from './box-model'
export { blankTagKey, boxCommands, boxHeaterMax, boxHeatLimiters, boxSwitch, boxWaiting, deriveBox, externalIdle, externalSpoolLoads, feedStoppedSlot, runoutText, shownButtons, slotActions, slotByIndex, slotOverline, slotStatus } from './box-model'
export type { BlankTagQuestion, BoxSent, BoxSetting, BoxState } from './box-model'

// ---- the filaments slots are set from, which the Box pickers offer (filament-library.ts) ----
export { ensureFilamentLists, filamentLists } from './filament-library'

// The Box as last derived, shared by every useBox on the page. The printer store changes several times a second, mostly
// for things the Box doesn't show; a derivation that comes out the same keeps the last object, so its users don't draw
// again.
let derived: { state: PrinterState; lists: Lists; box: BoxState } | null = null
export function sharedBox(state: PrinterState, lists: Lists): BoxState {
  if (derived && derived.state === state && derived.lists === lists) return derived.box
  const box = deriveBox(state, lists)
  derived = { state, lists, box: derived && deepEqual(derived.box, box) ? derived.box : box }
  return derived.box
}

// The Box button's command sent from this page that the printer hasn't run yet, kept here so it outlives the card.
export const boxSent = createStore<BoxSent | null>(null)

/**
 * Sends a Box button's command with `run`, and has the Box wait for it until Klipper's status shows its flow, Klipper
 * finishes or refuses it, or the connection or Klipper is lost. However long that takes, as it can wait behind another
 * command such as a tag read, no other goes meanwhile but Stop.
 */
export async function sendBox(sent: BoxSent, run: () => Promise<unknown>) {
  const waiting = boxSent.get()
  if (waiting && (sent.action !== 'stop' || waiting.action === 'stop')) return
  boxSent.set(sent)
  const end = () => boxSent.set((s) => (s === sent ? null : s))
  const unsubscribe = printer.subscribe(() => {
    const s = printer.get()
    if (s.conn !== 'open' || s.klippy !== 'ready' || sentRuns(s.status, sent)) end()
  })
  try {
    await run()
  } finally {
    unsubscribe()
    end()
  }
}

export function useBox(): BoxState {
  const lists = useStore(filamentLists, (l) => l, Object.is)
  const wanted = usePrinter((s) => s.klippy === 'ready' && (Number(record(s.status.save_variables?.variables).box_count ?? 0) > 0 || s.status.multi_color_controller != null))
  useEffect(() => {
    if (wanted) ensureFilamentLists()
  }, [wanted])
  const box = usePrinter((s) => sharedBox(s, lists))
  const sent = useStore(boxSent, (s) => s, Object.is)
  return useMemo(() => (sent ? { ...box, sent } : box), [box, sent])
}

export function useBoxPresent() {
  return usePrinter((s) => Number(record(s.status.save_variables?.variables).box_count ?? 0) > 0)
}

export function useBoxBusy() {
  return usePrinter((s) => {
    if (s.klippy !== 'ready') return false
    const st = s.status
    return qidiBoxSlotMoving(st) || qidiBoxTask(st) != null
  })
}

/** heatLeft for a Box, from the clock at each render, which runs again every 15 seconds while the Box heats on a timer. */
export function useHeatLeft(c: BoxClimate | undefined): number | null {
  useTicking(!!c?.target && c.endsAt != null, 15_000)
  return heatLeft(c, printerNow())
}

/** The spool tag format last written, from VO UI or the VO screen, and its setter; a write starts on it. */
export const useTagFormat = () => useCheckedItem(TAG_FORMAT_KEY, tagFormat)

// ---- blank spool tags (vo_box_rfid's blank_tags): the questions put off with Not now, by blankTagKey, kept for this
// browser session ----
const NOT_NOW_KEY = 'vo-box.blank-tags-not-now'

function loadNotNow(): string[] {
  try {
    return strings(JSON.parse(session.getItem(NOT_NOW_KEY) ?? '[]'))
  } catch {
    // Unreadable or refused: nothing put off yet.
    return []
  }
}

const blankTagsNotNow = createStore<string[]>(loadNotNow())

/** Puts off a blank tag question (by blankTagKey) until this browser session ends. */
export function blankTagNotNow(key: string) {
  blankTagsNotNow.set((keys) => (keys.includes(key) ? keys : [...keys, key]))
  try {
    session.setItem(NOT_NOW_KEY, JSON.stringify(blankTagsNotNow.get()))
  } catch {
    // Private browsing can refuse storage; this page still remembers.
  }
}

/** The slot that ran out with its rest in the toolhead, while the operator hasn't said what to do with it, or null. */
export const useRunOutQuestion = (): number | null =>
  usePrinter((s) => {
    const rest = s.conn === 'open' && s.klippy === 'ready' ? runOutRest(s.status) : null
    return rest?.ask ? rest.slot : null
  })

/** The blank spool tag question to ask now, or null. The Box is derived only while Klipper has a question open. */
export function useBlankTagQuestion(): BlankTagQuestion | null {
  const notNow = useStore(blankTagsNotNow, (keys) => keys, Object.is)
  const lists = useStore(filamentLists, (l) => l, Object.is)
  return usePrinter((s) => (blankTagQuestions(s.status.vo_box_rfid).length ? blankTagQuestion(s, notNow, sharedBox(s, lists)) : null))
}
