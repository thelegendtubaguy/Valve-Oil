// Print history, job queue, and timelapse state for the History screen, kept current from Moonraker's notifications
// (notify_history_changed, notify_job_queue_changed, notify_timelapse_event) as Fluidd's history, jobQueue, and
// timelapse stores are.
import { useEffect, useMemo } from 'react'
import { afterKlipperAnswers, client, printer, usePrinter } from './printer'
import { Read, useRead } from './file-cache'
import { rootList, type HistoryJob } from './files'
import { createStore, useStore } from '../lib/store'
import { toast } from '../components/toast'
import { t } from '../i18n'
import type { Job, QueuedJob, QueueState, TimelapseFile, TimelapseSettings, Totals } from '../components/history/logic'

/** Fluidd loads this many recent jobs on connect (Globals.JOB_HISTORY_LOAD); Load all fetches the rest. */
export const HISTORY_LOAD = 100

/** Whether Moonraker loaded a component (history, job_queue, timelapse). */
export function useComponent(name: string): boolean | null {
  return usePrinter((s) => (s.server ? s.server.components.includes(name) : null))
}

// ---------------------------------------------------------------------------------------------------------------
// Recent print history for Home and the file browser (last outcomes, "printed N times"): the newest jobs, read once
// and kept current from notify_history_changed, which carries the job, so a print starting or ending sends nothing.

/** How many of the newest jobs Home and the file browser read. */
export const RECENT_JOBS = 500

const recent = new Read<HistoryJob[]>(async () => {
  await afterKlipperAnswers()
  const r = await client.call<{ jobs: HistoryJob[] }>('server.history.list', { limit: RECENT_JOBS, order: 'desc' })
  return r.jobs
})

/** The kept recent history, for tests. */
export const recentHistory = recent

/** The newest `limit` jobs (up to RECENT_JOBS) while `enabled`: null until read, empty when the read fails. */
export function useHistory(limit = 200, enabled = true): HistoryJob[] | null {
  const s = useRead(recent, enabled)
  return useMemo(() => (s.value ? s.value.slice(0, limit) : s.error ? [] : null), [s.value, s.error, limit])
}

/** The newest `limit` jobs: the kept ones when current, else read. */
export async function recentJobs(limit: number): Promise<HistoryJob[]> {
  const s = recent.get()
  if (s.value && !s.stale && limit <= RECENT_JOBS) return s.value.slice(0, limit)
  try {
    return (await client.call<{ jobs: HistoryJob[] }>('server.history.list', { limit, order: 'desc' })).jobs
  } catch {
    return []
  }
}

const byStart = (a: { start_time: number }, b: { start_time: number }) => b.start_time - a.start_time

/**
 * A job added or updated, newest first. Moonraker's notification has no `exists`: a job already listed keeps its own,
 * and a new one is for a file being printed, which exists.
 */
export function withJob<T extends { job_id: string; start_time: number; exists?: boolean }>(jobs: T[], job: T): T[] {
  const i = jobs.findIndex((j) => j.job_id === job.job_id)
  if (i >= 0) return jobs.map((j, k) => (k === i ? { ...job, exists: job.exists ?? j.exists } : j))
  return [{ ...job, exists: job.exists ?? true }, ...jobs].sort(byStart)
}

/** History changed without a notification (a job's status set by hand), so it's read again. */
export function historyChanged() {
  recent.invalidate()
  historyStale = true
  if (feeds > 0) reloadHistory()
}

// ---------------------------------------------------------------------------------------------------------------
// History screen

type HistoryState = { jobs: Job[]; loaded: boolean; allLoaded: boolean; loading: boolean; totals: Totals | null }
export const history = createStore<HistoryState>({ jobs: [], loaded: false, allLoaded: false, loading: false, totals: null })

export function useHistoryState<S>(selector: (s: HistoryState) => S): S {
  return useStore(history, selector)
}

/** Loads the newest `limit` jobs; 0 loads every job, as Fluidd's Load all does. Taken from the recent jobs when they
 * hold that many and are current. */
export async function loadHistory(limit = HISTORY_LOAD) {
  const kept = recent.get()
  if (limit > 0 && limit <= RECENT_JOBS && kept.value && !kept.stale) {
    const jobs = (kept.value.slice(0, limit) as unknown as Job[]).sort(byStart)
    history.set((s) => ({ ...s, jobs, loaded: true, loading: false, allLoaded: jobs.length < limit }))
    return
  }
  history.set((s) => ({ ...s, loading: true }))
  try {
    const r = await client.call<{ count: number; jobs: Job[] }>('server.history.list', { limit, order: 'desc' })
    const jobs = [...r.jobs].sort(byStart)
    history.set((s) => ({ ...s, jobs, loaded: true, loading: false, allLoaded: limit === 0 || jobs.length < limit }))
  } catch (e) {
    history.set((s) => ({ ...s, loaded: true, loading: false }))
    throw e
  }
}

