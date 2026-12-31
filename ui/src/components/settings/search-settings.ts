import type { Route } from '../../lib/router'

export type SearchEntry = {
  section: string
  /** The row's stable ID, omitted for results that open a section. */
  id?: string
  title: string
  description?: string
  aliases?: string
  /** The result's page when it isn't a section of Settings. */
  route?: [Route, ...string[]]
  /** The options dialog the row is in, which opens over Settings. */
  dialog?: 'toolhead' | 'preview' | 'camera'
}

function normalize(text: string, language: string) {
  return text.toLocaleLowerCase(language)
    .normalize('NFKD')
    .replace(/(\p{Script=Latin})\p{M}+/gu, '$1')
    .normalize('NFC')
    .replace(/[^\p{L}\p{M}\p{N}]+/gu, ' ')
    .trim()
}

/** One substitution, insertion, deletion, or adjacent transposition. */
function oneTypo(query: string, word: string) {
  let a = [...query]
  let b = [...word]
  if (a.length > b.length) [a, b] = [b, a]
  if (a.length < 3 || b.length - a.length > 1) return false
  const i = a.findIndex((char, index) => char !== b[index])
  if (i < 0) return true
  if (a.length < b.length) return a.slice(i).join('') === b.slice(i + 1).join('')
  if (a.slice(i + 1).join('') === b.slice(i + 1).join('')) return true
  return a[i] === b[i + 1] && a[i + 1] === b[i] && a.slice(i + 2).join('') === b.slice(i + 2).join('')
}

function wordScore(term: string, text: string, words: string[]) {
  if (words.includes(term)) return 8
  if (words.some((word) => word.startsWith(term))) return 6
  if (text.includes(term)) return 4
  if (term.length >= 4 && words.some((word) => oneTypo(term, word))) return 1
  return 0
}

/** Rank names ahead of descriptions or aliases of the same quality. All query terms must match. */
export function searchSettings(entries: readonly SearchEntry[], query: string, language: string): SearchEntry[] {
  const phrase = normalize(query, language)
  if (!phrase) return []
  const terms = [...new Set(phrase.split(' '))]
  return entries.flatMap((entry) => {
    const title = normalize(entry.title, language)
    const fields = [title, normalize(entry.aliases ?? '', language), normalize(entry.description ?? '', language)]
      .map((text, index) => ({ text, words: text.split(' '), weight: 3 - index }))
    let score = 0
    for (const term of terms) {
      const best = Math.max(...fields.map(({ text, words, weight }) => {
        const match = wordScore(term, text, words)
        return match ? match * 4 + weight : 0
      }))
      if (!best) return []
      score += best
    }
    if (title === phrase) score += 16
    else if (terms.length > 1 && title.startsWith(phrase)) score += 8
    return [{ entry, score }]
  }).sort((a, b) => b.score - a.score).map(({ entry }) => entry)
}
