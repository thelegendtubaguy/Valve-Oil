// The spools the Box's slots and the external spool have from the printer's library, for the Box and External spool
// cards. Only these are read, by number, and Moonraker sends their changes. The library can hold any number of spools,
// so nothing here reads the rest (SpoolList.tsx reads a page at a time).
import { useEffect, useEffectEvent, useMemo, useState } from 'react'
import { createStore, patcher, useStore } from '../../lib/store'
import { record } from '../../lib/json'
import { client, printer, runGcode, usePrinter, type PrinterState } from '../../state/printer'
import { t } from '../../i18n'
import { onPageShown } from '../visibility'
import { isSpool, isSpoolId, slotSpools, spoolChange, toSpool, type Spool, type SpoolPlace } from './spoolman'
import { libraryProxy } from './proxy'

type LibraryState = {
  /** The library doesn't answer, so the slots show nothing of it. */
  down: boolean
  /** By number. Null is one the library has deleted. */
  spools: ReadonlyMap<number, Spool | null>
}

/** Whether this printer keeps its own spools. */
export const useSpoolsKept = () => usePrinter(inLibrary)

/** Where the spools the Spools page shows are kept, or null while they're kept nowhere. */
export const useSpoolPlace = () => usePrinter((s): SpoolPlace | null => (inLibrary(s) ? 'library' : onServer(s) ? 'spoolman' : null))

const store = createStore<LibraryState>({ down: false, spools: new Map() })
const patch = patcher(store)

/** Klipper's slots hold the library's spools, and Moonraker, once it has said what it runs, runs the library. */
const inLibrary = (s: PrinterState) => s.status.vo_spool_library?.place === 'library' && (!s.server || s.server.components.includes('vo_spool_library'))

/** Moonraker has its Spoolman component, or until it has said what it runs, Klipper's slots hold a Spoolman server's spools. */
const onServer = (s: PrinterState) => (s.server ? s.server.components.includes('spoolman') : s.status.vo_spool_library?.place === 'spoolman')

/** A slot's spool in the library: its number, null without one, or undefined while spools aren't kept there. */
function slotSpoolId(s: PrinterState, slot: number) {
  if (!inLibrary(s)) return undefined
  const id = record(s.status.vo_spool_library.spools)[`slot${slot}`]
  return isSpoolId(id) ? id : null
}

/** Moonraker is there and runs the library, so its spools can be read. */
const online = (s: PrinterState) => s.conn === 'open' && s.server != null && inLibrary(s)

const put = (id: number, spool: Spool | null) => patch({ spools: new Map(store.get().spools).set(id, spool) })

// The read under way for each spool. A later read or a change replaces it, and its answer is then ignored.
const reads = new Map<number, object>()

async function read(id: number) {
  const turn = {}
  reads.set(id, turn)
  try {
    const spool = await libraryProxy('GET', `/v1/spool/${id}`)
    if (reads.get(id) !== turn) return
    put(id, isSpool(spool) && spool.id === id ? toSpool(spool) : null)
    patch({ down: false })
  } catch {
    // Without Moonraker the slots keep what they showed, as the rest of the page does.
    if (reads.get(id) === turn && printer.get().conn === 'open') patch({ down: true })
  } finally {
    if (reads.get(id) === turn) reads.delete(id)
  }
}

/** Reads the slots' spools: all of them again, or those not read yet, forgetting any no slot has now. */
function readSlots(again: boolean) {
  const s = printer.get()
  if (!online(s)) return
  const ids = new Set(slotSpools(s.status.vo_spool_library, 'library')?.spools.values())
  const { spools } = store.get()
  for (const id of reads.keys()) if (!ids.has(id)) reads.delete(id)
  if ([...spools.keys()].some((id) => !ids.has(id))) patch({ spools: new Map([...spools].filter(([id]) => ids.has(id))) })
  for (const id of ids) if (again || (!spools.has(id) && !reads.has(id))) void read(id)
}

let link = 0
/** Asks whether Moonraker reaches the library, then reads the slots' spools. */
async function connect() {
  const mine = ++link
  if (!online(printer.get())) return
  const status = await client.call<{ spoolman_connected?: unknown }>('server.spoolman.status').catch(() => null)
  if (mine !== link) return
  if (status?.spoolman_connected === false) return patch({ down: true })
  patch({ down: false })
  readSlots(true)
}

function changed(event: unknown) {
  const change = spoolChange(event)
  if (!change) return
  // It answers again.
  if (store.get().down) return void connect()
  const { id, spool } = change
  if (!store.get().spools.has(id) && !reads.has(id)) return
  reads.delete(id)
  put(id, spool && toSpool(spool))
}

