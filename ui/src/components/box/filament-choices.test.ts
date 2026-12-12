import { describe, expect, it } from 'vitest'
import fixture from '../../qidi/__tests__/fixtures/filament-0.4.json'
import { QIDI_BOX_EXTERNAL_SLOT, parseQidiFilamentDatabase, type QidiBoxSlot, type QidiFilament } from '../../qidi/qidi-box'
import { FILAMENT_PALETTE } from './filament-palette'
import { brandsOf, colorLabel, familiesOf, familyOf, filamentForType, inUseColors, paletteColor, productLabel, productsOf, sameAsSlots, slotSaveLines, typeLabel, typesOf } from './filament-choices'

// The Max 4's filament-0.4.json on 01.01.07.02.
const DB = parseQidiFilamentDatabase(fixture)
const byName = (name: string) => DB.find((f) => f.name === name)!

describe('material families', () => {
  it('reads the whole database', () => {
    expect(DB).toHaveLength(202)
  })

  it('groups every type by family, in the fixed order', () => {
    expect(familiesOf(DB)).toEqual(['PLA', 'PETG', 'ABS', 'ASA', 'TPU', 'PA', 'PC', 'PET', 'PPS', 'PPA', 'PEBA', 'PVA'])
    // Supports go with what they support, nylons with PA, and PC-ABS-FR with PC.
    expect(['PLA-S', 'ABS-S', 'PA-S', 'PAHT-S', 'PA6-CF', 'PA12-CF', 'PAHT', 'UltraPA-CF25', 'PC-ABS-FR', 'PPA-CF', 'PET-CF'].map(familyOf)).toEqual(['PLA', 'ABS', 'PA', 'PA', 'PA', 'PA', 'PA', 'PA', 'PC', 'PPA', 'PET'])
  })

  it("lists PLA's types plain first and support last", () => {
    const types = typesOf(DB, 'PLA')
    expect(types).toEqual(['PLA', 'PLA-CF', 'PLA-AERO', 'PLA-S'])
    expect(types.map((type) => typeLabel(type, types))).toEqual(['PLA', 'PLA-CF', 'PLA Aero', 'Support'])
  })

  it("lists PA's types, with each support named for its material", () => {
    const types = typesOf(DB, 'PA')
    expect(types).toEqual(['PA', 'PAHT-CF', 'PA6-CF', 'PA-CF', 'PA12-CF', 'PA6-GF', 'PAHT', 'PAHT-GF', 'UltraPA', 'UltraPA-CF25', 'PA-S', 'PAHT-S'])
    expect(typeLabel('PA-S', types)).toBe('Support')
    expect(typeLabel('PAHT-S', types)).toBe('PAHT Support')
  })

  it('shows no types for a family with one', () => {
    expect(typesOf(DB, 'PVA')).toEqual(['PVA'])
  })

  it('puts a family QIDI adds later after the known ones, A to Z', () => {
    const extra: QidiFilament[] = [...DB, { id: 'QFQ01', name: 'Generic POM', type: 'POM', vendor: 'Generic' }, { id: 'QFQ02', name: 'Generic HIPS', type: 'HIPS', vendor: 'Generic' }]
    expect(familiesOf(extra).slice(-3)).toEqual(['PVA', 'HIPS', 'POM'])
  })
})