export async function loadTotals() {
  try {
    const r = await client.call<{ job_totals: Totals }>('server.history.totals')
    history.set((s) => ({ ...s, totals: r.job_totals }))
  } catch {
    history.set((s) => ({ ...s, totals: null }))
  }
}

function upsertJob(job: Job) {
  history.set((s) => ({ ...s, jobs: withJob(s.jobs, job) }))
}

function dropJobs(ids: string[]) {
  const gone = new Set(ids)
  history.set((s) => ({ ...s, jobs: s.jobs.filter((j) => !gone.has(j.job_id)) }))
  recent.patch((jobs) => jobs.filter((j) => !gone.has(j.job_id)))
}

export async function deleteJob(uid: string) {
  const r = await client.call<{ deleted_jobs: string[] }>('server.history.delete_job', { uid })
  dropJobs(r.deleted_jobs)
}

export async function deleteAllJobs() {
  await client.call<{ deleted_jobs: string[] }>('server.history.delete_job', { all: true })
  history.set((s) => ({ ...s, jobs: [], allLoaded: true }))
  recent.patch(() => [])
}

/** Moonraker zeroes the totals; its reply carries only the previous ones. */
export async function resetTotals() {
  await client.call('server.history.reset_totals')
  history.set((s) => ({ ...s, totals: { total_jobs: 0, total_time: 0, total_print_time: 0, total_filament_used: 0, longest_job: 0, longest_print: 0 } }))
}

// ---------------------------------------------------------------------------------------------------------------
// Job queue

type QueueStoreState = { state: QueueState | null; jobs: QueuedJob[]; loaded: boolean }
export const queue = createStore<QueueStoreState>({ state: null, jobs: [], loaded: false })
export const useQueue = <S>(selector: (s: QueueStoreState) => S): S => useStore(queue, selector)

type QueueStatus = { queued_jobs: QueuedJob[]; queue_state: QueueState }
const applyQueue = (r: QueueStatus) => queue.set({ state: r.queue_state, jobs: r.queued_jobs ?? [], loaded: true })

export async function loadQueue() {
  applyQueue(await client.call<QueueStatus>('server.job_queue.status'))
}

export const queueActions = {
  /** Adds files to the end of the queue; with reset, replaces the queue with them (Moonraker API 1.1.0). */
  post: async (filenames: string[], reset = false) => applyQueue(await client.call<QueueStatus>('server.job_queue.post_job', reset ? { filenames, reset: true } : { filenames })),
  remove: async (jobIds: string[]) => applyQueue(await client.call<QueueStatus>('server.job_queue.delete_job', { job_ids: jobIds })),
  clear: async () => applyQueue(await client.call<QueueStatus>('server.job_queue.delete_job', { all: true })),
  pause: async () => applyQueue(await client.call<QueueStatus>('server.job_queue.pause')),
  start: async () => applyQueue(await client.call<QueueStatus>('server.job_queue.start')),
  jump: async (jobId: string) => applyQueue(await client.call<QueueStatus>('server.job_queue.jump', { job_id: jobId })),
}

// ---------------------------------------------------------------------------------------------------------------
// Timelapse

export type RenderStatus =
  | { action: 'render'; status: 'started'; msg: string; framecount: number }
  | { action: 'render'; status: 'running'; progress: number }
  | { action: 'render'; status: 'success'; msg: string; filename: string; printfile: string; previewimage: string }
type LastFrameInfo = { framecount: number; lastframefile: string }
type TimelapseState = { settings: TimelapseSettings | null; lastFrame: LastFrameInfo | null; render: RenderStatus | null }
export const timelapse = createStore<TimelapseState>({ settings: null, lastFrame: null, render: null })
export const useTimelapse = <S>(selector: (s: TimelapseState) => S): S => useStore(timelapse, selector)

export async function loadTimelapse() {
  const [settings, lastFrame] = await Promise.all([client.call<TimelapseSettings>('machine.timelapse.get_settings'), client.call<LastFrameInfo>('machine.timelapse.lastframeinfo').catch(() => null)])
  timelapse.set((s) => ({ ...s, settings, lastFrame }))
}

export async function postTimelapseSettings(settings: Partial<TimelapseSettings>) {
  const r = await client.call<TimelapseSettings>('machine.timelapse.post_settings', settings)
  timelapse.set((s) => ({ ...s, settings: r }))
}

