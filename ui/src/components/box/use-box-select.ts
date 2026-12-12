import { useEffect } from 'react'
import { shallowEqual, useStore } from '../../lib/store'
import { printer } from '../../state/printer'
import { deriveBox, ensureFilamentLists, filamentLists, type BoxState } from '../../state/box'

/**
 * One value from the Box's state, for a component that shows only that. It re-renders when the value changes, not on
 * every printer update as `useBox()` does. The value is compared shallowly, so return a number, a string, or a flat
 * array of them.
 */
export function useBoxSelect<T>(pick: (box: BoxState) => T, equal?: (a: T, b: T) => boolean): T
/** With no `pick`, nothing is derived and the value is undefined, for a component that has a Box value only sometimes. */
export function useBoxSelect<T>(pick: ((box: BoxState) => T) | null, equal?: (a: T, b: T) => boolean): T | undefined
export function useBoxSelect<T>(pick: ((box: BoxState) => T) | null, equal: (a: T, b: T) => boolean = shallowEqual): T | undefined {
  const lists = useStore(filamentLists, (l) => l)
  // As useBox(): QIDI's filament lists, which set the slots' names and heat limits, are read once a Box is there.
  const wanted = useStore(printer, (s) => pick != null && s.klippy === 'ready' && (Number(s.status.save_variables?.variables?.box_count ?? 0) > 0 || s.status.multi_color_controller != null))
  useEffect(() => {
    if (wanted) ensureFilamentLists()
  }, [wanted])
  return useStore(printer, (s) => (pick ? pick(deriveBox(s, lists)) : undefined), equal as (a: T | undefined, b: T | undefined) => boolean)
}
