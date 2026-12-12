import { afterEach, expect, it, vi } from 'vitest'
import { parseAst } from 'vite'
import { keysNamed, messages, splitMessages } from '../../scripts/messages-plugin.ts'
import type { MessageKey } from './index'

afterEach(() => {
  vi.doUnmock('virtual:vo-messages/en/rest')
  vi.doUnmock('virtual:vo-messages/es/rest')
  vi.unstubAllGlobals()
  vi.resetModules()
})

const key = (k: string) => k as MessageKey

it('keeps the messages the first page names, with their plural forms and the keys its templates start', () => {
  const named = [keysNamed("t('home.title'); t('files.selected', { count }); t(`box.state.${state}`); const x = \"tune.screen.title\"")]
  const { first, rest } = splitMessages(
    {
      'home.title': 'Home',
      'files.selected_one': '{{count}} file',
      'files.selected_other': '{{count}} files',
      'box.state.idle': 'Idle',
      'box.state.loading': 'Loading',
      'tune.screen.title': 'Tune',
      'tune.screen.tab_bed': 'Bed',
      'settings.general.title': 'General',
    },
    named,
  )
  expect(Object.keys(first)).toEqual(['home.title', 'files.selected_one', 'files.selected_other', 'box.state.idle', 'box.state.loading', 'tune.screen.title'])
  expect(Object.keys(rest)).toEqual(['tune.screen.tab_bed', 'settings.general.title'])
})

it("makes every dynamic import of the app's own modules wait for the rest of the messages, on the same lines", () => {
  const plugin = messages('/ui/src/i18n/locales')
  const transform = plugin.transform as { handler: (this: unknown, code: string, id: string) => { code: string } | undefined }
  const code = "const A = lazy(() => import('./screens/Tune').then((m) => m))\nconst mode = import('@codemirror/legacy-modes/mode/yaml')\n"
  const out = transform.handler.call({ parse: parseAst }, code, '/ui/src/App.tsx')!.code
  expect(out.split('\n')).toEqual([
    "import { withMessages as __voWithMessages } from \"./i18n/index.ts\";const A = lazy(() => __voWithMessages(import('./screens/Tune')).then((m) => m))",
    "const mode = import('@codemirror/legacy-modes/mode/yaml')",
    '',
  ])
  // The messages' own loaders, tests, and packages are left alone.
  expect(transform.handler.call({ parse: parseAst }, code, '/ui/src/i18n/index.ts')).toBeUndefined()
  expect(transform.handler.call({ parse: parseAst }, code, '/ui/src/App.test.ts')).toBeUndefined()
})

async function fresh(rest: Record<string, string> | Error, spanishRest: Record<string, string> = {}) {
  vi.resetModules()
  vi.doMock('virtual:vo-messages/en/rest', () => {
    if (rest instanceof Error) throw rest
    return { default: rest }
  })
  vi.doMock('virtual:vo-messages/es/rest', () => ({ default: spanishRest }))
  vi.stubGlobal('localStorage', { getItem: () => null, setItem: () => {}, removeItem: () => {} })
  vi.stubGlobal('document', { documentElement: { lang: 'en' } })
  return import('./index')
}

it('loads the rest of the messages before a screen loaded later resolves', async () => {
  const i18n = await fresh({ 'later.message': 'Shown later' })
  expect(i18n.message(key('later.message'))).toBe('later.message')
  await expect(i18n.withMessages(Promise.resolve('screen'))).resolves.toBe('screen')
  expect(i18n.message(key('later.message'))).toBe('Shown later')
  expect(i18n.inEnglish(key('later.message'))).toBe('Shown later')
})

it("fails a screen whose messages can't load, so it can say so, and tries again with the next", async () => {
  const i18n = await fresh(new Error('Messages chunk unavailable'))
  await expect(i18n.withMessages(Promise.resolve('screen'))).rejects.toThrow()
  vi.doMock('virtual:vo-messages/en/rest', () => ({ default: { 'later.message': 'Shown later' } }))
  await expect(i18n.withMessages(Promise.resolve('screen'))).resolves.toBe('screen')
  expect(i18n.message(key('later.message'))).toBe('Shown later')
})

it('loads all of a language chosen after a screen loaded later, before showing it', async () => {
  const i18n = await fresh({ 'later.message': 'Shown later' }, { 'later.message': 'Mostrado después' })
  await i18n.withMessages(Promise.resolve('screen'))
  await i18n.setLanguage('es')
  expect(i18n.languageStore.get().lang).toBe('es')
  expect(i18n.message(key('later.message'))).toBe('Mostrado después')
})
