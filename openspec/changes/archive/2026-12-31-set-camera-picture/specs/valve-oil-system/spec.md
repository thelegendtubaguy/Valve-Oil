# Spec Delta

## ADDED Requirements

### Requirement: Operators set the camera's picture
Valve Oil UI's Settings SHALL set the picture controls the printer's own camera has, with the camera live beside them. A control SHALL apply at once, without restarting the camera, and SHALL be saved in `crowsnest.conf` so the camera has it after a restart. A manual value SHALL be offered only while its automatic one is off. Setting the camera SHALL need Moonraker's authorization.

#### Scenario: Brightness during a print
- **WHEN** an operator moves Brightness while a print runs
- **THEN** the live picture changes, crowsnest doesn't restart, and the camera has the same brightness after the printer restarts

#### Scenario: A camera without manual exposure
- **WHEN** an operator opens the settings of a camera whose only exposure mode is automatic, as the Smart 5's
- **THEN** no exposure setting is shown

#### Scenario: The camera refuses a value
- **WHEN** the camera doesn't take a value
- **THEN** the page says so and shows the value the camera has, and nothing is saved

### Requirement: The camera's own picture can be put back
Resetting the camera's picture SHALL put back the camera's own value of each control that was set. It SHALL keep an option for the camera in `crowsnest.conf` that Valve Oil doesn't offer, and SHALL be offered only while a control is set.

#### Scenario: An option the operator wrote
- **WHEN** an operator who wrote `focus_auto=0` in `crowsnest.conf` changes Contrast and then resets the picture
- **THEN** Contrast is the camera's own again, and `focus_auto=0` is still there

### Requirement: A new camera resolution never leaves the printer without a camera
The camera's resolution and frame rate SHALL be changed only between prints, since they restart the camera, and only to ones the camera lists. When the camera gives no picture with the new ones, the earlier ones SHALL be put back and the camera started with them.

#### Scenario: A resolution the camera doesn't start with
- **WHEN** an operator picks a resolution and the camera gives no picture after its restart
- **THEN** `crowsnest.conf` has the earlier resolution again, the camera streams with it, and the page says so

#### Scenario: During a print
- **WHEN** a print runs or is paused, or Moonraker doesn't answer
- **THEN** the resolution and frame rate aren't changed and the camera isn't restarted

### Requirement: The camera zooms for everyone who watches
Operators SHALL be able to zoom the printer's camera up to 4 times and choose the part it shows. Every viewer of the camera at the printer's `/webcam/` address SHALL get that part, as a stream and as a still, including Fluidd and Moonraker's timelapse. While the camera isn't zoomed, viewers SHALL reach its streamer as they do without Valve Oil. When the zoomed picture can't be made, they SHALL get the whole one. The zoom SHALL stay as it is while a print with a timelapse runs or is paused.

#### Scenario: Zoomed in
- **WHEN** an operator zooms to 2 and drags the picture to the nozzle
- **THEN** Valve Oil UI, Fluidd, and the next timelapse show that half of the picture's width and height

#### Scenario: The zoom's service doesn't answer
- **WHEN** a viewer opens the zoomed camera and the service that crops it doesn't answer
- **THEN** the viewer gets the camera's whole picture

#### Scenario: A timelapse print
- **WHEN** a print with a timelapse runs
- **THEN** the zoom can't be changed, so every frame has the same size and view

### Requirement: The zoom takes nothing from a print
The service that sets and crops the camera SHALL run only while its settings or a zoomed camera are in use. It SHALL crop each picture once for all viewers, at most 10 a second, below the priority of the services a print needs, off Klipper's CPUs, and with no more than a third of one core.

#### Scenario: Several viewers
- **WHEN** three browsers watch the zoomed camera
- **THEN** the camera has one connection for them, and each picture is cropped once

#### Scenario: Nobody watches
- **WHEN** the camera's settings are closed and nobody watches for a minute
- **THEN** the service ends
