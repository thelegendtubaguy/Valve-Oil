# Proposal

## Why

Home's “No homing” label can paint outside its button in Russian, because the movement column is a fixed 74px wide. A column that sized itself from only the labels on screen would move or resize the jog wheel when homing completes or motor state changes.

## What Changes

- Size the movement-control column from every label it can show, including hidden conditional labels, while preserving the current minimum width.
- Keep the column and jog wheel stable across homing, motor-state and no-homing-toggle transitions.
- Widen the existing Home action-label requirement to cover all Home action buttons.
- Keep full translations, typography, command behavior, confirmation and print/pause restrictions unchanged.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `valve-oil-home-controls`: all Home action buttons contain their full localized labels, and movement controls keep their position and size as homing and motor state change.

## Impact

The movement grid in `ui/src/components/home-deck/deck.css` and its label markup in `ToolheadCard.tsx`. No state, command, dependency or translation changes.
