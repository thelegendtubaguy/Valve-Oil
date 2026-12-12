## Why

A Valve Oil UI tab left on Home or Tune kept the camera streaming whether anyone looked or not. It streamed in a background tab, scrolled away, and after leaving the page, since Chrome keeps a removed image's MJPEG stream open. Each stream holds the camera at full capture on the printer, which costs 10 to 17% of a core, and sends every frame over its Wi-Fi, through prints. Home also kept a phone or tablet busy all print long with decorative animation (the light effect previews, the filament path's pulse, the progress bar), and several steppers and sliders lost quick input.

## What Changes

- The camera on Home and Tune streams only while the tab is shown and the camera is on screen, and stops when it leaves the page. One camera list serves every camera card and follows Moonraker's notice of camera changes.
- The light effect previews on Home's Fans and lights card run only while the Light control tab is on screen, on one shared frame loop, and draw an effect that doesn't change once. They hold still while a print runs or is paused. Outside prints they move as before.
- The filament path's pulse and the progress bar's shimmer animate on the compositor. The progress bar and the thumbnail fill move in steps of a tenth of a percent.
- Home re-renders less: its root reads only whether there is a job, the cards read the parts of the Box and the printer they show, the full temperature chart builds its lines once per history change, and the folded console and folded recent files card read nothing.
- Steppers count every quick click and send one change once the clicks stop. Sliders keep a drag or arrow keys when the printer's value changes meanwhile, and send arrow keys once they stop. A jog right after another is limited by where the first went.
- The filament library renders one layout, the Box sketch's pulse redraws only the reader and the tag, and the Box card's dialogs are built only while open.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `valve-oil-home-controls`: camera streams only while seen, the light preview holds still during a print, and quick stepper and slider input is kept.

## Impact

- `ui/src/screens/Home.tsx`, `ui/src/components/visibility.ts`, `ui/src/components/home-deck/`, `ui/src/components/control/`, `ui/src/components/box/`, `ui/src/components/printing/`, `ui/src/components/ui.tsx`, `ui/src/components/MiniConsole.tsx`, `ui/src/components/Panels.tsx`, `ui/src/components/PrintDialog.tsx`, `ui/src/components/updates/Install.tsx`, `ui/src/styles.css`.
- `ui/src/state/box.ts` exports `ensureFilamentLists`.
