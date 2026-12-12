// Home's Spoolman card, loaded only on a printer whose Moonraker has Spoolman.
import { lazy, Suspense, type ComponentProps } from 'react'
import { usePrinter } from '../../state/printer'

const Card = lazy(() => import('./SpoolmanCard').then((m) => ({ default: m.SpoolmanCard })))

export function SpoolmanCard(props: ComponentProps<typeof Card>) {
  const enabled = usePrinter((s) => !!s.server?.components.includes('spoolman'))
  if (!enabled) return null
  return (
    <Suspense fallback={null}>
      <Card {...props} />
    </Suspense>
  )
}
