# Tasks

## 1. Service

- [x] 1.1 Crop baseline JPEG pictures on block edges, tested pixel for pixel against the whole picture, with damaged pictures.
- [x] 1.2 Read and set the camera's controls and sizes, tested with what the Max 4's, Plus 5's, and Smart 5's cameras list.
- [x] 1.3 Save them in `crowsnest.conf` and put a resolution back that the camera doesn't start with, with interface tests.
- [x] 1.4 Serve the zoomed stream and stills to all viewers from one connection, with interface tests.

## 2. Installer

- [x] 2.1 Install the service and its socket, and test install, update, and uninstall.
- [x] 2.2 Route the camera's viewers by the zoom, tested in a real nginx, with the earlier routes upgraded.

## 3. Valve Oil UI

- [x] 3.1 Add the picture dialog with its live view, zoom, and Advanced, with tests, and lead search to its settings.
- [x] 3.2 Translate the new text.

## 4. Docs

- [x] 4.1 Update the docs, changelog, and specs, and check them with `scripts/check_docs.py` and `openspec validate --specs`.
