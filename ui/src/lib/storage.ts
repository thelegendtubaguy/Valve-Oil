import { local, saveLocal, type KeptStorage } from './page'

// Browser storage under keys Valve Oil UI has renamed. A value saved under the old key moves to the new one the first
// time it's read, so operators keep what they saved (closed update results, an update in progress) across the rename.

/**
 * The value under `key`. When there is none, the value under `oldKey` is moved to `key` and returned. Throws only when
 * the browser refuses to read storage; if it refuses the move, the old value is still returned.
 */
export function getRenamedItem(storage: KeptStorage, key: string, oldKey: string): string | null {
  const value = storage.getItem(key)
  if (value !== null) return value
  const old = storage.getItem(oldKey)
  if (old === null) return null
  try {
    storage.setItem(key, old)
    storage.removeItem(oldKey)
  } catch {
    // Private browsing can refuse storage; the old value still counts for this page.
  }
  return old
}

/** A list of ids kept as JSON in this browser under `key`, or under `oldKey` before a rename; empty when there's none or it can't be read. */
export function readIdList(key: string, oldKey = key): string[] {
  try {
    const value: unknown = JSON.parse(getRenamedItem(local, key, oldKey) ?? '[]')
    return Array.isArray(value) ? value.filter((id): id is string => typeof id === 'string') : []
  } catch {
    return []
  }
}

/** `ids` with `id` added, keeping the newest `kept`, and saved under `key`; null when `id` is there already. */
export function withId(ids: string[], id: string, kept: number, key: string): string[] | null {
  if (ids.includes(id)) return null
  const next = [...ids, id].slice(-kept)
  saveLocal(key, JSON.stringify(next))
  return next
}
