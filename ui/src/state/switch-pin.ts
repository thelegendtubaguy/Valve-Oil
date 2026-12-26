// An on/off output pin's state and switch, for Home's Fans and lights card and the top bar's case light.
import { attempt } from '../components/toast'
import { runGcode, usePrinter } from './printer'

export const CASE_LIGHT = 'output_pin caselight'

/** Whether an output pin is on, and what switches it: off, or on at the pin's configured scale. */
export function useSwitchPin(obj: string) {
  const value = usePrinter((s) => (s.status[obj]?.value as number | undefined) ?? 0)
  const scale = usePrinter((s) => (s.settings[obj.toLowerCase()]?.scale as number | undefined) ?? 1)
  const on = value > 0
  const name = obj.slice(obj.indexOf(' ') + 1)
  return { on, toggle: () => attempt(() => runGcode(`SET_PIN PIN=${name} VALUE=${on ? 0 : scale}`)) }
}
