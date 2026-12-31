import { printer, usePrinter } from '../../state/printer'
import { useJobActive } from '../../state/job'
import { useHomedAxes } from '../control/common'
import { calibrationBlock } from './full-calibration'

/** What the Tune tools need to know before they move the printer, as Fluidd decides it. */
export function usePrinterFlags() {
  const printing = useJobActive()
  const idle = usePrinter((s) => s.status.idle_timeout?.state as string | undefined)
  const homedAxes = useHomedAxes()
  return {
    printing,
    /** A print, or commands still running (idle_timeout reports Printing while G-code executes). */
    busy: printing || idle === 'Printing',
    homed: ['x', 'y', 'z'].every((a) => homedAxes.includes(a)),
  }
}

/**
 * A tool's command once the operator confirms it, homing first where the printer isn't homed. Both are read from the
 * printer as it is when the confirm resolves, not when it opened, since a print can start while the dialog waits. Null
 * when the operator cancels, a print runs or is paused, commands still run, or Klipper isn't ready. A command that homes
 * what it needs itself passes `home` false.
 */
export async function confirmedMove(confirmed: Promise<boolean>, command: string, home = true): Promise<string | null> {
  if (!(await confirmed)) return null
  const state = printer.get()
  const block = calibrationBlock(state, false)
  if (block && block !== 'pending') return null
  if (!home) return command
  const axes = (state.status.toolhead?.homed_axes as string | undefined) ?? ''
  return `${['x', 'y', 'z'].every((a) => axes.includes(a)) ? '' : 'G28\n'}${command}`
}

export { useWidth } from '../../lib/resize'

/** A measured value in a tile, such as a mesh's range. A number is smaller in a narrow tile, and stays on one line with its unit unless that's a phrase, such as a belt's range. */
export function Stat({ label, value, unit, hot }: { label: string; value: string; unit?: string; hot?: boolean }) {
  return (
    <div className={`tile @container content-between ${hot ? 'hot' : ''}`}>
      <span className="section-label">{label}</span>
      <span className={`v num ${unit == null ? '' : 'text-[clamp(16px,17cqi,22px)]!'} ${unit && unit.length < 6 ? 'whitespace-nowrap' : ''}`}>
        {unit == null ? (
          value
        ) : (
          <>
            {value} <small>{unit}</small>
          </>
        )}
      </span>
    </div>
  )
}
