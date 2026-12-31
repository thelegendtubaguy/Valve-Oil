import type { ReactNode } from 'react'
import { LogoMark } from '../Logo'

/** In place of a screen while its printer can't be reached: which one, and the address being tried when it has no name here. */
export function NoPrinter({ title, detail, children }: { title: string; detail?: string; children?: ReactNode }) {
  return (
    <div role="status" className="mx-auto mt-[8vh] grid w-full max-w-[560px] justify-items-center gap-3 p-6 text-center">
      <LogoMark height={84} />
      <div className="mt-2 text-[20px] font-bold">{title}</div>
      {detail && <div className="text-ink-2 [overflow-wrap:anywhere] whitespace-pre-line">{detail}</div>}
      {children}
    </div>
  )
}