let users = 0
let unsubscribe: () => void
function start() {
  if (++users === 1) {
    let { server } = printer.get()
    let status = printer.get().status.vo_spool_library
    const off = [
      printer.subscribe(() => {
        const s = printer.get()
        // A new connection to Moonraker can have missed changes.
        const linked = s.server !== server
        if (!linked && s.status.vo_spool_library === status) return
        const place = status?.place
        server = s.server
        status = s.status.vo_spool_library
        if (linked || status?.place !== place) void connect()
        else readSlots(false)
      }),
      onPageShown(() => {
        if (store.get().down) void connect()
      }),
      client.on('notify_vo_spool_library_changed', ([event]) => changed(event)),
      client.on('notify_spoolman_status_changed', ([data]) => {
        if (record(data).spoolman_connected !== false) return void connect()
        link++
        patch({ down: true })
      }),
    ]
    unsubscribe = () => off.forEach((stop) => stop())
    void connect()
  }
  return () => {
    if (--users === 0) unsubscribe()
  }
}

/** `spool` is undefined until it has been read, and null without one or once it's deleted. */
export type SlotSpoolState = { id: number | null; spool: Spool | null | undefined }

/** A slot's spool in the printer's library, or null while spools aren't kept there, the library doesn't answer, or there's no slot. */
export function useSlotSpool(slot: number | null): SlotSpoolState | null {
  useEffect(start, [])
  const id = usePrinter((s) => (slot == null ? undefined : slotSpoolId(s, slot)))
  const down = useStore(store, (s) => s.down)
  const spool = useStore(store, (s) => (id == null ? null : s.spools.get(id)))
  return id === undefined || down ? null : { id, spool }
}

/** Every slot's spool in the printer's library that has been read, by slot. */
export function useSlotSpools(): ReadonlyMap<number, Spool> {
  useEffect(start, [])
  const status = usePrinter((s) => (inLibrary(s) ? s.status.vo_spool_library : undefined))
  const { down, spools } = useStore(store, (s) => s)
  return useMemo(() => {
    const out = new Map<number, Spool>()
    if (!down) for (const [slot, id] of slotSpools(status, 'library')?.spools ?? []) if (spools.get(id)) out.set(slot, spools.get(id)!)
    return out
  }, [status, down, spools])
}

/** The slot each spool of the library is in, by the spool's number. */
export function useSpoolSlots(): ReadonlyMap<number, number> {
  const status = usePrinter((s) => s.status.vo_spool_library)
  return useMemo(() => new Map([...(slotSpools(status, 'library')?.spools ?? [])].map(([slot, id]) => [id, slot])), [status])
}

/** A spool opened from the list of them, as it changes. `onDeleted` is called once it's deleted, here or elsewhere. */
export function useOpenSpool(spool: Spool | null, onDeleted: () => void): Spool | null {
  const [latest, setLatest] = useState(spool)
  const id = spool?.id
  const take = useEffectEvent((now: unknown) => (now === null ? onDeleted() : isSpool(now) && setLatest(toSpool(now))))
  useEffect(() => {
    if (id == null) return
    let { server } = printer.get()
    let closed = false
    const off = [
      client.on('notify_vo_spool_library_changed', ([event]) => {
        const change = spoolChange(event)
        if (change?.id === id) take(change.spool)
      }),
      printer.subscribe(() => {
        if (printer.get().server === server) return
        server = printer.get().server
        // A new connection to Moonraker can have missed changes.
        if (!server) return
        libraryProxy('GET', `/v1/spool/${id}`).then(
          (now) => closed || take(now),
          () => {},
        )
      }),
    ]
    return () => {
      closed = true
      off.forEach((stop) => stop())
    }
  }, [id])
  return latest
}

const ANSWER_MS = 10_000

/**
 * Sends a command that gives a slot another spool, and waits for the slot to have it: `wanted`, or any other than now.
 * Klipper answers before the library does, so 10 seconds without a change is a failure.
 */
export async function changeSlotSpool(slot: number, command: string, wanted?: number) {
  const now = () => slotSpoolId(printer.get(), slot)
  const before = now()
  const done = () => (wanted != null ? now() === wanted : now() != null && now() !== before)
  let off = () => {}
  let timer: ReturnType<typeof setTimeout> | undefined
  try {
    const changed = new Promise<void>((resolve) => (off = printer.subscribe(() => done() && resolve())))
    await runGcode(command)
    const late = new Promise<never>((_, reject) => (timer = setTimeout(() => reject(new Error(t('spoolman.library.no_answer'))), ANSWER_MS)))
    if (!done()) await Promise.race([changed, late])
  } finally {
    off()
    clearTimeout(timer)
  }
}

const deleted = () => new Error(t('spoolman.library.deleted'))

/** Saves a spool's weights. Throws the library's reason when it refuses, or that the spool was deleted. */
export async function saveWeights(id: number, body: { initial_weight?: number; remaining_weight?: number }) {
  const spool = await libraryProxy('PATCH', `/v1/spool/${id}`, { body })
  if (spool === null) throw deleted()
  changed({ resource: 'spool', type: 'updated', payload: spool })
}

/** Deletes a spool for good. Moonraker has Klipper take it off its slot. */
export async function deleteSpool(id: number) {
  if ((await libraryProxy('DELETE', `/v1/spool/${id}`)) === null) throw deleted()
  changed({ resource: 'spool', type: 'deleted', payload: { id } })
}