describe('brands and filaments', () => {
  it('lists Generic first, then the rest A to Z whatever their case', () => {
    expect(brandsOf(DB, 'PLA')).toEqual(['Generic', 'Anycubic', 'Bambu', 'Creality', 'Elegoo', 'HATCHBOX', 'Overture', 'Polymaker', 'QIDI'])
  })

  it("names QIDI's PLA filaments without the brand and type", () => {
    expect(productsOf(DB, 'PLA', 'QIDI').map(productLabel)).toEqual(['Basic', 'Matte Basic', 'Rapido', 'Matte Rapido', 'Metal Rapido', 'Silk', 'Wood Rapido'])
  })

  it('keeps a name the type would empty, and names that start otherwise', () => {
    expect(productLabel(byName('Bambu PLA'))).toBe('PLA')
    expect(productLabel(byName('Creality CR-PLA Fluo'))).toBe('CR-PLA Fluo')
    // Every Bambu PLA filament is offered.
    expect(productsOf(DB, 'PLA', 'Bambu')).toHaveLength(18)
  })

  it('keeps the brand for a new type, or else picks Generic, then QIDI, then the first brand', () => {
    expect(filamentForType(DB, 'PLA-CF', 'Creality')?.vendor).toBe('Creality')
    expect(filamentForType(DB, 'TPU', 'Polymaker')?.vendor).toBe('Generic')
    // PLA-CF has no Generic, and only Anycubic and Bambu make PVA.
    expect(filamentForType(DB, 'PLA-CF', 'Polymaker')?.vendor).toBe('QIDI')
    expect(filamentForType(DB, 'PVA', 'Polymaker')?.vendor).toBe('Anycubic')
  })
})

