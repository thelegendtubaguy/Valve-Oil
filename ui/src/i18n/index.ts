// Valve Oil UI's translations. The browser chooses the language: the one picked in Settings → General, saved in this
// browser, or else the browser's own. The printer only ever sends English, and text that comes from it is shown as it
// arrives.
//
// Messages live in locales/<language>/<area>.json, nested objects of strings in i18next's JSON format: `{{name}}` for a
// value, `<tag>…</tag>` for markup (see rich.tsx), and `_one`/`_few`/`_many`/`_other` suffixes for plural forms, chosen
// with Intl.PluralRules from the `count` value. The messages the first page uses load with it, in English, or in the
// language chosen; the rest load with the first screen opened later (scripts/messages-plugin.ts). A message missing from
// a language falls back to English.
import { first as englishFirst, loaders } from 'virtual:vo-messages'
import { createStore } from '../lib/store'
import type { en } from './en'
import { PRINTER_CLOCK_KEY, resolveLanguage, savedChoice, savedClock, STORAGE_KEY, type ClockHours, type Lang, type LangChoice } from './preference'
export { LANGUAGES, browserLanguage, type ClockHours, type Lang, type LangChoice } from './preference'

export type Messages = typeof en

type PluralSuffix = 'zero' | 'one' | 'two' | 'few' | 'many' | 'other'
type Base<K extends string> = K extends `${infer B}_${PluralSuffix}` ? B : K
type Leaves<T, P extends string = ''> = {
  [K in keyof T & string]: T[K] extends string ? `${P}${Base<K>}` : Leaves<T[K], `${P}${K}.`>
}[keyof T & string]

/** Every message's key, such as `settings.general.title`, with a plural message's suffixes left off. */
export type MessageKey = Leaves<Messages>
export type Vars = Record<string, string | number | null | undefined>

type Table = Map<string, string>

const english: Table = new Map(Object.entries(englishFirst))
const tables: Partial<Record<Lang, Table>> = { en: english }
const pluralRules = new Map<Lang, Intl.PluralRules>()
const rules = (lang: Lang) => {
  let r = pluralRules.get(lang)
  if (!r) pluralRules.set(lang, (r = new Intl.PluralRules(lang)))
  return r
}

// Once a screen loaded after the first page has asked for the rest of the messages, a language chosen later loads all of
// its messages before it is shown.
let restWanted = false
const restLoads = new Map<Lang, Promise<void>>()

function loadRest(lang: Lang): Promise<void> {
  let load = restLoads.get(lang)
  if (!load) {
    load = loaders[lang].rest().then(({ default: rest }) => {
      const table = tables[lang]!
      for (const [key, value] of Object.entries(rest)) table.set(key, value)
    })
    // A failed load is tried again by the next screen.
    load.catch(() => restLoads.delete(lang))
    restLoads.set(lang, load)
  }
  return load
}

async function loadTable(lang: Lang): Promise<Table> {
  let table = tables[lang]
  if (!table) {
    const { default: first } = await loaders[lang].first!()
    table = tables[lang] ??= new Map(Object.entries(first))
  }
  if (restWanted) await loadRest(lang)
  return table
}

/**
 * Resolves with a module loaded after the first page once the rest of the messages are in, English and the language
 * shown. Every dynamic import in the app goes through it (scripts/messages-plugin.ts adds it).
 */
export function withMessages<T>(module: Promise<T>): Promise<T> {
  restWanted = true
  const lang = languageStore.get().lang
  // The language shown falls back to English for what doesn't load. English that doesn't load fails the import.
  return Promise.all([module, loadRest('en'), lang === 'en' ? null : loadRest(lang).catch(() => {})]).then(([loaded]) => loaded)
}

/** The language shown, and the choice it came from. The app remounts when `lang` changes. */
export const languageStore = createStore<{ lang: Lang; choice: LangChoice }>({ lang: 'en', choice: 'auto' })
let current: Table = english
let ready = false
let latestApply = 0

async function apply(choice: LangChoice) {
  const request = ++latestApply
  const lang = resolveLanguage(choice)
  let table = english
  try {
    table = await loadTable(lang)
  } catch {
    // A chunk that can't load (a build replaced underneath an open tab) leaves the UI in English.
  }
  if (request !== latestApply) return
  current = table
  ready = true
  if (typeof document !== 'undefined') document.documentElement.lang = table === english ? 'en' : lang
  languageStore.set({ lang: table === english ? 'en' : lang, choice })
}

/** Loads the saved or browser language. Call before the first render. */
export const initLanguage = () => apply(savedChoice())

/** Switches language and remembers the choice in this browser. */
export async function setLanguage(choice: LangChoice) {
  try {
    if (choice === 'auto') localStorage.removeItem(STORAGE_KEY)
    else localStorage.setItem(STORAGE_KEY, choice)
  } catch {
    // Private browsing without storage: the choice lasts until the page reloads.
  }
  await apply(choice)
}

