import type { ReactNode } from 'react'
import { Loader2, Play } from 'lucide-react'

/** What a paused print asks of the operator on its card: why, what to do, the printer's error if any, and the ways on. */
export function PrintAlert({ title, body, note, error, children }: { title: ReactNode; body?: ReactNode; note?: ReactNode; error?: ReactNode; children: ReactNode }) {
  return (
    <div className="tone-warn grid gap-2 rounded-lg px-3 py-2 text-ink">
      <div>
        <div className="font-semibold">{title}</div>
        {body && <div className="text-[12.5px] text-ink-2">{body}</div>}
        {note && <div className="text-[12.5px] text-ink-2">{note}</div>}
      </div>
      {error && <div className="tone-bad rounded-md px-2.5 py-1.5 text-[12.5px]">{error}</div>}
      {children}
    </div>
  )
}

/** A button's icon that carries the print on, and turns while it does. */
export const PlayIcon = ({ busy }: { busy: boolean }) => (busy ? <Loader2 size={14} className="spin flex-none" /> : <Play size={14} className="flex-none" />)
