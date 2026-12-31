// What the QIDI Box's flows did, from vo-services filaments at /vo-filaments/api/flows, for History's Box tab. The
// service keeps them, so they're listed and replayed with Klipper stopped too.
import { useEffect } from 'react'
import { createStore, patcher, useStore } from '../lib/store'
import { num, oneOf, optionalText, record, records } from '../lib/json'
import { usePageVisible } from '../components/visibility'
import { FLOW_KINDS, FLOW_RESULTS, flowError, parseFlow, type FlowError, type FlowKind, type FlowRecord, type FlowResult } from '../components/box/flows/record'
import { serviceOrigin } from './printer'
import { voFilamentsRequest, VoFilamentsError } from './filament-library-model'

export type FlowSummary = {
  seq: number
  id: string
  start: number
  duration: number
  kind: FlowKind
  slot: number | null
  from: number | null
  result: FlowResult
  filament: string | null
  color: string | null
  print: string | null
  push: number | null
  error: FlowError | null
  /** The whole record is kept. */
  replay: boolean
}
/** One slot's newest loads: its distances from the hub to the toolhead in mm and its loads' seconds, the oldest first. */
export type SlotLoads = { slot: number; loads: number; recovered: number; failed: number; push: number[]; seconds: number[] }
export type FlowFilters = { slot: number | null; kind: FlowKind | null; result: FlowResult | null }

export const NO_FILTERS: FlowFilters = { slot: null, kind: null, result: null }
export const FLOWS_PAGE = 50
// A flow ends without telling the page, so the open tab asks this often.
const REFRESH_MS = 10_000

export function parseFlows(value: unknown): { flows: FlowSummary[]; more: boolean } | null {
  const answer = record(value)
  if (!Array.isArray(answer.flows)) return null
  const flows = records(answer.flows).flatMap((f): FlowSummary[] => {
    const [seq, start, duration] = [num(f.seq), num(f.start), num(f.duration)]
    const [kind, result, id] = [oneOf(FLOW_KINDS, f.kind), oneOf(FLOW_RESULTS, f.result), optionalText(f.id)]
    if (seq == null || start == null || duration == null || !kind || !result || !id) return []
    return [{ seq, id, start, duration, kind, slot: num(f.slot), from: num(f.from_slot), result, filament: optionalText(f.filament), color: optionalText(f.color), print: optionalText(f.print), push: num(f.push), error: flowError(f.error), replay: f.replay === true }]
  })
  return { flows, more: answer.more === true }
}

export function parseLoads(value: unknown): SlotLoads[] {
  const finite = (list: unknown) => (Array.isArray(list) ? list.filter((n): n is number => num(n) != null) : [])
  return Object.entries(record(record(value).slots))
    .map(([slot, s]) => ({ slot: Number(slot), ...record(s) }) as { slot: number } & Record<string, unknown>)
    .filter((s) => Number.isInteger(s.slot))
    .map((s) => ({ slot: s.slot, loads: num(s.loads) ?? 0, recovered: num(s.recovered) ?? 0, failed: num(s.failed) ?? 0, push: finite(s.push), seconds: finite(s.seconds) }))
    .sort((a, b) => a.slot - b.slot)
}

/** The flows shown with the newest page read again: the older ones stay, unless flows between the two weren't read. */
export function withNewest(shown: { flows: FlowSummary[]; more: boolean }, page: { flows: FlowSummary[]; more: boolean }): { flows: FlowSummary[]; more: boolean } {
  const oldest = page.flows.at(-1)?.seq
  if (!page.more || oldest == null || !shown.flows.length || shown.flows[0].seq < oldest) return page
  const older = shown.flows.filter((f) => f.seq < oldest)
  return older.length ? { flows: [...page.flows, ...older], more: shown.more } : page
}

type State = {
  filters: FlowFilters
  /** Null until the printer first answers. */
  flows: FlowSummary[] | null
  more: boolean
  loads: SlotLoads[]
  /** The last read failed. */
  failed: boolean
  loadingMore: boolean
  /** Whether any flow is recorded, null until known. */
  recorded: boolean | null
}
const flowsStore = createStore<State>({ filters: NO_FILTERS, flows: null, more: false, loads: [], failed: false, loadingMore: false, recorded: null })
const patch = patcher(flowsStore)

