// @vitest-environment happy-dom
import { afterEach, describe, expect, it } from 'vitest'
import { act, render, typeInto } from '../../test/dom'
import { useSubPath } from '../../lib/router'
import { Row, settingAnchor, SettingsRowTarget } from './common'
import { SettingsSearch } from './SettingsSearch'

const sections = [{ section: 'general', title: 'General' }, { section: 'updates', title: 'Updates' }]
const languageRow = 'settings.general.language'

function Settings({ showRow }: { showRow: boolean }) {
  const [section, row] = useSubPath()
  return (
    <>
      <SettingsSearch sections={sections} connected><span>Section links</span></SettingsSearch>
      {section === 'general' && showRow && (
        <SettingsRowTarget.Provider value={row}>
          <Row id={settingAnchor(languageRow)} title="Language" />
        </SettingsRowTarget.Provider>
      )}
    </>
  )
}

function hashChange() {
  act(() => window.dispatchEvent(new HashChangeEvent('hashchange')))
}

afterEach(() => window.history.replaceState(null, '', '#/settings'))

describe('Settings search navigation', () => {
  it('submits the best result and focuses the target when it appears', async () => {
    const { container, rerender } = render(<Settings showRow={false} />)
    const input = container.querySelector<HTMLInputElement>('input[type="search"]')!
    typeInto(input, 'language')
    expect(container.querySelector('li a')?.getAttribute('href')).toBe(`#/settings/general/${languageRow}`)

    act(() => input.form!.requestSubmit())
    expect(location.hash).toBe(`#/settings/general/${languageRow}`)
    expect(input.value).toBe('')
    hashChange()
    expect(document.getElementById(settingAnchor(languageRow))).toBeNull()

    rerender(<Settings showRow />)
    await act(async () => new Promise<void>((resolve) => requestAnimationFrame(() => resolve())))
    expect(document.activeElement?.id).toBe(settingAnchor(languageRow))
    expect(document.activeElement?.classList.contains('outline-accent')).toBe(true)
  })
})
