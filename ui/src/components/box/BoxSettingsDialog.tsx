// QIDI's Box settings, saved variables its Box modules read, set to 1 or 0 as QIDI's Fluidd did, and the printer's own
// load and unload motion. Detection on insertion goes through QIDI's own command where the printer has it, so RS-485
// Boxes get it too (boxCommands.setting). Use QIDI Box, whether prints use the Box, is switched on the Box card itself
// (BoxDeck).
import { Dialog, Toggle } from '../ui'
import { boxCommands, type BoxSetting, type BoxState } from '../../state/box'
import { usePrinter, useKlippyReady } from '../../state/printer'
import { BoxMotion } from './BoxMotion'
import { t, type MessageKey } from '../../i18n'
import { send } from '../control/common'
import { record } from '../../lib/json'

// Each setting's title and help are box.settings.<key> and box.settings.<key>_help.
const SETTINGS: BoxSetting[] = ['auto_read_rfid', 'auto_init_detect']
const row = (key: BoxSetting, value: boolean) => ({ key, title: t(`box.settings.${key}` as MessageKey), help: t(`box.settings.${key}_help` as MessageKey), value })

export function BoxSettingsDialog({ box, open, onClose }: { box: BoxState; open: boolean; onClose: () => void }) {
  const variables = usePrinter((s) => record(s.status.save_variables?.variables))
  const ready = useKlippyReady()
  // Inactive on a QIDI Box build Valve Oil doesn't know, where no setting can apply.
  const hasMotion = usePrinter((s) => record(s.status.vo_box_feed_motion).active === true)
  const rows = SETTINGS.map((key) => row(key, Number(variables[key] ?? 0) === 1))
  return (
    <Dialog open={open} onClose={onClose} title={t('box.screen.settings')} size="wide">
      <div className="grid">
        {rows.map((r, i) => (
          <label key={r.key} className={`flex items-center gap-4 py-3 ${i > 0 ? 'border-t border-line' : 'pt-0'}`}>
            <div className="min-w-0 flex-1">
              <div className="font-semibold">{r.title}</div>
              <div className="text-[12.5px] text-ink-3">{r.help}</div>
            </div>
            <Toggle checked={r.value} label={r.title} disabled={!ready} onChange={(v) => send(boxCommands.setting(r.key, v, box))} />
          </label>
        ))}
      </div>
      {hasMotion && (
        <div className="mt-1 border-t border-line pt-4">
          <BoxMotion />
        </div>
      )}
    </Dialog>
  )
}