const request = (path: string) => voFilamentsRequest(`${serviceOrigin()}/vo-filaments/api`, `/flows${path}`)

async function readPage(filters: FlowFilters, before?: number) {
  const query = new URLSearchParams({ limit: String(FLOWS_PAGE) })
  if (before != null) query.set('before', String(before))
  for (const [name, value] of Object.entries(filters)) if (value != null) query.set(name, String(value))
  const page = parseFlows(await request(`?${query}`))
  if (!page) throw new VoFilamentsError(0, 'invalid_response', '')
  return page
}

// The newest flow's number the lengths were read at, so they're read again only after another flow.
let loadsAt: number | null = null
let refreshing: FlowFilters | null = null

/** Reads the newest flows again, and the lengths after a new one. */
export async function refreshFlows() {
  const { filters } = flowsStore.get()
  // A read already on its way for these filters answers this one too.
  if (refreshing === filters) return
  refreshing = filters
  try {
    const page = await readPage(filters)
    const changed = () => flowsStore.get().filters !== filters
    if (changed()) return
    const plain = filters === NO_FILTERS
    flowsStore.set((s) => ({ ...s, ...withNewest({ flows: s.flows ?? [], more: s.more }, page), failed: false, recorded: page.flows.length > 0 || (plain ? false : s.recorded) }))
    // A filtered page doesn't say whether another slot loaded, so its lengths are read each time.
    const newest = plain ? (page.flows[0]?.seq ?? 0) : null
    if (newest == null || newest !== loadsAt) {
      const loads = parseLoads(await request('/lengths'))
      loadsAt = newest
      patch({ loads })
    }
  } catch {
    if (flowsStore.get().filters === filters) patch({ failed: true })
  } finally {
    if (refreshing === filters) refreshing = null
  }
}

export function filterFlows(change: Partial<FlowFilters>) {
  const next = { ...flowsStore.get().filters, ...change }
  const none = Object.values(next).every((v) => v == null)
  patch({ filters: none ? NO_FILTERS : next, flows: null, more: false, failed: false, loadingMore: false })
  void refreshFlows()
}

export async function moreFlows() {
  const { filters, flows, loadingMore } = flowsStore.get()
  const last = flows?.at(-1)
  if (!last || loadingMore) return
  patch({ loadingMore: true })
  try {
    const page = await readPage(filters, last.seq)
    flowsStore.set((s) => {
      if (s.filters !== filters || s.flows?.at(-1)?.seq !== last.seq) return s
      return { ...s, flows: [...s.flows, ...page.flows], more: page.more }
    })
  } finally {
    if (flowsStore.get().filters === filters) patch({ loadingMore: false })
  }
}

/** A flow's record as it's saved to a file, and read. Null when the printer no longer keeps it. */
export async function readFlow(id: string): Promise<{ saved: unknown; flow: FlowRecord } | null> {
  let saved: unknown
  try {
    saved = await request(`/${encodeURIComponent(id)}`)
  } catch (e) {
    if (e instanceof VoFilamentsError && e.status === 404) return null
    throw e
  }
  const flow = parseFlow(saved)
  if (typeof flow === 'string') throw new VoFilamentsError(0, 'invalid_response', '')
  return { saved, flow }
}

export function useFlows<S>(selector: (s: State) => S): S {
  return useStore(flowsStore, selector)
}

/** Keeps the flows current while `open`, and otherwise asks once whether there are any. */
export function useFlowsFeed(open: boolean) {
  const visible = usePageVisible()
  useEffect(() => {
    if (!visible) return
    if (open || flowsStore.get().recorded == null) void refreshFlows()
    if (!open) return
    const timer = setInterval(() => void refreshFlows(), REFRESH_MS)
    return () => clearInterval(timer)
  }, [open, visible])
}
