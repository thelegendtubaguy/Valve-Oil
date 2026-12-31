## Context

crowsnest runs ustreamer, which passes the camera's JPEG pictures on unchanged. The printers have no video hardware, about 280 MB of free memory, and two of their four cores are Klipper's. Decoding and encoding every picture again would cost far more than streaming does.

## Goals

An operator sees each change as they make it, and a zoom that everything showing the camera has, at no cost while it isn't used.

## Decisions

- The picture controls are set with `v4l2-ctl`, which crowsnest needs too, and saved in the camera's `v4l2ctl` option, which crowsnest already applies when it starts. Editing the file by hand still works, and a QIDI firmware update carries it over with the rest of the file.
- The zoom cuts whole blocks out of the JPEG without decoding the picture, so nothing is lost and it takes about 14 ms for a 1080p picture on a Plus 5, measured. The viewer enlarges it.
- A file that exists only while the camera is zoomed in tells nginx where to send viewers. Without it they reach ustreamer as before, so a camera that isn't zoomed depends on nothing new. nginx turns to ustreamer when the service doesn't answer.
- The service starts from a socket and ends when unused, as the network share's does.
- The zoom is kept during a print with a timelapse. The video needs every frame in one size.
- The VO screen doesn't have these settings. It shows no camera picture, so an operator couldn't see what a change does.

## Risks / Trade-offs

- A zoomed stream has at most 10 pictures a second, which bounds what it takes from the printer.
- The zoomed part starts on a multiple of 16 pixels, so dragging moves in small steps.
- A viewer that opened the stream before the zoom keeps the whole picture until it opens the stream again.
