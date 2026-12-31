import type { ReactNode } from 'react'
import { isLow, type Spool } from './spoolman'

/** The grams left on a spool, amber once it's low, and otherwise in the color of the text around them. */
export function Left({ spool, children }: { spool: Spool | null | undefined; children: ReactNode }) {
  return <span className={isLow(spool) ? 'text-warn' : undefined}>{children}</span>
}
