import { describe, expect, it } from 'vitest'
import fixture from '../../qidi/__tests__/fixtures/filament-0.4.json'
import { QIDI_BOX_EXTERNAL_SLOT, parseQidiFilamentDatabase, type QidiBoxSlot, type QidiFilament } from '../../qidi/qidi-box'
import { FILAMENT_PALETTE } from './filament-palette'
import { libraryFilaments, libraryQidiShape, parseVoLibrary, withinNozzle, type VoLibrary } from '../../state/filament-library-model'
import { brandsOf, colorLabel, familiesOf, familyOf, filamentForType, inUseColors, libraryFilament, paletteColor, productLabel, productsOf, sameAsSlots, slotSaveLines, spoolFilament, spoolSlotLines, typeLabel, typesOf } from './filament-choices'
import { toSpool, type RawSpool } from '../spoolman/spoolman'
import type { BoxState } from '../../state/box-model'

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
  colors: color ? [color.toUpperCase()] : [],
  gradient: false,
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
    const lines = slotSaveLines(1, { filament: source.filamentId, look: source }, { filament: edited.filamentId, look: edited })
    expect(lines).toEqual([`SAVE_VARIABLE VARIABLE=filament_slot1 VALUE='"QFA01"'`, `SAVE_VARIABLE VARIABLE=color_slot1 VALUE="['33373D']"`])
  })
})

const one = (color: string) => ({ colors: [color], gradient: false })

