// How much is left on a slot's spool, wherever spools are kept, for the spool its card draws.
import { useEffect, useMemo } from 'react'
import { record } from '../../lib/json'
import { usePrinter } from '../../state/printer'
import type { Grams } from '../../state/spool-needs'
import { useSlotSpool, useSlotSpools } from './library-store'
import { isSpoolId, slotSpools, spoolLeft, toSpool } from './spoolman'
import { getSpoolman, refreshAssignments, startSlotSpools, useSpoolman } from './store'

/** 0 to 1, or undefined while it isn't known. */
export function useSlotLeft(slot: number): number | undefined {
  const held = useSlotSpool(slot)?.spool
  const server = usePrinter(({ status: { vo_spool_library: spools } }) => {
    const id = spools?.place === 'spoolman' ? record(spools.spools)[`slot${slot}`] : null
    return isSpoolId(id) ? id : null
  })
  const onServer = server != null
  useEffect(() => (onServer ? startSlotSpools() : undefined), [onServer])
  useEffect(() => {
    if (server != null && !getSpoolman().spools.some((x) => x.id === server)) refreshAssignments()
  }, [server])
  const row = useSpoolman((s) => (onServer ? s.spools.find((x) => x.id === server) : undefined))
  return spoolLeft(held ?? (row && toSpool(row)))
}

/** The grams left on each slot's spool, only where they're known, wherever spools are kept. */
export function useSlotGrams(): Grams {
  const kept = useSlotSpools()
  const status = usePrinter((s) => (s.status.vo_spool_library?.place === 'spoolman' ? s.status.vo_spool_library : undefined))
  const onServer = status != null
  useEffect(() => (onServer ? startSlotSpools() : undefined), [onServer])
  const rows = useSpoolman((s) => (onServer ? s.spools : undefined))
  return useMemo(() => {
    const out: Grams = {}
    const put = (slot: number, grams: number | null | undefined) => {
      if (grams != null) out[slot] = Math.max(0, grams)
    }
    for (const [slot, spool] of kept) put(slot, spool.remaining_weight)
    for (const [slot, id] of slotSpools(status, 'spoolman')?.spools ?? []) {
      const row = rows?.find((r) => r.id === id)
      put(slot, row && toSpool(row).remaining_weight)
    }
    return out
  }, [kept, status, rows])
}
