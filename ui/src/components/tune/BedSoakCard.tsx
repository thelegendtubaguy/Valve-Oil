import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ArrowLeft, Flame, Square } from 'lucide-react'
import { Card, Segmented, Spinner, confirm } from '../ui'
import { attempt } from '../toast'
import { client, printer, useObject } from '../../state/printer'
import { BED_SOAK_FOLDER, BED_SOAK_ROOT, parseBedSoakFilename, parseBedSoakRun, wantedBedSoakRunPaths, type BedSoakRun, type BedSoakTemp, type VoBedSoakState } from '../../qidi/vo-bed-soak'
import { BedSoakSetup } from './BedSoakSetup'
import { BedSoakRunView, chamberTemp } from './BedSoakRun'
import { BedSoakPastRuns, type BedSoakRunEntry } from './BedSoakPastRuns'
import { t } from '../../i18n'
import { HelpTip } from './HelpTip'
import { folders, useFolder } from './tune-dirs'

export type CachedRun = { modified: number; run: BedSoakRun | null }
export type ListedRun = { filename: string; modified: number }
const RUN_BATCH = 4

/**
 * Parsed runs by path, with the listed modification time of the copy read. They're kept for the page's life, so going
 * back to the Bed tab reads only runs that are new or changed since.
 */
export const soakRuns = new Map<string, CachedRun>()

/**
 * The listed runs to read: those with no kept copy or an older one. The run being written is left to the live
 * effect, which reads it as each mesh is reported.
 */
export function runsToRead(files: ListedRun[], kept: ReadonlyMap<string, CachedRun>, liveFile: string | null): ListedRun[] {
  return files.filter((f) => {
    const path = `${BED_SOAK_FOLDER}/${f.filename}`
    return path !== liveFile && kept.get(path)?.modified !== f.modified
  })
}

/** Forgets kept runs that are no longer listed, except the run being written, which may not be listed yet. */
export function pruneRuns(kept: Map<string, CachedRun>, files: ListedRun[], liveFile: string | null) {
  const listed = new Set(files.map((f) => `${BED_SOAK_FOLDER}/${f.filename}`))
  for (const path of [...kept.keys()]) if (path !== liveFile && !listed.has(path)) kept.delete(path)
}

/** Reads the archive without making one request per saved run at once. */
export async function loadRunBatches(files: ListedRun[], load: (file: ListedRun) => Promise<void>): Promise<void> {
  for (let i = 0; i < files.length; i += RUN_BATCH) await Promise.all(files.slice(i, i + RUN_BATCH).map(load))
}

/**
 * A run file. The run being written changes with every mesh, so it's never taken from the browser's cache; a saved
 * run is checked with Moonraker first, which answers unchanged without sending it again.
 */
async function readRun(path: string, live: boolean): Promise<BedSoakRun | null> {
  const r = await fetch(client.fileUrl(BED_SOAK_ROOT, path), { cache: live ? 'no-store' : 'no-cache' })
  if (!r.ok) throw new Error(`${r.status}`)
  return parseBedSoakRun(await r.text())
}

export function createRunLoader(
  read: (path: string, live: boolean) => Promise<BedSoakRun | null>,
  loaded: (path: string, kept: CachedRun) => void,
) {
  const loading = new Set<string>()
  const reload = new Map<string, { modified: number; live: boolean }>()
  const load = async (path: string, modified: number, live: boolean): Promise<void> => {
    if (loading.has(path)) {
      reload.set(path, { modified, live })
      return
    }
    loading.add(path)
    try {
      loaded(path, { modified, run: await read(path, live) })
    } catch {
      // Not readable yet; the next change tries again
    } finally {
      loading.delete(path)
    }
    const next = reload.get(path)
    if (next) {
      reload.delete(path)
      await load(path, next.modified, next.live)
    }
  }
  return load
}

