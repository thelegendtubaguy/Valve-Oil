## Why

A Q2 owner with a QIDI Box reported looking through several Settings sections when they know what a setting does but forget its name or location. For example, searching for “out of filament” should find what the Box does when a spool runs out. See [issue #1021](https://github.com/thelegendtubaguy/Valve-Oil/issues/1021).

## What Changes

- Add search to Valve Oil UI's Settings. Match names, descriptions, and common terms in the UI's language, allowing for small typos.
- Open a result's section and bring the setting into view when its row is known. Use the printer's existing Settings visibility rules to decide which results to show.
- Search with the data already in the browser. Search lives in the browser's Settings navigation, where operators have a text keyboard and room to scan results.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `valve-oil-ui` gains search for settings and their sections.

## Impact

Valve Oil UI's Settings navigation, translated strings, tests, operator docs, and changelog.
