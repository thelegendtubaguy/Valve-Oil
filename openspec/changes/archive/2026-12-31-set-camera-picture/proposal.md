## Why

Operators edit the camera's brightness or resolution in `crowsnest.conf` by hand, over SSH or in a config editor, without seeing the picture change. None of the printers' cameras can zoom.

## What Changes

- **Picture** beside the printer's camera in Settings → Camera and timelapse sets the camera's own picture controls, its resolution and frame rate, and a zoom, with the camera live.
- A new service, `vo-camera`, sets the camera and crops its stream while it is zoomed in. nginx sends the camera's viewers to it only then.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `valve-oil-system` gains setting the camera's picture, resolution, and zoom.

## Impact

`vo-services camera`, its systemd units, the nginx routes, Valve Oil UI's camera settings and search, translations, docs, and the changelog.
