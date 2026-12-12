# Design

## Context

The VO screen records text through shared native widgets and persists screen preferences under `valve_oil_ui.vo_screen`. Existing copy is inline across screens, shared controls, status formatting, and screensavers; raw printer and operator values use the same drawing primitives.

## Goals / Non-Goals

**Goals:**
- Add one persistent English/Russian preference without altering printer behavior or Moonraker command semantics.
- Translate every Valve Oil-owned display surface while keeping raw external and user values untouched.
- Keep the 800×480 renderer and its existing font pipeline.

**Non-Goals:**
- Translating VO UI, QIDI's application, Klipper/Moonraker output, user data, or adding languages beyond Russian.

## Decisions

- Store a `language` value alongside the existing VO screen preferences. This reuses the screen settings round-trip and keeps English as a compatible missing/invalid-value default; a separate store would duplicate persistence behavior.
- Use a compact in-crate catalog and locale-aware formatting at owned display call sites. Translate only explicit owned messages rather than globally replacing strings in the renderer, so filenames, names, SSIDs, identifiers, and raw unknown errors cannot be changed by catalog collisions.
- Reuse the bundled Montserrat font and existing fitting/wrapping controls. Keep the Russian fixture views in redraw tests and render every native fixture in both languages before delivery; no rendering dependency is needed.

## Risks / Trade-offs

- [Russian text is wider than English] → Use existing fit/wrap behavior, widen or wrap controls without shrinking their normal type, and inspect 800×480 render output.
- [A copied display string is missed] → Inventory source literals and dynamic owned formatters, check every literal translation call against the catalog, and audit text recorded by every fixture.
- [Preference interoperability] → Default absent or invalid values to English and preserve all existing preference fields.

## Migration Plan

Existing preference records lack `language` and therefore retain English. Selecting Russian writes only the new preference key. Rolling back leaves the unknown stored key harmless to prior versions.
