import { usePrinter } from '../../state/printer'

/** Whether Klipper runs a heater on model predictive control now, as the heater reports it. */
export const useOnMpc = (obj: string) => usePrinter((s) => s.status[obj]?.mpc === true)

/** The tag beside a heater's name while Klipper runs it on model predictive control. */
export function MpcBadge({ obj }: { obj: string }) {
  return useOnMpc(obj) ? <span className="chip chip-xs">MPC</span> : null // i18n-ignore: the control's name
}
