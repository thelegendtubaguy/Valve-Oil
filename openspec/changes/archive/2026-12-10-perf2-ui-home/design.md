## Context

Valve Oil UI's Home is the page operators leave open on a desktop, a tablet, or a phone for whole prints. The camera is an `<img>` on the camera's MJPEG stream, shared by Home's camera card and each Tune tab (`CameraView`). ustreamer runs with `--slowdown`, so with no stream client it captures about one frame a second, and any client puts it back at full capture. Taking an `<img>` out of the page doesn't end its stream in Chrome until the image is garbage collected. Removing its `src` attribute ends it at once without an error event.

## Decisions

- **Seen means tab shown and on screen.** `usePageVisible` follows `visibilitychange`. `useOnScreen` is an IntersectionObserver with a 100 px margin, so the stream starts just before the camera scrolls in. Returning starts the stream on a new URL (`vo_retry`), so the browser can't show a cached frame. A failed stream's retries wait while it's unseen, and a camera that gave up (after three retries) stays given up until Retry.
- **One camera list.** A module store, loaded when the connection opens and replaced by `notify_webcams_changed`, so Home and each Tune tab no longer fetch the list on every mount and Klipper start.
- **Light previews.** Each strip draws the frame at the current time when anything it shows changes, and joins one shared `requestAnimationFrame` loop only while it animates: the Light control tab shown, the card on screen, no print running or paused, and an effect that changes over time (not solid, off, or the status light showing a print's progress). Frames write only the cells whose color changed. The rate outside prints stays the display's.
- **Animations on the compositor.** The filament path's pulse is a glow on a pseudo-element that grows and fades with `transform` and `opacity`, in place of a `box-shadow` animation that repainted every frame.
- **Stepper bursts.** `stepBurst` keeps the value the clicks asked for. It is sent 400 ms after the last click, and shown until the printer reports it or for 3 s. A burst that ends where the printer already is sends nothing. A stepper that goes away sends what's waiting.
- **Jogs.** Klipper's `toolhead.position` is the commanded position, so it's right once reported. A jog within 2 s of the last on the same axis, while the report still shows where that one started, starts from where it went. A jog Klipper refuses clears this.
- **Narrow reads.** `useBoxSelect` derives the Box inside a selector and compares the picked value, for cards that show one or two things from it. It loads the filament lists as `useBox()` does.

## Risks / Trade-offs

- A camera coming back into view is black for the moment its first frame takes.
- A stepper's change reaches the printer 400 ms after the last click instead of at the first.