describe('named colors', () => {
  it('has 36 colors in #RRGGBB, each once', () => {
    expect(FILAMENT_PALETTE).toHaveLength(36)
    expect(new Set(FILAMENT_PALETTE.map((c) => c.hex)).size).toBe(36)
    for (const c of FILAMENT_PALETTE) expect(c.hex).toMatch(/^#[0-9A-F]{6}$/)
  })

  it('names a palette color whatever its case', () => {
    expect(colorLabel('#33373D')).toBe('Charcoal')
    expect(colorLabel('#33373d')).toBe('Charcoal')
    expect(paletteColor('#e5484d')?.key).toBe('red')
  })

  it('reads a removed color as custom with its hex', () => {
    expect(paletteColor('#F2EFE8')).toBeUndefined()
    expect(colorLabel('#f2efe8')).toBe('Custom #F2EFE8')
    // QIDI's numbered colors on earlier firmware aren't custom.
    expect(colorLabel('#F2EFE8', false)).toBe('#F2EFE8')
  })
})

const slot = (index: number, filamentId: string | null, color: string | null, present = filamentId != null): QidiBoxSlot => ({
  index,
  label: index === QIDI_BOX_EXTERNAL_SLOT ? 'Ext' : `${Math.floor(index / 4) + 1}${'ABCD'[index % 4]}`,
  present: index === QIDI_BOX_EXTERNAL_SLOT || present,
  filamentId,
  name: null,
  type: null,
  vendor: null,
  color,
  minTemp: null,
  maxTemp: null,
  boxMaxTemp: null,
  reading: false,
})

// Four Boxes and the external spool. 1A holds the spool to run into 1B; 1D is empty but has a saved filament.
const SLOTS: QidiBoxSlot[] = [
  slot(0, 'QFA01', '#33373D'), slot(1, 'QFA90', '#E5484D'), slot(2, 'QFG00', '#2F6BFF'), slot(3, 'QFA00', '#FFFFFF', false),
  slot(4, 'QFA00', '#FFFFFF'), slot(5, 'QFA00', '#000000'), slot(6, 'QFZ23', '#E46FA8'), slot(7, 'QFZ27', '#B87333'),
  slot(8, 'QFB01', '#8A8F98'), slot(9, 'QFB01', '#000000'), slot(10, 'QFA50', '#33373D'), slot(11, 'QFG50', '#000000'),
  slot(12, 'QFY19', '#30A46C'), slot(13, 'QFY19', '#F5C542'), slot(14, 'QFW27', '#4CC9F0'), slot(15, 'QFU01', '#FF7A1A'),
  slot(QIDI_BOX_EXTERNAL_SLOT, 'QFZ27', '#D9B44A'),
]

describe('Same as', () => {
  it('lists every other slot holding filament and the external spool, in slot order', () => {
    expect(sameAsSlots(SLOTS, 1).map((s) => s.label)).toEqual(['1A', '1C', '2A', '2B', '2C', '2D', '3A', '3B', '3C', '3D', '4A', '4B', '4C', '4D', 'Ext'])
  })

  it('leaves out an external spool with no saved filament', () => {
    const slots = SLOTS.map((s) => (s.index === QIDI_BOX_EXTERNAL_SLOT ? { ...s, filamentId: null } : s))
    expect(sameAsSlots(slots, 1).map((s) => s.label)).not.toContain('Ext')
  })

  it("saves the source slot's filament and color", () => {
    const source = SLOTS[0]
    const edited = SLOTS[1]
    const lines = slotSaveLines(1, { filament: source.filamentId, color: source.color, vendor: null }, { filament: edited.filamentId, color: edited.color, vendor: null }, true)
    expect(lines).toEqual([`SAVE_VARIABLE VARIABLE=filament_slot1 VALUE='"QFA01"'`, `SAVE_VARIABLE VARIABLE=color_slot1 VALUE="['33373D']"`])
  })

  it("also saves the source slot's vendor on firmware without the database", () => {
    const colorIds = { '#33373D': '7', '#E5484D': '2' }
    const lines = slotSaveLines(1, { filament: '3', color: '#33373D', vendor: '1' }, { filament: '5', color: '#E5484D', vendor: '0' }, false, colorIds)
    expect(lines).toEqual(['SAVE_VARIABLE VARIABLE=filament_slot1 VALUE=3', 'SAVE_VARIABLE VARIABLE=vendor_slot1 VALUE=1', 'SAVE_VARIABLE VARIABLE=color_slot1 VALUE=7'])
  })
})

describe('saving', () => {
  it('sends nothing when nothing changed, and leaves a removed color as it was', () => {
    const saved = { filament: 'QFA00', color: '#F2EFE8', vendor: null }
    expect(slotSaveLines(3, { ...saved, color: '#f2efe8' }, saved, true)).toEqual([])
  })

  it('sends only what changed', () => {
    expect(slotSaveLines(3, { filament: 'QFA00', color: '#8B1E2B', vendor: null }, { filament: 'QFA00', color: '#000000', vendor: null }, true)).toEqual([`SAVE_VARIABLE VARIABLE=color_slot3 VALUE="['8B1E2B']"`])
    expect(slotSaveLines(QIDI_BOX_EXTERNAL_SLOT, { filament: 'QFA01', color: '#000000', vendor: null }, { filament: 'QFA00', color: '#000000', vendor: null }, true)).toEqual([`SAVE_VARIABLE VARIABLE=filament_slot16 VALUE='"QFA01"'`])
  })

  it("doesn't save a color without an ID on firmware without the database", () => {
    expect(slotSaveLines(0, { filament: '1', color: '#123456', vendor: null }, { filament: '1', color: '#000000', vendor: null }, false, { '#000000': '0' })).toEqual([])
  })
})

describe('In use', () => {
  it('groups shared colors, each once with every slot holding it, the edited slot included', () => {
    const used = inUseColors(SLOTS, 1)
    expect(used.find((c) => c.hex === '#000000')?.slots).toEqual(['2B', '3B', '3D'])
    expect(used.find((c) => c.hex === '#33373D')?.slots).toEqual(['1A', '3C'])
    expect(used.find((c) => c.hex === '#E5484D')?.slots).toEqual(['1B'])
    // A color outside the palette is offered as it is.
    expect(used.find((c) => c.hex === '#D9B44A')?.slots).toEqual(['Ext'])
    // 1D is empty.
    expect(used.find((c) => c.hex === '#FFFFFF')?.slots).toEqual(['2A'])
  })

  it('groups colors whatever their case', () => {
    const slots = [slot(0, 'QFA00', '#e5484d'), slot(1, 'QFA00', '#E5484D')]
    expect(inUseColors(slots, 0)).toEqual([{ hex: '#E5484D', slots: ['1A', '1B'] }])
  })

  it("offers only QIDI's colors on firmware without the database", () => {
    expect(inUseColors(SLOTS, 1, ['#000000', '#e5484d']).map((c) => c.hex)).toEqual(['#E5484D', '#000000'])
  })
})
