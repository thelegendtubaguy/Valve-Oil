// A job's progress and log, shared by Settings → Add-ons and System → Updates. Apart from Add-ons so the Updates
// screen, which loads with the first page, doesn't bring the add-ons' settings with it.
import { useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { ChevronDown } from 'lucide-react'

/** A job's progress or result, then its log behind a button; the log opens by itself when the job fails. */
export function JobView({ id, failed, log, show, hide, children }: { id: string; failed: boolean; log: string[]; show: string; hide: string; children: ReactNode }) {
  // null follows the job: the log opens by itself when the job fails.
  const [showLog, setShowLog] = useState<boolean | null>(null)
  const [shownId, setShownId] = useState(id)
  if (id !== shownId) {
    setShownId(id)
    setShowLog(null)
  }
  const logVisible = showLog ?? failed
  return (
    <div className="grid grid-cols-1 gap-1.5">
      {children}
      {log.length > 0 && (
        <>
          <button className="btn btn-sm btn-ghost justify-self-start px-1.5!" onClick={() => setShowLog(!logVisible)}>
            <ChevronDown size={14} className={logVisible ? 'rotate-180' : ''} />
            {logVisible ? hide : show}
          </button>
          {logVisible && <Log lines={log} />}
        </>
      )}
    </div>
  )
}

/** A running job: what it's doing over a moving bar, then any more it says. */
export function RunningBox({ title, children }: { title: ReactNode; children?: ReactNode }) {
  return (
    <div className="grid grid-cols-1 gap-1.5 rounded-lg well px-3 py-2.5">
      <div className="font-medium">{title}</div>
      <div className="bar live">
        <i style={{ width: '100%' }} />
      </div>
      {children}
    </div>
  )
}

export function Log({ lines }: { lines: string[] }) {
  const ref = useRef<HTMLPreElement>(null)
  const following = useRef(true)
  // Follow the newest line unless the reader has scrolled back.
  useLayoutEffect(() => {
    const el = ref.current
    if (el && following.current) el.scrollTop = el.scrollHeight
  }, [lines])
  return (
    <pre
      ref={ref}
      onScroll={(e) => {
        const el = e.currentTarget
        following.current = el.scrollTop + el.clientHeight >= el.scrollHeight - 8
      }}
      className="m-0 max-h-[240px] overflow-auto rounded-lg well p-2.5 font-mono text-[12px] whitespace-pre-wrap text-ink-2 [overflow-wrap:anywhere]"
    >
      {lines.join('\n')}
    </pre>
  )
}
