# Proposal

## Why

The VO touchscreen is English-only although it is used directly at the printer. Operators need a persistent Russian interface without changing printer commands, stored identities, or external messages.

## What Changes

- Add English and Russian interface language choices to VO screen settings; English remains the default.
- Persist the selected language in the existing `vo_screen` preference record and render Russian for all Valve Oil-owned screen copy when selected.
- Keep printer commands, external and user-provided strings, identifiers, and unknown raw errors unchanged.
- Cover localized rendering with fixtures and native redraw/render checks.

## Capabilities

### New Capabilities

- None.

### Modified Capabilities

- `valve-oil-screen`: the VO screen exposes a persistent interface-language preference and renders its owned interface in the selected language.

## Impact

- `rust/crates/vo-screen/` display copy, settings state, preference commands, fixtures, and rendering tests.
- No new dependencies, printer protocol changes, or changes to VO UI language behavior.
