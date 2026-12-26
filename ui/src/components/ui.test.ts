import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'

vi.mock('../i18n', () => ({ t: (key: string) => key }))

import { Choices, menuShift } from './ui'

describe('Choices', () => {
  it('marks the picked pill pressed and the rest not', () => {
    const html = renderToStaticMarkup(createElement(Choices<number>, { value: 10, options: [1, 10, 50].map((v) => ({ value: v, label: String(v) })), onChange: () => {} }))
    expect(html.match(/aria-pressed="[a-z]+">\d+/g)).toEqual(['aria-pressed="false">1', 'aria-pressed="true">10', 'aria-pressed="false">50'])
  })

  it('marks none pressed when nothing is picked', () => {
    const html = renderToStaticMarkup(createElement(Choices<string>, { value: null, options: [{ value: 'a', label: 'A' }], onChange: () => {} }))
    expect(html).toContain('aria-pressed="false"')
    expect(html).not.toContain('aria-pressed="true"')
  })
})

describe('menuShift', () => {
  const card = { left: 100, right: 400 }

  it('leaves a menu that fits where it is', () => {
    expect(menuShift({ left: 150, right: 330 }, card)).toBe(0)
    expect(menuShift({ left: 100, right: 280 }, card)).toBe(0)
    expect(menuShift({ left: 220, right: 400 }, card)).toBe(0)
  })

  it('moves a menu that runs past either edge back inside', () => {
    expect(menuShift({ left: 20, right: 200 }, card)).toBe(88)
    expect(menuShift({ left: 240, right: 420 }, card)).toBe(-28)
  })

  it('keeps the left edge of a menu too wide to fit', () => {
    expect(menuShift({ left: 20, right: 400 }, card)).toBe(88)
    expect(menuShift({ left: 110, right: 490 }, card)).toBe(-2)
  })
})
