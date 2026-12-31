// @vitest-environment happy-dom
import { createElement } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, render } from '../test/dom'
import { setLanguage } from '../i18n'

vi.stubGlobal('fetch', async () => new Response('{}', { status: 404 }))
const { SettingsScreen } = await import('./Settings')

const open = (hash: string) => {
  window.history.replaceState(null, '', hash)
  act(() => window.dispatchEvent(new HashChangeEvent('hashchange')))
  return render(createElement(SettingsScreen)).container
}
const pages = (el: Element) => [...el.querySelectorAll('nav a')].map((a) => a.querySelector('.font-semibold')!.textContent)
const shown = (el: Element) => el.querySelector('nav a[aria-current="page"]')?.getAttribute('href')

let wide = true
beforeEach(() => {
  wide = true
  vi.spyOn(window, 'matchMedia').mockImplementation((query) => ({ matches: wide && query.includes('1024'), media: query, addEventListener() {}, removeEventListener() {} }) as unknown as MediaQueryList)
})
afterEach(async () => {
  await act(async () => void (await setLanguage('en')))
  window.history.replaceState(null, '', '#/settings')
})

describe('Settings', () => {
  it('lists General first and the rest by name in the language shown', async () => {
    expect(pages(open('#/settings'))).toEqual(['General', 'Add-ons', 'Alerts', 'Camera and timelapse', 'Filament and Box', 'Hardware', 'Network', 'Paired printers', 'Printing', 'Touchscreen'])
    await act(async () => void (await setLanguage('fr')))
    const [first, ...rest] = pages(open('#/settings'))
    expect(first).toBe('Général')
    expect(rest).toEqual([...rest].sort((a, b) => a!.localeCompare(b!, 'fr')))
  })

  it.each([
    ['printer', 'printing'], ['presets', 'filament'], ['cameras', 'camera'], ['timelapse', 'camera'],
    ['notifications', 'alerts'], ['share', 'network'], ['password', 'network'], ['addons', 'addons'],
  ])('opens the page that has what #/settings/%s had', (old, page) => {
    expect(shown(open(`#/settings/${old}`))).toBe(`#/settings/${page}`)
  })

  it.each([['about', '#/system/updates'], ['toolhead', '#/control/move']])('sends #/settings/%s to the screen that has it now', (old, to) => {
    open(`#/settings/${old}`)
    expect(location.hash).toBe(to)
  })
})