describe('saving', () => {
  it('saves every color, and whether they blend before them, so no other look shows between the two', () => {
    const saved = { filament: 'QFA05', look: one('#000000') }
    const blended = { colors: ['#000000', '#a34342', '#A34342', '#FFFFFF'], gradient: true }
    expect(slotSaveLines(2, { filament: 'QFA05', look: blended }, saved)).toEqual([
      `SAVE_VARIABLE VARIABLE=vo_gradient_slot2 VALUE="['000000','A34342','FFFFFF']"`,
      `SAVE_VARIABLE VARIABLE=color_slot2 VALUE="['000000','A34342','FFFFFF']"`,
    ])
    const look = { colors: ['#000000', '#A34342', '#FFFFFF'], gradient: true }
    expect(slotSaveLines(2, { filament: 'QFA05', look: blended }, { filament: 'QFA05', look })).toEqual([])
    expect(slotSaveLines(2, { filament: 'QFA05', look: { ...look, gradient: false } }, { filament: 'QFA05', look })).toEqual([`SAVE_VARIABLE VARIABLE=vo_gradient_slot2 VALUE="[]"`])
    expect(slotSaveLines(2, { filament: 'QFA05', look: one('#000000') }, { filament: 'QFA05', look })).toEqual([
      `SAVE_VARIABLE VARIABLE=vo_gradient_slot2 VALUE="[]"`,
      `SAVE_VARIABLE VARIABLE=color_slot2 VALUE="['000000']"`,
    ])
  })

  it('sends nothing when nothing changed, and leaves a removed color as it was', () => {
    const saved = { filament: 'QFA00', look: one('#F2EFE8') }
    expect(slotSaveLines(3, { ...saved, look: one('#f2efe8') }, saved)).toEqual([])
  })

  it('sends only what changed', () => {
    expect(slotSaveLines(3, { filament: 'QFA00', look: one('#8B1E2B') }, { filament: 'QFA00', look: one('#000000') })).toEqual([`SAVE_VARIABLE VARIABLE=color_slot3 VALUE="['8B1E2B']"`])
    expect(slotSaveLines(QIDI_BOX_EXTERNAL_SLOT, { filament: 'QFA01', look: one('#000000') }, { filament: 'QFA00', look: one('#000000') })).toEqual([`SAVE_VARIABLE VARIABLE=filament_slot16 VALUE='"QFA01"'`])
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

  it('has each color of a spool of several', () => {
    const slots = [slot(0, 'QFA00', '#E5484D'), { ...slot(1, 'QFA00', null), colors: ['#000000', '#E5484D'] }]
    expect(inUseColors(slots, 0)).toEqual([{ hex: '#E5484D', slots: ['1A', '1B'] }, { hex: '#000000', slots: ['1B'] }])
  })
})

// The pickers read Valve Oil's filament library: QIDI's list as Valve Oil ships it, an operator's own PETG under their
// own brand, and a filament beyond the Max 4's 350 °C nozzle.
describe('from the filament library', () => {
  const entry = (id: string, vendor: string, type: string, nozzle: [number, number]) => ({ filament_id: id, filament_vendor: vendor, type, nozzle_temperature: nozzle })
  const library = parseVoLibrary({
    filaments: [
      ...Object.entries(fixture as Record<string, Record<string, unknown>>).map(([name, e]) => ({ id: e.filament_id, name, origin: 'valve_oil', entry: e })),
      { id: 'QFR01', name: 'QIDI PEEK-CF', origin: 'valve_oil', entry: entry('QFR01', 'QIDI', 'PEEK-CF', [370, 410]) },
      { id: 'QFJ00', name: 'Fennec PETG Pro', origin: 'own', entry: entry('QFJ00', 'Fennec', 'PETG', [235, 265]) },
      { id: 'QFJ01', name: 'Fennec PETG Glow', origin: 'own', entry: entry('QFJ01', 'Fennec', 'PETG', [235, 265]) },
    ],
    report: null,
    next_id: 'QFJ02',
  }) as VoLibrary
  const LIB = withinNozzle(libraryFilaments(libraryQidiShape(library)), 350)

  it('offers families in the fixed order, leaving out what the nozzle can’t print', () => {
    expect(familiesOf(LIB)).toEqual(['PLA', 'PETG', 'ABS', 'ASA', 'TPU', 'PA', 'PC', 'PET', 'PPS', 'PPA', 'PEBA', 'PVA'])
    expect(LIB.some((f) => f.id === 'QFR01')).toBe(false)
  })

  it("shows PLA's types with PLA first, and none for a family with one", () => {
    const types = typesOf(LIB, 'PLA')
    expect(types.map((type) => typeLabel(type, types))).toEqual(['PLA', 'PLA-CF', 'PLA Aero', 'Support'])
    expect(typesOf(LIB, 'PVA')).toEqual(['PVA'])
  })

  it("offers the operator's own brand for its type, with its filaments", () => {
    expect(brandsOf(LIB, 'PETG')).toContain('Fennec')
    expect(brandsOf(LIB, 'PETG')[0]).toBe('Generic')
    expect(productsOf(LIB, 'PETG', 'Fennec').map(productLabel)).toEqual(['Pro', 'Glow'])
    // Picking PETG keeps the brand when it makes PETG.
    expect(filamentForType(LIB, 'PETG', 'Fennec')?.name).toBe('Fennec PETG Pro')
    expect(filamentForType(LIB, 'PLA', 'Fennec')?.vendor).toBe('Generic')
  })
})

// An earlier firmware saved QIDI's numbered IDs, such as 5. The library has none, so the slot shows as not in it.
describe('a slot holding a legacy numeric ID', () => {
  const legacy = slot(0, '5', '#E5484D')

  it('finds no library filament, so the dialogs start with none chosen', () => {
    expect(libraryFilament(DB, legacy.filamentId)).toBeUndefined()
    expect(libraryFilament(DB, null)).toBeUndefined()
    expect(libraryFilament(DB, 'QFA00')?.name).toBe('QIDI PLA Basic')
  })

  it("is offered in Same as and In use, and saving a library filament over it writes the QF ID", () => {
    expect(sameAsSlots([legacy, SLOTS[1]], 1).map((s) => s.label)).toEqual(['1A'])
    expect(inUseColors([legacy], 1)).toEqual([{ hex: '#E5484D', slots: ['1A'] }])
    expect(slotSaveLines(0, { filament: 'QFA00', look: one('#E5484D') }, { filament: legacy.filamentId, look: legacy })).toEqual([`SAVE_VARIABLE VARIABLE=filament_slot0 VALUE='"QFA00"'`])
  })
})

describe("a Spoolman spool's filament", () => {
  // The VO screen's test library in data/filaments.rs, so both pick the same.
  const LIB: QidiFilament[] = [
    { id: 'QFA01', name: 'QIDI PLA Basic', type: 'PLA', vendor: 'QIDI' },
    { id: 'QFA02', name: 'QIDI PLA Matte', type: 'PLA', vendor: 'QIDI' },
    { id: 'QFB01', name: 'QIDI PETG Tough', type: 'PETG', vendor: 'QIDI' },
    { id: 'QFB12', name: 'Polymaker PETG', type: 'PETG', vendor: 'Polymaker' },
    { id: 'QFA30', name: 'Bambu PLA', type: 'PLA', vendor: 'Bambu' },
    { id: 'QFD01', name: 'Generic TPU 95A', type: 'TPU', vendor: 'Generic' },
  ]
  const spool = (material?: string, vendor?: string, name?: string, color: Partial<RawSpool['filament']> = { color_hex: '1e88e5' }) =>
    toSpool({
      id: 7,
      registered: '2026-01-01T00:00:00Z',
      archived: false,
      filament: { id: 3, registered: '2026-01-01T00:00:00Z', density: 1.24, diameter: 1.75, material, name, vendor: vendor ? { id: 1, registered: '2026-01-01T00:00:00Z', name: vendor } : undefined, ...color },
    })
  const slot = { filamentId: 'QFA01' }
  const id = (material?: string, vendor?: string, name?: string) => spoolFilament(LIB, slot, spool(material, vendor, name))?.filament

  it("takes the vendor's filament of that name, whatever the case", () => {
    expect(id('petg', 'polymaker', 'PETG')).toBe('QFB12')
    expect(id('PLA', 'QIDI', 'pla matte')).toBe('QFA02')
  })

  it("keeps the slot's own filament when it's that material from that vendor, or the spool names no vendor", () => {
    expect(id('PLA', 'QIDI', 'Galaxy')).toBe('QFA01')
    expect(id('PLA')).toBe('QFA01')
  })

  it("takes the vendor's first of the material, else the material's as a type choice lands on it", () => {
    expect(id('PLA', 'Bambu')).toBe('QFA30')
    expect(id('PETG', 'Overture')).toBe('QFB01')
  })

  it('leaves the slot as it is for a material the library lacks, or none', () => {
    expect(spoolFilament(LIB, slot, spool('PLA+', 'QIDI'))).toBeNull()
    expect(spoolFilament(LIB, slot, spool(undefined, 'QIDI'))).toBeNull()
  })

  it("takes all the spool's colors and whether they blend, without Spoolman's alpha", () => {
    expect(spoolFilament(LIB, slot, spool('PETG', 'Polymaker'))).toEqual({ filament: 'QFB12', look: one('#1E88E5') })
    expect(spoolFilament(LIB, slot, spool('PETG', 'Polymaker', undefined, { multi_color_hexes: 'D93A3A,2F6BFF' }))?.look).toEqual({ colors: ['#D93A3A', '#2F6BFF'], gradient: false })
    expect(spoolFilament(LIB, slot, spool('PETG', 'Polymaker', undefined, { multi_color_hexes: 'D93A3A,2F6BFF', multi_color_direction: 'longitudinal' }))?.look.gradient).toBe(true)
    expect(spoolFilament(LIB, slot, spool('PETG', 'Polymaker', undefined, { color_hex: 'D93A3A80' }))?.look).toEqual(one('#D93A3A'))
    expect(spoolFilament(LIB, slot, spool('PETG', 'Polymaker', undefined, {}))?.look.colors).toEqual([])
  })

  it("goes by the filament's ID for a spool of the printer's library alone, and by the rest once that filament is gone", () => {
    const renamed = spool('PLA', 'Fennec', 'Fennec PETG', { external_id: 'QFB12', color_hex: '1BAF7A' })
    expect(spoolFilament(LIB, slot, renamed, true)).toEqual({ filament: 'QFB12', look: one('#1BAF7A') })
    // A Spoolman server puts its own IDs there.
    expect(spoolFilament(LIB, slot, renamed)?.filament).toBe('QFA01')
    expect(spoolFilament(LIB, slot, spool('PETG', 'Polymaker', undefined, { external_id: 'QFZ99' }), true)?.filament).toBe('QFB12')
  })

  describe('the lines a choice adds', () => {
    const s1: QidiBoxSlot = { index: 1, label: '1B', present: true, filamentId: 'QFA01', colors: ['#F2F2F2'], gradient: false } as unknown as QidiBoxSlot
    const box = (over: Partial<BoxState> = {}) => ({ slots: [s1], canEditFilament: true, busy: false, spareSlots: [], ...over }) as BoxState

    it("save the slot's filament and color, as its Save would", () => {
      expect(spoolSlotLines(box(), LIB, 1, spool('PETG', 'Polymaker'))).toEqual([
        `SAVE_VARIABLE VARIABLE=filament_slot1 VALUE='"QFB12"'`,
        `SAVE_VARIABLE VARIABLE=color_slot1 VALUE="['1E88E5']"`,
      ])
      expect(spoolSlotLines(box(), LIB, 1, spool('PLA', 'QIDI', undefined, { color_hex: 'f2f2f2' }))).toEqual([])
    })

    it("save all the colors of a spool, here or on a Spoolman server", () => {
      const two = spool('PETG', 'Polymaker', undefined, { external_id: 'QFB12', multi_color_hexes: 'D93A3A,2F6BFF' })
      const lines = [`SAVE_VARIABLE VARIABLE=filament_slot1 VALUE='"QFB12"'`, `SAVE_VARIABLE VARIABLE=color_slot1 VALUE="['D93A3A','2F6BFF']"`]
      expect(spoolSlotLines(box(), LIB, 1, two, true)).toEqual(lines)
      expect(spoolSlotLines(box(), LIB, 1, two)).toEqual(lines)
    })

    it('are none for a slot a print may use, no slot, no spool, or no library', () => {
      expect(spoolSlotLines(box({ busy: true }), LIB, 1, spool('PETG'))).toEqual([])
      expect(spoolSlotLines(box({ busy: true, spareSlots: [1] }), LIB, 1, spool('PETG'))).toHaveLength(2)
      expect(spoolSlotLines(box(), LIB, null, spool('PETG'))).toEqual([])
      expect(spoolSlotLines(box(), LIB, 1, null)).toEqual([])
      expect(spoolSlotLines(box({ canEditFilament: false }), LIB, 1, spool('PETG'))).toEqual([])
    })
  })
})
