import { CircleCheck, Move, Pipette, ArrowUpDown } from 'lucide-react'
import { Choices } from '../ui'
import { usePrinter } from '../../state/printer'
import { NumberList, Row, SettingsCard, StepperRow, UiToggleRow } from './common'
import { useUiSetting } from './fluidd'
import { t } from '../../i18n'
import { TOOLHEAD_ROWS, searchRowProps, toolheadAvailability } from './search-rows'

export function ToolheadSettings() {
  const [distances, setDistances] = useUiSetting('general.toolheadMoveDistances')
  const [moveLength, setMoveLength] = useUiSetting('general.defaultToolheadMoveLength')
  const [xySpeed, setXySpeed] = useUiSetting('general.defaultToolheadXYSpeed')
  const [zSpeed, setZSpeed] = useUiSetting('general.defaultToolheadZSpeed')
  const [extrudeLength, setExtrudeLength] = useUiSetting('general.defaultExtrudeLength')
  const [extrudeSpeed, setExtrudeSpeed] = useUiSetting('general.defaultExtrudeSpeed')
  const [zAdjust, setZAdjust] = useUiSetting('general.zAdjustDistances')
  const has = usePrinter(toolheadAvailability)
  const maxVelocity = usePrinter((s) => Number(s.settings.printer?.max_velocity) || 1000)
  const maxZVelocity = usePrinter((s) => Number(s.settings.printer?.max_z_velocity) || maxVelocity)

  return (
    <>
      <SettingsCard title={t('settings.toolhead.moves')} icon={<Move size={14} />}>
        <Row {...searchRowProps(TOOLHEAD_ROWS.distances)} wide>
          <NumberList label={t('settings.toolhead.distances_label')} value={distances} onChange={setDistances} />
        </Row>
        <Row {...searchRowProps(TOOLHEAD_ROWS.moveLength)}>
          <Choices value={moveLength} options={distances.map((d) => ({ value: d, label: `${d}` }))} onChange={setMoveLength} />
        </Row>
        <StepperRow {...searchRowProps(TOOLHEAD_ROWS.xySpeed)} value={xySpeed} onChange={setXySpeed} step={10} min={1} max={maxVelocity} unit="mm/s" />
        <StepperRow {...searchRowProps(TOOLHEAD_ROWS.zSpeed)} value={zSpeed} onChange={setZSpeed} step={1} min={1} max={maxZVelocity} unit="mm/s" />
        <UiToggleRow path="general.useGcodeCoords" {...searchRowProps(TOOLHEAD_ROWS.gcodeCoords)} />
        <UiToggleRow path="general.axis.x.inverted" {...searchRowProps(TOOLHEAD_ROWS.invertX)} />
        <UiToggleRow path="general.axis.y.inverted" {...searchRowProps(TOOLHEAD_ROWS.invertY)} />
        <UiToggleRow path="general.axis.z.inverted" {...searchRowProps(TOOLHEAD_ROWS.invertZ)} />
      </SettingsCard>

      <SettingsCard title={t('control.extruder.title')} icon={<Pipette size={14} />}>
        <StepperRow {...searchRowProps(TOOLHEAD_ROWS.extrudeLength)} value={extrudeLength} onChange={setExtrudeLength} step={5} min={0.1} max={1000} digits={1} unit="mm" />
        <StepperRow {...searchRowProps(TOOLHEAD_ROWS.extrudeSpeed)} value={extrudeSpeed} onChange={setExtrudeSpeed} step={1} min={0.1} max={100} digits={1} unit="mm/s" />
      </SettingsCard>

      <SettingsCard title={t('home.tune.z_offset')} icon={<ArrowUpDown size={14} />}>
        <Row {...searchRowProps(TOOLHEAD_ROWS.zAdjust)} wide>
          <NumberList label={t('settings.toolhead.z_adjust')} value={zAdjust} onChange={setZAdjust} />
        </Row>
      </SettingsCard>

      <SettingsCard title={t('settings.toolhead.confirmations')} icon={<CircleCheck size={14} />}>
        {has.forceMove && <UiToggleRow path="general.forceMoveToggleWarning" {...searchRowProps(TOOLHEAD_ROWS.forceMove)} />}
        <UiToggleRow path="general.showManualProbeDialogAutomatically" {...searchRowProps(TOOLHEAD_ROWS.manualProbe)} />
        {has.bedScrews && <UiToggleRow path="general.showBedScrewsAdjustDialogAutomatically" {...searchRowProps(TOOLHEAD_ROWS.bedScrews)} />}
        {has.screwsTilt && <UiToggleRow path="general.showScrewsTiltAdjustDialogAutomatically" {...searchRowProps(TOOLHEAD_ROWS.screwsTilt)} />}
      </SettingsCard>
    </>
  )
}