/** The fork's Bed soak card: setup or the run in progress, and past runs. */
export function BedSoakCard() {
  const status = useObject('vo_bed_soak') as unknown as VoBedSoakState
  const listed = useFolder(BED_SOAK_ROOT, BED_SOAK_FOLDER).files
  const [tab, setTab] = useState<'run' | 'past'>('run')
  // The ended run whose results were put away with New test
  const [dismissed, setDismissed] = useState<string | null>(null)
  // The past run open in the Past runs tab
  const [opened, setOpened] = useState<string | null>(null)
  const files = useMemo<ListedRun[]>(() => (listed ?? []).filter((f) => f.name.endsWith('.jsonl')).map((f) => ({ filename: f.name, modified: f.modified })), [listed])
  const filesRef = useRef(files)
  filesRef.current = files
  const [runs, setRuns] = useState<Record<string, CachedRun | undefined>>(() => Object.fromEntries(soakRuns))
  const [liveTemps, setLiveTemps] = useState<BedSoakTemp[]>([])
  const [stopping, setStopping] = useState(false)
  const runsRef = useRef(runs)
  runsRef.current = runs

  const running = status.state === 'running'
  const showSetup = !running && (status.state === 'idle' || !status.file || dismissed === status.file)

  const refreshList = useCallback(() => folders.refresh(BED_SOAK_ROOT, BED_SOAK_FOLDER), [])

  const loadRun = useMemo(
    () =>
      createRunLoader(readRun, (path, kept) => {
        soakRuns.set(path, kept)
        setRuns((r) => ({ ...r, [path]: kept }))
      }),
    [],
  )

  // The folder is listed again as runs are written and deleted, and when a run starts or ends.
  const shownFile = useRef(status.file)
  useEffect(() => {
    if (shownFile.current === status.file) return
    shownFile.current = status.file
    refreshList()
  }, [refreshList, status.file])

  // Read only the newest run for each setup target until Past runs asks for the archive. The live run is read by the
  // status effect below, including before Moonraker lists it.
  const liveFile = running ? status.file || null : null
  const wantedPaths = useMemo(() => new Set(wantedBedSoakRunPaths(files, tab === 'past', liveFile || '')), [files, tab, liveFile])
  useEffect(() => {
    if (listed == null) return
    pruneRuns(soakRuns, files, liveFile)
    const wanted = files.filter((f) => wantedPaths.has(`${BED_SOAK_FOLDER}/${f.filename}`))
    void loadRunBatches(runsToRead(wanted, soakRuns, liveFile), (f) => loadRun(`${BED_SOAK_FOLDER}/${f.filename}`, f.modified, false))
  }, [listed, files, liveFile, wantedPaths, loadRun])

  const entries: BedSoakRunEntry[] = useMemo(
    () =>
      files
        .map((f) => {
          const path = `${BED_SOAK_FOLDER}/${f.filename}`
          const parsed = parseBedSoakFilename(f.filename)
          return { path, filename: f.filename, started: parsed?.started ?? f.modified, bed: parsed?.bed ?? 0, chamber: parsed?.chamber ?? null, run: runs[path]?.run ?? null }
        })
        .sort((a, b) => b.filename.localeCompare(a.filename)),
    [files, runs],
  )
  useEffect(() => {
    if (opened && !entries.some((e) => e.path === opened)) setOpened(null)
  }, [entries, opened])

  // The live status carries no grids, so read the run file each time it reports a new mesh. Klipper may report the
  // mesh before the file has it, so try again a few times.
  const liveKey = [status.file, status.meshes, status.state, status.problems?.jumps].join('|')
  useEffect(() => {
    const file = status.file
    if (!file) return
    let tries = 0
    let timer: ReturnType<typeof setTimeout>
    const attemptLoad = async () => {
      // Kept as of the listing before the read, so a later listing showing a newer write reads it again.
      const listedAt = filesRef.current.find((f) => `${BED_SOAK_FOLDER}/${f.filename}` === file)?.modified ?? NaN
      await loadRun(file, listedAt, true)
      const run = runsRef.current[file]?.run
      if ((run == null || run.meshes.length < status.meshes) && tries++ < 5) timer = setTimeout(attemptLoad, 2000)
    }
    timer = setTimeout(attemptLoad, 300)
    return () => clearTimeout(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [liveKey, loadRun])

  useEffect(() => setLiveTemps([]), [status.file])
  useEffect(() => {
    if (running) (setTab('run'), setDismissed(null))
  }, [running])

  const liveRun = status.file ? (runs[status.file]?.run ?? null) : null

  // Temperatures since the run file's last mesh, sampled as the test reports its time
  useEffect(() => {
    const elapsed = status.elapsed
    if (!running || elapsed == null) return
    const temps = liveRun?.temps ?? []
    const last = temps.length ? temps[temps.length - 1][0] : -Infinity
    // Read from the store here, so the card doesn't render again on every temperature update.
    const st = printer.get()
    const bedNow = st.status.heater_bed?.temperature as number | undefined
    const chamberNow = chamberTemp(st)
    setLiveTemps((t) => [...t.filter((s) => s[0] > last && s[0] < elapsed), [elapsed, bedNow ?? null, chamberNow ?? null]])
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [status.elapsed])

  const setupRuns = useMemo(() => entries.filter((e): e is BedSoakRunEntry & { run: BedSoakRun } => e.run != null).map((e) => ({ started: e.run.settings.started || e.started, run: e.run })), [entries])
  const openedEntry = opened ? entries.find((e) => e.path === opened) : undefined

  const stop = async () => {
    if (!(await confirm({ title: t('tune.soak.stop_title'), body: t('tune.soak.stop_body'), confirm: t('tune.soak.stop'), danger: true }))) return
    setStopping(true)
    await attempt(() => client.call('printer.vo_bed_soak.stop'))
    setStopping(false)
  }

  if (!status.state) return null

  const action = running && tab === 'run' ? (
    <button className="btn btn-sm btn-danger" disabled={status.stop_requested || stopping} onClick={stop}>
      {stopping ? <Spinner size={12} /> : <Square size={12} />} {t('tune.soak.stop')}
    </button>
  ) : tab === 'run' && !showSetup ? (
    <button className="btn btn-sm" onClick={() => setDismissed(status.file)}>
      {t('tune.soak.new_test')}
    </button>
  ) : tab === 'past' && openedEntry ? (
    <button className="btn btn-sm" onClick={() => setOpened(null)}>
      <ArrowLeft size={13} /> {t('common.back')}
    </button>
  ) : null

  return (
    <Card>
      <div className="mb-3.5 flex flex-wrap items-center gap-2">
        <Flame size={15} className="text-accent-ink" />
        <Segmented
          label={t('tune.soak.title')}
          value={tab}
          onChange={setTab}
          options={[
            { value: 'run', label: t('tune.soak.title') },
            { value: 'past', label: t('tune.soak.past_runs', { n: entries.length }) },
          ]}
        />
        <HelpTip topic="soak" />
        <span className="flex-1" />
        {action}
      </div>
      {tab === 'run' && (
        <>
          <p className="mt-0 mb-3.5 max-w-[80ch] text-[12.5px] text-ink-3">
            {t('tune.soak.intro')}
          </p>
          {showSetup ? <BedSoakSetup status={status} runs={setupRuns} /> : <BedSoakRunView run={liveRun} status={status} live={running} liveTemps={liveTemps} file={status.file} />}
        </>
      )}
      {tab === 'past' &&
        (openedEntry ? (
          <BedSoakRunView run={openedEntry.run} file={openedEntry.path} />
        ) : (
          <BedSoakPastRuns entries={entries} liveFile={running ? status.file : ''} onOpen={setOpened} onDeleted={refreshList} />
        ))}
    </Card>
  )
}