export const renderTimelapse = () => client.call('machine.timelapse.render')
export const saveTimelapseFrames = () => client.call<{ action: 'saveframes'; status?: 'skipped' | 'running' | 'finished'; zipfile?: string }>('machine.timelapse.saveframes')

type TimelapseEvent =
  | { action: 'newframe'; status?: 'error'; frame: string; framefile: string }
  | RenderStatus
  | { action: 'render'; status: 'error'; msg: string; cmd?: string; cmdresponse?: string }
  | { action: string; status?: string }

function onTimelapseEvent(e: TimelapseEvent) {
  if (e.action === 'newframe') {
    const f = e as Extract<TimelapseEvent, { action: 'newframe' }>
    if (f.status === 'error') toast(t('history.timelapse.frame_error'), 'error')
    // A new frame ends whatever render was showing, as in Fluidd's setLastFrame.
    else timelapse.set((s) => ({ ...s, lastFrame: { framecount: parseInt(f.frame), lastframefile: f.framefile }, render: null }))
    return
  }
  if (e.action === 'render') {
    if (e.status === 'error') {
      const r = e as { msg: string; cmdresponse?: string }
      timelapse.set((s) => ({ ...s, render: null }))
      toast(r.msg || t('history.timelapse.render_failed'), 'error')
      return
    }
    if (e.status === 'started' || e.status === 'running' || e.status === 'success') timelapse.set((s) => ({ ...s, render: e as RenderStatus }))
    if (e.status === 'success') toast(t('history.timelapse.rendered'))
  }
}

/** The timelapse folder, kept current from Moonraker's file changes. */
export function useTimelapseFiles(): TimelapseFile[] | null {
  const s = useRead(rootList('timelapse'))
  const list = s.value ?? (s.error ? [] : null)
  return useMemo(() => list && (list as TimelapseFile[]).filter((x) => !x.path.startsWith('.') && !x.path.includes('/.')), [list])
}

// ---------------------------------------------------------------------------------------------------------------
// Wiring. Notifications are taken from the start; what only the History screen shows (its jobs, totals, the queue,
// timelapse settings) is read when it opens, and again on reconnect only while it's open or when it next opens.

let feeds = 0
let historyStale = true
let totalsStale = true
let queueStale = true
let timelapseStale = true

function components() {
  return printer.get().server?.components ?? []
}

function reloadHistory() {
  if (!components().includes('history') || !historyStale) return
  historyStale = false
  const s = history.get()
  loadHistory(s.allLoaded && s.loaded ? 0 : Math.max(HISTORY_LOAD, s.jobs.length)).catch(() => (historyStale = true))
}

function reload() {
  if (printer.get().conn !== 'open' || !printer.get().server) return
  const c = components()
  reloadHistory()
  if (c.includes('history') && totalsStale) {
    totalsStale = false
    loadTotals()
  }
  if (c.includes('job_queue') && queueStale) {
    queueStale = false
    loadQueue().catch(() => (queueStale = true))
  }
  if (c.includes('timelapse') && timelapseStale) {
    timelapseStale = false
    loadTimelapse().catch(() => (timelapseStale = true))
  }
}

client.on('notify_history_changed', (p) => {
  const e = p[0] as { action?: string; job?: Job } | undefined
  const job = e?.job
  if (job && (e.action === 'added' || e.action === 'finished')) {
    recent.patch((jobs) => withJob(jobs, job as unknown as HistoryJob))
    if (history.get().loaded) upsertJob(job)
  } else if (job && e.action === 'deleted') dropJobs([job.job_id])
  else {
    recent.invalidate()
    historyStale = true
  }
  totalsStale = true
  if (feeds > 0) reload()
})
client.on('notify_job_queue_changed', (p) => {
  const e = p[0] as { queue_state?: QueueState; updated_queue?: QueuedJob[] | null } | undefined
  if (!e) return
  queue.set((s) => ({ ...s, loaded: s.loaded || e.updated_queue != null, state: e.queue_state ?? s.state, jobs: e.updated_queue ?? s.jobs }))
})
client.on('notify_timelapse_event', (p) => onTimelapseEvent(p[0] as TimelapseEvent))
// Changes can be missed while disconnected. server.info arrives after the socket opens, naming the components.
let wasOpen = false
printer.subscribe(() => {
  const s = printer.get()
  if (s.conn !== 'open') {
    if (wasOpen) historyStale = totalsStale = queueStale = timelapseStale = true
    wasOpen = false
    return
  }
  wasOpen = true
  if (feeds > 0 && s.server) reload()
})

/** Starts the History screen's reads, for as long as it's open. */
export function useHistoryFeed() {
  useEffect(() => {
    feeds++
    reload()
    return () => {
      feeds--
    }
  }, [])
}
