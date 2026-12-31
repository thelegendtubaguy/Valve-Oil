import { Dialog } from '../ui'
import { usePrinter } from '../../state/printer'
import { NumberList, Row, SettingsRowTarget, UiToggleRow } from './common'
import { useUiSetting } from './fluidd'
import { TOOLHEAD_ROWS, searchRowProps, toolheadAvailability } from './search-rows'
import { t } from '../../i18n'

/** How the toolhead's buttons and helpers behave, opened from the toolhead card. */
export function ToolheadOptions({ row, onClose }: { row?: string; onClose: () => void }) {
  const [zAdjust, setZAdjust] = useUiSetting('general.zAdjustDistances')
  const has = usePrinter(toolheadAvailability)
  return (
    <Dialog open onClose={onClose} title={t('settings.toolhead.options')} size="wide">
      <SettingsRowTarget.Provider value={row}>
        <div className="@container grid grid-cols-1 divide-y divide-line">
          <UiToggleRow path="general.axis.z.inverted" {...searchRowProps(TOOLHEAD_ROWS.invertZ)} />
          {has.forceMove && <UiToggleRow path="general.forceMoveToggleWarning" {...searchRowProps(TOOLHEAD_ROWS.forceMove)} />}
          <UiToggleRow path="general.showManualProbeDialogAutomatically" {...searchRowProps(TOOLHEAD_ROWS.manualProbe)} />
          <Row {...searchRowProps(TOOLHEAD_ROWS.zAdjust)} wide>
            <NumberList label={t('settings.toolhead.z_adjust')} value={zAdjust} onChange={setZAdjust} />
          </Row>
          {has.bedScrews && <UiToggleRow path="general.showBedScrewsAdjustDialogAutomatically" {...searchRowProps(TOOLHEAD_ROWS.bedScrews)} />}
        </div>
      </SettingsRowTarget.Provider>
    </Dialog>
  )
}
