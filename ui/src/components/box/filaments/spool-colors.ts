// The colors of the operator's spools, by filament library ID, for the Filaments page. The printer's own library answers
// them all at once, so no spool is read for them. A Spoolman server's spools are read, and each counts for the filament
// a slot given it gets.
import { useEffect } from 'react'
import { isRecord, strings } from '../../../lib/json'
import { createStore, useStore } from '../../../lib/store'
import type { QidiFilament } from '../../../qidi/qidi-box'
import { filamentLists } from '../../../state/filament-library'
import { client, usePrinter } from '../../../state/printer'
import { useSpoolPlace } from '../../spoolman/library-store'
import { libraryProxy } from '../../spoolman/proxy'
import { DEFAULT_SORT, selectableSpools, spoolChange, toSpool, type RawSpool } from '../../spoolman/spoolman'
import { getSpoolman, startSpoolman, useSpoolman } from '../../spoolman/store'
import { spoolFilament } from '../filament-choices'

type Colors = ReadonlyMap<string, readonly string[]>
const EMPTY: Colors = new Map()
const store = createStore<Colors | null>(null)

let reading = 0
async function read() {
  const mine = ++reading
  // Without an answer the page has what it had, or no colors.
  const answer = await libraryProxy('GET', '/v1/color').catch(() => null)
  if (mine !== reading) return
  if (isRecord(answer)) store.set(new Map(Object.entries(answer).map(([id, colors]) => [id, strings(colors)])))
  else if (!store.get()) store.set(EMPTY)
}

// What each spool that changed since was last seen with.
const seen = new Map<number, string>()

/** Whether a changed spool can change the colors. A print changes its spool's weight every few seconds, which can't. */
function changes(event: unknown) {
  const change = spoolChange(event)
  if (!change) return false
  const { id, spool } = change
  if (!spool) return seen.delete(id), true
  const { external_id, color_hex, multi_color_hexes } = spool.filament
  // An untagged spool is listed once it has a weight.
  const now = [external_id, color_hex, multi_color_hexes, spool.initial_weight != null].join()
  if (seen.get(id) === now) return false
  seen.set(id, now)
  return true
}

/** The colors of a Spoolman server's unarchived spools, the last used first. */
export function serverColors(spools: readonly RawSpool[], database: readonly QidiFilament[]): Colors {
  const out = new Map<string, string[]>()
  for (const spool of selectableSpools(spools.map(toSpool), '', null, { ...DEFAULT_SORT, desc: true })) {
    const id = spoolFilament(database, { filamentId: null }, spool)?.filament
    // Spoolman can keep a color's opacity after it.
    const colors = (spool.filament.colors ?? []).map((color) => color.slice(0, 7).toUpperCase())
    if (id) out.set(id, [...new Set([...(out.get(id) ?? []), ...colors])])
  }
  return out
}

const server = createStore<Colors | null>(null)

/** Works them out again, keeping the last while Spoolman can't be read. A print's use of a spool changes none. */
function readServer() {
  const { spools, connected, failed } = getSpoolman()
  const { database } = filamentLists.get()
  if (connected && database) {
    const colors = serverColors(spools, database)
    if (JSON.stringify([...colors]) !== JSON.stringify([...(server.get() ?? [])]) || !server.get()) server.set(colors)
  } else if (failed && !server.get()) server.set(EMPTY)
}

/** The colors, null while spools are kept nowhere, and undefined until they have been read. */
export function useSpoolColors(): Colors | null | undefined {
  const place = useSpoolPlace()
  const connected = usePrinter((s) => (s.conn === 'open' ? s.server : null))
  const kept = place === 'library'
  const own = useStore(store, (s) => s, Object.is)
  const theirs = useStore(server, (s) => s, Object.is)
  const spools = useSpoolman((s) => (place === 'spoolman' ? s : null))
  const database = useStore(filamentLists, (l) => l.database)
  useEffect(() => {
    if (!kept || !connected) return
    void read()
    const off = client.on('notify_vo_spool_library_changed', ([event]) => {
      if (changes(event)) void read()
    })
    return () => void off()
  }, [kept, connected])
  useEffect(() => (place === 'spoolman' ? startSpoolman() : undefined), [place])
  useEffect(() => {
    if (spools) readServer()
  }, [spools, database])
  return place ? ((kept ? own : theirs) ?? undefined) : null
}
