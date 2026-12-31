import { FilePen, Folder } from 'lucide-react'
import { Choices } from '../ui'
import { ChipList, Row, SettingsCard, UiToggleRow } from './common'
import { useUiSetting } from './fluidd'
import { t } from '../../i18n'
import { FILES_ROWS, searchRowProps } from './search-rows'

// A file extension as typed, with its dot and in lower case, when it is one.
const parseExtension = (draft: string) => {
  const ext = draft.trim().toLowerCase().replace(/^\.?/, '.')
  return /^\.[a-z0-9_-]+$/.test(ext) ? ext : null
}

export function FilesSettings() {
  const [sortOrder, setSortOrder] = useUiSetting('general.textSortOrder')
  const [extensions, setExtensions] = useUiSetting('editor.autoEditExtensions')

  return (
    <>
      <SettingsCard title={t('settings.files.browser')} icon={<Folder size={14} />}>
        <Row {...searchRowProps(FILES_ROWS.sortOrder)}>
          <Choices
            value={sortOrder}
            onChange={setSortOrder}
            options={[
              { value: 'default', label: t('settings.files.sort_default') },
              { value: 'numeric-prefix', label: t('settings.files.sort_numeric') },
              { value: 'version', label: t('settings.files.sort_version') },
            ]}
          />
        </Row>
        <UiToggleRow path="general.filesAndFoldersDragAndDrop" {...searchRowProps(FILES_ROWS.dragDrop)} />
      </SettingsCard>

      <SettingsCard title={t('settings.files.editor')} icon={<FilePen size={14} />}>
        <UiToggleRow path="editor.confirmDirtyEditorClose" {...searchRowProps(FILES_ROWS.confirmClose)} />
        <Row {...searchRowProps(FILES_ROWS.autoEdit)} wide>
          <ChipList kind="code" value={extensions} onChange={setExtensions} parse={parseExtension} placeholder=".gcode" label={t('settings.files.add_extension')} />
        </Row>
      </SettingsCard>
    </>
  )
}
