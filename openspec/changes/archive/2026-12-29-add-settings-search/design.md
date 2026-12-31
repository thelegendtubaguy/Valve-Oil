## Context

Settings already defines its sections and their routes, and builds the Printer rows from the connected printer's capabilities. Some service-backed sections only know which settings to show once they open.

## Goals

Keep search in Settings and reuse the same labels, visibility rules, and navigation as the existing settings.

## Decisions

- Rank names, descriptions, and translated search terms in the browser. A small matcher covers the Settings list without a new dependency, service call, or model.
- Use the existing capability checks for Printer rows. Link straight to named rows when their availability is known, and offer a section link when its contents need to load first.
- Use the existing Settings routes for navigation. Give row results a stable target so focus and scrolling can follow after the destination renders.

## Risks / Trade-offs

Settings and search can get out of step when a capability changes. Derive availability from the same conditions as the settings and cover Box and printer differences in tests.
