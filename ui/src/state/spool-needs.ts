// Whether the loaded spools hold enough for the running print and every queued one, for the short spool warning. The
// prints are worked through in order, so two of them can't both count one spool. Klipper says which slots a print goes
// on to by itself at a runout (`takes_over`). The VO screen has the same in Rust (`data/spool_needs.rs`), and both run
// spool-needs.cases.json.

/** Grams of filament by slot. */
export type Grams = Record<number, number>

export type SpoolState = {
  /** What's left on each slot's spool, only where it's known. */
  left: Grams
  /** The slots a print goes on to by itself when a slot runs out, in order. */
  takesOver: Record<number, number[]>
}

/** Prints of one file: the grams one copy takes from each slot, null where the file doesn't say. */
export type Need = { copies: number; grams: Record<number, number | null> }

export type SlotNeed = {
  slot: number
  /** The slot and those that take over from it, all with a known weight. */
  spools: number[]
  /** Grams on `spools` now, all prints ahead still to come. */
  left: number
  /** Grams the running print and the prints ahead still take from `spools`. */
  ahead: number
  /** Grams every copy takes. */
  need: number
  /** How many copies there is enough for. */
  enough: number
}

export type NeedResult = {
  /** The slots whose spools end before the last copy does. */
  short: SlotNeed[]
  /** The slots whose own spool ends before the first copy does, and the slot the print then goes on to by itself. */
  takeovers: { slot: number; to: number; left: number; need: number }[]
}

/** Below this many grams nothing is said, as a weight is never that exact. */
const EXACT = 0.5

/**
 * What each of `needs` is short of, in the order they print, the running print first with what it still needs. Nothing
 * is said about a slot when a spool it would use has no known weight, or a print ahead takes an unknown amount from one.
 */
export function spoolNeeds({ left, takesOver }: SpoolState, needs: Need[]): NeedResult[] {
  const now: Record<number, number | null> = { ...left }
  // What prints ahead wanted from a slot's spools and won't find on them.
  const owed: Grams = {}
  const chain = (slot: number) => [slot, ...(takesOver[slot] ?? [])]
  return needs.map(({ copies, grams }) => {
    const result: NeedResult = { short: [], takeovers: [] }
    for (const [key, one] of Object.entries(grams)) {
      const slot = Number(key)
      const spools = chain(slot)
      if (one == null) {
        // Nobody knows what is left on them after this print.
        for (const s of spools) now[s] = null
        continue
      }
      if (one <= 0) continue
      const own = now[slot]
      if (own != null && own + EXACT < one && spools.length > 1) result.takeovers.push({ slot, to: spools[1], left: own, need: one })
      const need = one * copies
      let rest = need
      for (const s of spools) {
        const has = now[s]
        if (rest <= 0) break
        if (has == null) {
          // A spool without a known weight takes the rest, and may be used up.
          now[s] = null
          rest = -1
          break
        }
        const take = Math.min(has, rest)
        now[s] = has - take
        rest -= take
      }
      if (rest <= EXACT) continue
      const total = spools.reduce((sum, s) => sum + (left[s] ?? 0), 0)
      const had = need - rest
      const missing = spools.reduce((sum, s) => sum + (owed[s] ?? 0), 0)
      result.short.push({ slot, spools, left: total, ahead: total - had + missing, need, enough: Math.floor((had + EXACT) / one) })
      owed[slot] = (owed[slot] ?? 0) + rest
    }
    return result
  })
}

type WeightMeta = { filament_weights?: unknown; filament_weight_total?: unknown }

/**
 * The grams one copy takes from each slot: the file's weight for each tool, or its whole weight when one tool prints
 * all of it. Tools that share a slot add up. A tool without a slot is left out.
 */
export function gramsBySlot(meta: WeightMeta | null | undefined, slots: Record<number, number | null>): Record<number, number | null> {
  const tools = Object.keys(slots).map(Number)
  const weights = Array.isArray(meta?.filament_weights) ? meta.filament_weights : []
  const known = (value: unknown) => (typeof value === 'number' && Number.isFinite(value) && value >= 0 ? value : null)
  const out: Record<number, number | null> = {}
  for (const tool of tools) {
    const slot = slots[tool]
    if (slot == null) continue
    const one = known(weights[tool]) ?? (tools.length === 1 ? known(meta?.filament_weight_total) : null)
    const sum = slot in out ? out[slot] : 0
    out[slot] = one == null || sum == null ? null : sum + one
  }
  return out
}
