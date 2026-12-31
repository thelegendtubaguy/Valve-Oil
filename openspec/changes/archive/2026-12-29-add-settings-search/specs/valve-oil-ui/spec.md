## ADDED Requirements

### Requirement: Search settings in Valve Oil UI
Valve Oil UI's Settings SHALL search names, descriptions, and common terms for available settings in the language shown, allowing small typos. Searching SHALL use only data the browser already has. Results SHALL open their section and bring the setting into view and highlight it when the result points to a row. Choosing a result SHALL leave settings unchanged.

#### Scenario: Find a setting by its purpose
- **WHEN** an operator searches in English for “out of filament” with a QIDI Box connected and the Box runout setting available
- **THEN** the results include the Box runout setting and its section
- **AND** activating that result with the keyboard opens the section, brings the setting into view, and highlights it

#### Scenario: A setting is unavailable on this printer
- **WHEN** an operator searches for the Box runout setting on a printer with no QIDI Box
- **THEN** the Box runout setting is absent from the results

#### Scenario: Find a setting in the displayed language
- **WHEN** an operator searches for an available setting's translated name with a small typo in a browser showing that language
- **THEN** the result uses the translated name and opens the same setting
