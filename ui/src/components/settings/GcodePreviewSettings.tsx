import { Dialog } from '../ui'
import { usePreviewSettings } from '../gcode-preview/settings'
import { SettingsRowTarget, StepperRow, ToggleRow } from './common'
import { PREVIEW_ROWS, searchRowProps } from './search-rows'
import { t } from '../../i18n'

// Fluidd's G-code preview options. The preview keeps them as one object in Fluidd's database (gcode-preview/settings.ts),
// so these read and write it the same way.
export function PreviewOptions({ row, onClose }: { row?: string; onClose: () => void }) {
  const [s, set] = usePreviewSettings()
  return (
    <Dialog open onClose={onClose} title={t('settings.gcode_preview.options')} size="wide">
      <SettingsRowTarget.Provider value={row}>
        <div className="@container grid grid-cols-1 divide-y divide-line">
          <ToggleRow {...searchRowProps(PREVIEW_ROWS.flipH)} checked={s.flip.horizontal} onChange={(v) => set('flip', { ...s.flip, horizontal: v })} />
          <ToggleRow {...searchRowProps(PREVIEW_ROWS.flipV)} checked={s.flip.vertical} onChange={(v) => set('flip', { ...s.flip, vertical: v })} />
          <ToggleRow {...searchRowProps(PREVIEW_ROWS.drawOrigin)} checked={s.drawOrigin} onChange={(v) => set('drawOrigin', v)} />
          <ToggleRow {...searchRowProps(PREVIEW_ROWS.drawBackground)} checked={s.drawBackground} onChange={(v) => set('drawBackground', v)} />
          <ToggleRow {...searchRowProps(PREVIEW_ROWS.autoFollow)} checked={s.autoFollowOnFileLoad} onChange={(v) => set('autoFollowOnFileLoad', v)} />
          <ToggleRow {...searchRowProps(PREVIEW_ROWS.hideBoundingBox)} checked={s.hideSinglePartBoundingBox} onChange={(v) => set('hideSinglePartBoundingBox', v)} />
          <StepperRow {...searchRowProps(PREVIEW_ROWS.extrusionWidth)} value={s.extrusionLineWidth} onChange={(v) => set('extrusionLineWidth', v)} step={0.05} min={0.05} max={5} digits={2} unit="mm" />
          <StepperRow {...searchRowProps(PREVIEW_ROWS.moveWidth)} value={s.moveLineWidth} onChange={(v) => set('moveLineWidth', v)} step={0.05} min={0.05} max={5} digits={2} unit="mm" />
          <StepperRow {...searchRowProps(PREVIEW_ROWS.retractionIcon)} value={s.retractionIconSize} onChange={(v) => set('retractionIconSize', v)} step={0.1} min={0.1} max={5} digits={1} unit="mm" />
          <StepperRow {...searchRowProps(PREVIEW_ROWS.minLayerHeight)} value={s.minLayerHeight} onChange={(v) => set('minLayerHeight', v)} step={0.05} min={0.01} max={5} digits={2} unit="mm" />
        </div>
      </SettingsRowTarget.Provider>
    </Dialog>
  )
}
