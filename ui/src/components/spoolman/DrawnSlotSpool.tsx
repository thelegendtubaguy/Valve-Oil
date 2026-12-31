// A slot's spool, drawn with what's left on it.
import type { ComponentProps } from 'react'
import { Spool } from '../Spool'
import { useSlotLeft } from './slot-left'

export function DrawnSlotSpool({ index, ...spool }: { index: number } & Omit<ComponentProps<typeof Spool>, 'left'>) {
  return <Spool {...spool} left={useSlotLeft(index)} />
}
