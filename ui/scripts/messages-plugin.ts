// Splits Valve Oil UI's messages in two. What the first page uses loads with it, and the rest loads with the first
// screen opened later. The first page is every module an entry reaches through static imports. A message is its own
// if one of those modules names its key, or the fixed start of a key built from a template, as scripts/check-i18n.mjs
// counts a message as used. Every dynamic import in the app waits for the rest
// (withMessages in src/i18n/index.ts), so a screen loaded later never draws a message that hasn't loaded.
//
// `virtual:vo-messages` exports the first page's English as `first`, and `loaders`, which load each language's other
// parts, another language's first part when it's chosen and each language's rest. The parts are flat objects of
// messages by key. Only a build splits them. The dev server and the tests put every message in the first part.
import { readdirSync, readFileSync } from 'node:fs'
import { dirname, join, relative, sep } from 'node:path'
import type { Plugin } from 'vite'

const ID = 'virtual:vo-messages'
const RESOLVED = '\0vo-messages'
const PLACEHOLDER = /(["'`])__VO_MESSAGES_([a-z]+)_(first|rest)__\1/g
const PLURAL = /_(zero|one|two|few|many|other)$/

type Table = Record<string, string>

function flatten(obj: unknown, prefix: string, into: Table): Table {
  for (const [key, value] of Object.entries(obj as Record<string, unknown>)) {
    if (typeof value === 'string') into[prefix + key] = value
    else flatten(value, `${prefix}${key}.`, into)
  }
  return into
}

/** The keys and the fixed starts of template keys that a module's code names. */
export function keysNamed(code: string): { literals: Set<string>; prefixes: string[] } {
  const literals = new Set<string>()
  for (const match of code.matchAll(/(["'`])([\w.]+)\1/g)) literals.add(match[2])
  const prefixes = [...code.matchAll(/`(\w+\.[^`$]*)\$\{/g)].map((match) => match[1])
  return { literals, prefixes }
}

/** The messages of `table` whose keys any of `named` names, and the rest. */
export function splitMessages(table: Table, named: { literals: Set<string>; prefixes: string[] }[]): { first: Table; rest: Table } {
  const first: Table = {}
  const rest: Table = {}
  for (const [key, message] of Object.entries(table)) {
    const base = key.replace(PLURAL, '')
    const used = named.some(({ literals, prefixes }) => literals.has(key) || literals.has(base) || prefixes.some((prefix) => key.startsWith(prefix)))
    ;(used ? first : rest)[key] = message
  }
  return { first, rest }
}

export function messages(localesDir: string): Plugin {
  const languages = () => readdirSync(localesDir).filter((name) => !name.startsWith('.')).sort()
  const read = (lang: string): Table => {
    const table: Table = {}
    for (const file of readdirSync(join(localesDir, lang)).filter((name) => name.endsWith('.json')).sort()) {
      flatten(JSON.parse(readFileSync(join(localesDir, lang, file), 'utf8')), `${file.slice(0, -'.json'.length)}.`, table)
    }
    return table
  }
  let split = false
  // Each part's messages, worked out once the build knows the first page.
  let parts: Map<string, Table> | null = null

  return {
    name: 'valve-oil-messages',
    configResolved(config) {
      split = config.command === 'build' && !process.env.VITEST
    },
    resolveId(id) {
      if (id === ID || id.startsWith(`${ID}/`)) return RESOLVED + id.slice(ID.length)
    },
    load(id) {
      if (!id.startsWith(RESOLVED)) return
      for (const lang of languages()) for (const file of readdirSync(join(localesDir, lang))) this.addWatchFile(join(localesDir, lang, file))
      const part = (lang: string, which: 'first' | 'rest') => (split ? `JSON.parse("__VO_MESSAGES_${lang}_${which}__")` : JSON.stringify(which === 'first' ? read(lang) : {}))
      if (id === RESOLVED) {
        const loaders = languages().map((lang) => {
          const first = lang === 'en' ? '' : `first: () => import(${JSON.stringify(`${ID}/${lang}/first`)}), `
          return `${JSON.stringify(lang)}: { ${first}rest: () => import(${JSON.stringify(`${ID}/${lang}/rest`)}) }`
        })
        return `export const first = ${part('en', 'first')}\nexport const loaders = { ${loaders.join(', ')} }\n`
      }
      const [, lang, which] = id.slice(RESOLVED.length).split('/')
      return `export default ${part(lang, which as 'first' | 'rest')}\n`
    },
    // Every dynamic import in the app's own code waits for the rest of the messages.
    transform: {
      order: 'post',
      handler(code, id) {
        if (!/[\\/]src[\\/]/.test(id) || /[\\/]src[\\/]i18n[\\/]/.test(id) || /\.test\.tsx?$/.test(id) || id.includes('node_modules') || !code.includes('import(')) return
        const imports: { start: number; end: number }[] = []
        const walk = (node: unknown) => {
          if (!node || typeof node !== 'object') return
          if (Array.isArray(node)) return node.forEach(walk)
          const n = node as { type?: string; start: number; end: number; source?: { type: string; value?: unknown } }
          if (n.type === 'ImportExpression' && typeof n.source?.value === 'string' && n.source.value.startsWith('.')) imports.push({ start: n.start, end: n.end })
          for (const value of Object.values(n)) if (value && typeof value === 'object') walk(value)
        }
        walk(this.parse(code))
        if (!imports.length) return
        let out = code
        for (const { start, end } of imports.sort((a, b) => b.start - a.start)) out = `${out.slice(0, start)}__voWithMessages(${out.slice(start, end)})${out.slice(end)}`
        // On the first line, so every other line keeps its number.
        const index = relative(dirname(id.split('?')[0]), join(localesDir, '..', 'index.ts')).split(sep).join('/')
        return { code: `import { withMessages as __voWithMessages } from ${JSON.stringify(index.startsWith('.') ? index : `./${index}`)};${out}`, map: null }
      },
    },
    buildEnd() {
      if (!split) return
      // The first page is every module an entry reaches through static imports.
      const seen = new Set<string>()
      const named: ReturnType<typeof keysNamed>[] = []
      const visit = (id: string) => {
        if (seen.has(id)) return
        seen.add(id)
        const info = this.getModuleInfo(id)
        if (!info) return
        if (/[\\/]src[\\/]/.test(id) && !id.startsWith('\0') && info.code) named.push(keysNamed(info.code))
        info.importedIds.forEach(visit)
      }
      for (const id of this.getModuleIds()) if (this.getModuleInfo(id)?.isEntry) visit(id)
      if (!named.length) this.error('No module of the first page was found to split the messages by')
      parts = new Map()
      for (const lang of languages()) {
        const { first, rest } = splitMessages(read(lang), named)
        parts.set(`${lang}_first`, first)
        parts.set(`${lang}_rest`, rest)
      }
    },
    renderChunk(code) {
      if (!split || !code.includes('__VO_MESSAGES_')) return
      return {
        code: code.replace(PLACEHOLDER, (_whole, _quote, lang: string, which: string) => {
          const table = parts?.get(`${lang}_${which}`)
          if (!table) this.error(`No messages for ${lang} ${which}`)
          return JSON.stringify(JSON.stringify(table))
        }),
        map: null,
      }
    },
    generateBundle(_options, bundle) {
      for (const file of Object.values(bundle)) {
        if (file.type === 'chunk' && file.code.includes('__VO_MESSAGES_')) this.error(`${file.fileName} kept a messages placeholder`)
      }
    },
  }
}
