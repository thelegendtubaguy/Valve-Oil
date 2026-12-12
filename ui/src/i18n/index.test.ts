import { expect, it, vi } from 'vitest'

const delayedRussian = vi.hoisted(() => {
  let release!: () => void
  const wait = new Promise<void>((resolve) => { release = resolve })
  return { wait, release: () => release() }
})

vi.mock('virtual:vo-messages/ru/first', async (importOriginal) => {
  await delayedRussian.wait
  return importOriginal()
})

import { clockStore, collator, dateTimeFormat, initLanguage, languageStore, locale, numberFormat, setClock, setLanguage } from './index'

it('keeps the latest language when an earlier translation finishes loading afterward', async () => {
  const values = new Map<string, string>()
  vi.stubGlobal('localStorage', {
    setItem: (key: string, value: string) => values.set(key, value),
    getItem: (key: string) => values.get(key) ?? null,
  })
  const document = { documentElement: { lang: 'en' } }
  vi.stubGlobal('document', document)

  const russian = setLanguage('ru')
  await setLanguage('es')
  delayedRussian.release()
  await russian

  expect(languageStore.get()).toEqual({ lang: 'es', choice: 'es' })
  expect(document.documentElement.lang).toBe('es')
  expect(values.get('vo-language')).toBe('es')
  vi.unstubAllGlobals()
})

it('restores English document metadata when the initial translation cannot load', async () => {
  vi.resetModules()
  vi.doMock('virtual:vo-messages/ru/first', () => { throw new Error('Locale chunk unavailable') })
  vi.stubGlobal('localStorage', { getItem: () => 'ru' })
  const document = { documentElement: { lang: 'ru' } }
  vi.stubGlobal('document', document)
  try {
    const fresh = await import('./index')
    await fresh.initLanguage()
    expect(fresh.languageStore.get()).toEqual({ lang: 'en', choice: 'ru' })
    expect(document.documentElement.lang).toBe('en')
  } finally {
    vi.doUnmock('virtual:vo-messages/ru/first')
    vi.unstubAllGlobals()
  }
})

it('sets the document language from the saved UI choice before the first render', async () => {
  vi.stubGlobal('localStorage', { getItem: () => 'ru' })
  vi.stubGlobal('navigator', { languages: ['en-US'], language: 'en-US' })
  const document = { documentElement: { lang: 'en' } }
  vi.stubGlobal('document', document)
  try {
    delayedRussian.release()
    await initLanguage()
    expect(languageStore.get()).toEqual({ lang: 'ru', choice: 'ru' })
    expect(document.documentElement.lang).toBe('ru')
  } finally {
    vi.unstubAllGlobals()
  }
})

it.each([
  ['de-DE', 'en', '9 Dec, 15:04'],
  ['nl', 'en', '9 Dec, 15:04'],
  ['en-US', 'en', 'Dec 9, 3:04 PM'],
  ['en-GB', 'en', '9 Dec, 15:04'],
  ['de-DE', 'es', '9 dic, 15:04'],
])('formats times for a %s browser showing %s with its own clock', async (browser, lang, expected) => {
  vi.stubGlobal('localStorage', { getItem: () => lang, setItem: () => {} })
  vi.stubGlobal('navigator', { languages: [browser], language: browser })
  vi.stubGlobal('document', { documentElement: { lang: 'en' } })
  try {
    await setLanguage(lang as 'en' | 'es')
    const when = new Date(2026, 11, 9, 15, 4).toLocaleString(locale(), { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
    expect(when.replace(/\s/g, ' ')).toBe(expected)
  } finally {
    vi.unstubAllGlobals()
  }
})

it.each([
  ['en-US', 24, 'Dec 9, 15:04'],
  ['en-US', 12, 'Dec 9, 3:04 PM'],
  ['en-GB', 12, '9 Dec, 3:04 pm'],
  ['en-GB', 24, '9 Dec, 15:04'],
  ['de-DE', 12, '9 Dec, 3:04 pm'],
  ['de-DE', 24, '9 Dec, 15:04'],
] as const)("formats times for a %s browser on a printer with a %s-hour clock", async (browser, hours, expected) => {
  const values = new Map<string, string>()
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => (key === 'vo-language' ? 'en' : values.get(key) ?? null),
    setItem: (key: string, value: string) => values.set(key, value),
    removeItem: (key: string) => values.delete(key),
  })
  vi.stubGlobal('navigator', { languages: [browser], language: browser })
  vi.stubGlobal('document', { documentElement: { lang: 'en' } })
  try {
    await setLanguage('en')
    setClock(hours)
    expect(clockStore.get()).toBe(hours)
    expect(values.get('vo-printer-clock')).toBe(String(hours))
    const when = new Date(2026, 11, 9, 15, 4).toLocaleString(locale(), { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
    expect(when.replace(/\s/g, ' ')).toBe(expected)
  } finally {
    clockStore.set(null)
    vi.unstubAllGlobals()
  }
})

it('starts on the printer clock this browser last saw, and drops the old per-browser clock', async () => {
  const values = new Map<string, string>([['vo-printer-clock', '24'], ['vo-clock', '12']])
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value),
    removeItem: (key: string) => values.delete(key),
  })
  try {
    const { savedClock } = await import('./preference')
    expect(savedClock()).toBe(24)
    expect(values.has('vo-clock')).toBe(false)
    values.set('vo-printer-clock', 'x')
    expect(savedClock()).toBeNull()
  } finally {
    vi.unstubAllGlobals()
  }
})

it('works out the locale once per language, clock, and browser language, and keeps formatters for it', async () => {
  vi.stubGlobal('localStorage', { getItem: () => 'en', setItem: () => {}, removeItem: () => {} })
  vi.stubGlobal('navigator', { languages: ['de-DE'], language: 'de-DE' })
  vi.stubGlobal('document', { documentElement: { lang: 'en' } })
  const maximize = vi.spyOn(Intl.Locale.prototype, 'maximize')
  try {
    await setLanguage('en')
    const first = locale()
    expect(locale()).toBe(first)
    expect(maximize).toHaveBeenCalledTimes(1)
    const options = { hour: 'numeric', minute: '2-digit' } as const
    expect(dateTimeFormat(options)).toBe(dateTimeFormat({ ...options }))
    expect(dateTimeFormat(options).format(new Date(2026, 11, 9, 15, 4))).toBe(new Date(2026, 11, 9, 15, 4).toLocaleTimeString(first, options))
    expect(dateTimeFormat().format(new Date(2026, 11, 9))).toBe(new Date(2026, 11, 9).toLocaleDateString(first))
    expect(collator({ numeric: true }).compare('file10', 'file9')).toBe('file10'.localeCompare('file9', first, { numeric: true }))
    expect(numberFormat({ maximumFractionDigits: 0 }).format(12345.6)).toBe((12345.6).toLocaleString(first, { maximumFractionDigits: 0 }))

    // A change of clock or browser language works it out again, with new formatters.
    const before = dateTimeFormat(options)
    setClock(12)
    expect(locale()).not.toBe(first)
    expect(dateTimeFormat(options)).not.toBe(before)
    expect(dateTimeFormat(options).format(new Date(2026, 11, 9, 15, 4)).replace(/\s/g, ' ')).toBe('3:04 pm')
    vi.stubGlobal('navigator', { languages: ['en-US'], language: 'en-US' })
    expect(locale()).toBe('en-US-u-hc-h12')
  } finally {
    maximize.mockRestore()
    clockStore.set(null)
    vi.unstubAllGlobals()
  }
})