/** The printer's clock, which every time follows. The app remounts when it changes. */
export const clockStore = createStore<ClockHours>(savedClock())

/** Takes the printer's clock, and keeps it in this browser for the next load. */
export function setClock(hours: 12 | 24) {
  try {
    localStorage.setItem(PRINTER_CLOCK_KEY, String(hours))
  } catch {
    // Private browsing without storage: the next load starts on the browser's clock until the printer says.
  }
  if (clockStore.get() !== hours) clockStore.set(hours)
}

/**
 * The locale for dates, times, and lists: the browser's own when it's in the language shown, so an en-GB browser keeps
 * its date order. Otherwise the language shown, with the browser's region and clock, so a de-DE browser reading English
 * gets 9 Dec, 15:04 and not Dec 9, 3:04 PM. The printer's clock, once known, replaces the browser's.
 */
export function locale(clock: ClockHours = clockStore.get()): string {
  const lang = languageStore.get().lang
  const own = typeof navigator === 'undefined' ? '' : navigator.language
  // Working it out builds Intl objects, tens of microseconds on a browser in another language, and dates, times and
  // sorts ask for it per value.
  const key = `${lang} ${clock} ${own}`
  if (resolved?.key === key) return resolved.locale
  const ownLanguage = own && own.toLowerCase().split('-')[0] === lang
  let value: string
  try {
    const region = own && !ownLanguage ? new Intl.Locale(own).maximize().region : undefined
    const hourCycle = clock === 24 ? 'h23' : clock === 12 ? 'h12' : own && !ownLanguage ? new Intl.DateTimeFormat(own, { hour: 'numeric' }).resolvedOptions().hourCycle : undefined
    const base = ownLanguage ? own : lang
    value = region || hourCycle ? new Intl.Locale(base, { region, hourCycle }).toString() : base
  } catch {
    value = lang
  }
  resolved = { key, locale: value }
  formats.clear()
  return value
}
let resolved: { key: string; locale: string } | null = null

// Formatters for the locale shown, by kind and options. Each is built once, where toLocaleString() and localeCompare()
// build a new one on every call.
const formats = new Map<string, Intl.DateTimeFormat | Intl.Collator | Intl.NumberFormat>()
function cached<T extends Intl.DateTimeFormat | Intl.Collator | Intl.NumberFormat>(kind: string, options: object | undefined, make: (locale: string) => T): T {
  const at = locale()
  const key = `${kind} ${JSON.stringify(options ?? {})}`
  let format = formats.get(key) as T | undefined
  if (!format) formats.set(key, (format = make(at)))
  return format
}

/**
 * A date and time format in the locale shown. With no date or time fields given it shows the date, as
 * `toLocaleDateString()` does; pass the fields `toLocaleTimeString()` or `toLocaleString()` would show.
 */
export const dateTimeFormat = (options?: Intl.DateTimeFormatOptions) => cached('date', options, (at) => new Intl.DateTimeFormat(at, options))

/** A collator for sorting text in the locale shown, as `localeCompare(other, locale(), options)` sorts. */
export const collator = (options?: Intl.CollatorOptions) => cached('collator', options, (at) => new Intl.Collator(at, options))

/** A number format in the locale shown. */
export const numberFormat = (options?: Intl.NumberFormatOptions) => cached('number', options, (at) => new Intl.NumberFormat(at, options))

function pick(table: Table, lang: Lang, key: string, count: unknown): string | undefined {
  if (typeof count === 'number') {
    const form = table.get(`${key}_${rules(lang).select(count)}`) ?? table.get(`${key}_other`)
    if (form != null) return form
  }
  return table.get(key)
}

const VAR = /\{\{\s*(\w+)\s*\}\}/g

export function interpolate(text: string, vars?: Vars): string {
  if (!vars) return text
  return text.replace(VAR, (whole, name: string) => {
    const v = vars[name]
    return v == null ? whole : String(v)
  })
}

/** A message in English, whatever the language shown, such as a column's name in an exported file. */
export function inEnglish(key: MessageKey): string {
  return pick(english, 'en', key, undefined) ?? key
}

/** The raw message for a key in the language shown, falling back to English, before values are filled in. */
export function message(key: MessageKey, count?: number): string {
  if (!ready && import.meta.env.DEV && import.meta.env.MODE !== 'test') {
    console.warn(`t('${key}') was called before the language loaded; call it while rendering, not at module level.`)
  }
  const lang = languageStore.get().lang
  return pick(current, lang, key, count) ?? pick(english, 'en', key, count) ?? key
}

/** A message in the language shown, with `{{name}}` filled from `vars`. `count` picks the plural form. */
export function t(key: MessageKey, vars?: Vars): string {
  return interpolate(message(key, typeof vars?.count === 'number' ? vars.count : undefined), vars)
}
