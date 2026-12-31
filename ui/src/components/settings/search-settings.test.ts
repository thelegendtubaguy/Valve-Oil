import { describe, expect, it } from 'vitest'
import { searchSettings, type SearchEntry } from './search-settings'

const runout = { section: 'printer', title: 'When a spool runs out', aliases: 'out of filament empty spool filament runout' }
const humidity = { section: 'printer', title: 'Box humidity warning', description: 'Warns when a spool in the Box gets damp.' }
const spool = { section: 'addons', title: 'Spoolman', description: 'Look up each spool.' }
const entries: SearchEntry[] = [humidity, spool, runout]
const find = (query: string) => searchSettings(entries, query, 'en')

describe('settings search', () => {
  it('ranks title matches above equally good matches in descriptions', () => {
    expect(find('spool')[0]).toBe(runout)
    expect(find('spoolman')[0]).toBe(spool)
    expect(find('when a spool runs out')[0]).toBe(runout)
  })

  it('matches descriptions and synonyms and requires every term', () => {
    expect(find('gets damp')).toEqual([humidity])
    expect(find('out of filament')).toEqual([runout])
    expect(find('filament damp')).toEqual([])
    expect(find(' - ')).toEqual([])
  })

  it('forgives a small typo without fuzzing short queries', () => {
    for (const query of ['humdity', 'humdiity', 'humadity', 'humdity warning']) {
      expect(find(query)).toEqual([humidity])
    }
    expect(find('bax')).toEqual([])
  })

  it('matches in the UI language, preserving non-Latin spelling', () => {
    const french = { section: 'printer', title: 'Éclairage', aliases: 'lumière' }
    const japanese = { section: 'printer', title: 'ベッドレベリング' }
    expect(searchSettings([french], 'ECLAIRAGE', 'fr')).toEqual([french])
    expect(searchSettings([french], 'lumiere', 'fr')).toEqual([french])
    expect(searchSettings([french], 'éclariage', 'fr')).toEqual([french])
    expect(searchSettings([japanese], 'ベッド', 'ja')).toEqual([japanese])
    expect(searchSettings([japanese], 'ヘット', 'ja')).toEqual([])
  })
})
