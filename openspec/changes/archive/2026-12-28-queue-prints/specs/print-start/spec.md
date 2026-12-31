# Spec Delta

## MODIFIED Requirements

### Requirement: A print scheduled for a set time
Valve Oil UI's print dialog and the VO screen's print options SHALL offer to start the file later, at a date and time up to 7 days ahead, wherever they offer to start it now. The printer SHALL hold one scheduled print, which a new schedule replaces, with the choices made for it, and SHALL start it at its time as the print dialog starts a print. It SHALL refuse a schedule while a print runs or is paused. Once another print has started, it SHALL join the queue at its time instead.

#### Scenario: Scheduled print starts
- **WHEN** an operator schedules a file with Box slots, a mesh, and the polar cooler chosen, and its time comes with the printer idle
- **THEN** the print starts with those choices, as it would from Start

#### Scenario: Another print starts first
- **WHEN** a print starts before the scheduled time, from a slicer, either UI, or the power-loss resume
- **THEN** the scheduled print stays scheduled, and at its time it is the next print in the queue and starts only once the operator says that the plate is clear

#### Scenario: Scheduling during a print
- **WHEN** a print runs or is paused
- **THEN** neither UI offers Later, and the printer refuses a schedule

### Requirement: A scheduled print through restarts and on Home
A scheduled print SHALL survive a Klipper restart and a power cut, and SHALL start no later than 10 minutes after its time. While a print is scheduled, Home SHALL show it with Cancel schedule. A schedule dropped without the operator SHALL leave a notice on Home saying why, until the operator dismisses it, schedules again, or a print starts.

#### Scenario: Klipper restarts before the time
- **WHEN** Klipper restarts or the printer loses power and is back before the scheduled time
- **THEN** the print starts at its time

#### Scenario: Printer off at the time
- **WHEN** the printer is off or Klipper is stopped from the scheduled time until 10 minutes after it
- **THEN** the print never starts, and Home says the printer was off or Klipper was stopped at that time

#### Scenario: Start refused at the time
- **WHEN** the start is refused at its time, such as while filament dries on the bed or the installer runs
- **THEN** the printer tries again until 10 minutes after the time, and if the start is still refused, Home shows Klipper's reason

#### Scenario: Another print started first
- **WHEN** a print starts before the scheduled time
- **THEN** Home says that the scheduled print will join the queue at its time, and Cancel schedule still drops it

#### Scenario: Cancelled
- **WHEN** the operator touches Cancel schedule
- **THEN** the print doesn't start, and nothing is shown in its place

## ADDED Requirements

### Requirement: A scheduled print joins the queue after another print
Once any print has started before a scheduled print's time, the scheduled print SHALL NOT start by itself. At its time it SHALL become the next print in the queue, checked and confirmed as any queued print, whether a print then runs, has ended, or the printer was off.

#### Scenario: Its time comes during a print
- **WHEN** a queued print is running at the scheduled time
- **THEN** the running print carries on, and the scheduled print is first in the queue

#### Scenario: The other print is over by then
- **WHEN** a print started and ended before the scheduled time, and nobody has said that the plate is clear
- **THEN** the scheduled print doesn't start on its part, and both UIs ask about the plate

#### Scenario: Filament gone by then
- **WHEN** the print before used up a spool that the scheduled print needs
- **THEN** it joins the queue missing that filament, as any queued print

#### Scenario: Printer off after another print
- **WHEN** another print started before the scheduled time, and the printer is off at that time
- **THEN** the scheduled print is in the queue once the printer is on again

### Requirement: Prints wait in a queue
The printer SHALL keep an ordered queue of prints, each with its file, number of copies, Box slots, bed mesh, and polar cooler. Valve Oil UI and the VO screen SHALL add a print from the choices they offer to start one, while the printer is idle and while a print runs or is paused, and SHALL list, reorder, edit, and remove queued prints. Changing the queue SHALL NOT change the running print or the slots its tools use.

#### Scenario: Added while a print runs
- **WHEN** an operator uploads a file during a print, picks slots 1C and 1D for it, and adds it to the queue
- **THEN** both UIs show it in the queue with those slots, and the running print's tools keep their slots

#### Scenario: Added during a print start
- **WHEN** an operator adds a print while the running print is still heating
- **THEN** it is in the queue at once

#### Scenario: Queued before the spools are in
- **WHEN** an operator adds a print without a slot for one of its filaments
- **THEN** it is queued and says that it needs a slot

#### Scenario: Copies
- **WHEN** a queued print has 3 copies and one starts
- **THEN** it stays first in the queue with 2

### Requirement: Several copies of a print
Valve Oil UI SHALL take a number of copies when a print is started now or added to the queue. Started now, one SHALL print and the rest SHALL wait first in the queue with the same choices. While a print runs or is paused, Valve Oil UI SHALL offer to print more of it, whoever started it, and SHALL queue them first with the choices and filaments that print started with. Each copy SHALL wait for the build plate as any queued print does.

#### Scenario: Four of these
- **WHEN** an operator starts a file now with 4 copies
- **THEN** one prints, and 3 are first in the queue with its slots, mesh, and polar cooler

#### Scenario: Start refused with copies
- **WHEN** the printer refuses the start of a print with 4 copies
- **THEN** nothing is added to the queue

#### Scenario: More of the running print
- **WHEN** a print started from a slicer is running with one print queued, and the operator asks for 3 more of it
- **THEN** 3 copies are first in the queue with the slots the running print started with, and the other print follows them

#### Scenario: More of a print already queued first
- **WHEN** 2 copies of the running print are first in the queue with the same choices, and the operator asks for 3 more
- **THEN** the queue shows it once, with 5 copies

### Requirement: The queue survives restarts
The queue SHALL be kept through a Klipper or Moonraker restart, a lost connection, a power cut, and a Valve Oil update. None of these SHALL start a print from it.

#### Scenario: Power cut during a print
- **WHEN** the power goes out during a print with two prints queued, and the printer starts again
- **THEN** both are still queued, and the offer to resume the interrupted print comes before the queue

### Requirement: The build plate is confirmed before a queued print
A queued print SHALL start only when the operator answers that the build plate is clear. When a print ends in any way with prints queued, both UIs SHALL ask, naming the next print and its slots, until the operator answers on either or another print starts. Putting the question off SHALL leave the queue as it is, with the next print on Home. The question SHALL NOT wake a sleeping VO screen, and SHALL be the first thing it shows when touched.

#### Scenario: Plate cleared
- **WHEN** a print completes with another queued and the operator answers on the VO screen that the plate is clear
- **THEN** the queued print starts with the choices it was queued with, and Valve Oil UI stops asking

#### Scenario: Nobody answers
- **WHEN** a print completes with another queued and nobody answers
- **THEN** nothing starts, however long it takes

#### Scenario: After a cancel
- **WHEN** the operator cancels a print with another queued
- **THEN** the printer asks as it does after a completed print

#### Scenario: Queued with the printer idle
- **WHEN** no print has run since the prints were queued and the operator starts the next one from Home
- **THEN** the printer asks about the plate first

#### Scenario: Answered twice
- **WHEN** the question is answered on both UIs at nearly the same time
- **THEN** one print starts and one copy leaves the queue

#### Scenario: Start refused
- **WHEN** the start is refused, such as while filament dries on the bed or the installer runs
- **THEN** both UIs show the printer's reason, and the print stays queued

### Requirement: The last print can be run again from the plate question
When a print ends in any way with prints queued, the plate question SHALL also offer to run that print again, with the choices and filaments it started with, whoever started it. It SHALL be checked as a queued print is, and SHALL take nothing from the queue.

#### Scenario: Cancelled print
- **WHEN** the operator cancels a print with another queued, and answers that the plate is clear and to run it again
- **THEN** the cancelled file prints again with its slots, mesh, and polar cooler, and the queue is unchanged

#### Scenario: Ended on another color
- **WHEN** a print that started on red PLA ran out, continued on blue, and completed, and the operator runs it again with no red loaded
- **THEN** the printer asks for a slot instead of printing it in blue

#### Scenario: Nothing queued
- **WHEN** a print ends with an empty queue
- **THEN** neither UI asks about the plate

### Requirement: A queued print's filament is checked before it starts
Before a queued print starts, the printer SHALL check that each of its Box slots still has filament with the filament, vendor, and color it had when it was queued. For a slot that doesn't, it SHALL use another slot with the same three that none of the print's other tools uses. Without one, or when Use QIDI Box was turned on or off since, it SHALL NOT start the print until the operator puts that right or chooses, whatever the runout setting.

#### Scenario: Nothing changed
- **WHEN** every slot holds what it held when the print was queued
- **THEN** the print starts from those slots

#### Scenario: The spool ran out in the print before
- **WHEN** the print before used up black PLA Basic in 1C, a queued print uses 1C, and 1D holds the same black PLA Basic
- **THEN** the question shows 1D for that filament, and the print starts from it

#### Scenario: The print before continued on this print's spool
- **WHEN** the print before ran out of red PLA in 1A and continued on blue PLA in 1B, and a queued print uses the blue in 1B
- **THEN** the queued print starts from 1B

#### Scenario: The queued color is gone
- **WHEN** the print before ran out of red PLA and continued on blue, a queued print uses that red, no other slot holds it, and the runout setting allows any color
- **THEN** the queued print doesn't start, and the operator is asked

#### Scenario: Same color from another brand
- **WHEN** the queued print's red PLA is gone and another slot holds red PLA of another brand
- **THEN** the operator is asked

#### Scenario: Another filament in the slot
- **WHEN** 1C now holds PETG and no other slot has the queued filament
- **THEN** both UIs say what 1C holds and what the print was queued with, and the print starts only after the operator picks a slot or the external spool

#### Scenario: Runout during the queued print
- **WHEN** a spool runs out during a print started from the queue
- **THEN** the runout is handled as in any other print

#### Scenario: Use QIDI Box turned off since
- **WHEN** a print queued with Box slots is next and Use QIDI Box is now off
- **THEN** the printer says so and doesn't print it from the external spool

### Requirement: A print that can't start can be skipped
When the next queued print can't start, the question SHALL say why and SHALL also offer the first print after it that can. A skipped print SHALL keep its place.

#### Scenario: Skipped for a missing spool
- **WHEN** the first queued print's red PLA isn't loaded, the second has its filament, and the operator skips to the second
- **THEN** the second prints, and the first is offered again after it

#### Scenario: None can start
- **WHEN** no queued print has its filament
- **THEN** the question offers to choose slots, and nothing to skip to

### Requirement: Missing filament for a queued print shows at once
Both UIs SHALL mark a queued print as missing a filament as soon as no slot has it, also while another print runs or is paused, and SHALL take the mark away once a slot has it again. The mark SHALL NOT affect the running print.

#### Scenario: Runs out during the print before
- **WHEN** red PLA runs out during a print and a queued print needs the same red
- **THEN** both UIs show at once which filament the queued print is missing

#### Scenario: Spool put in during the print
- **WHEN** the operator puts the same red PLA in an unused slot while the print still runs
- **THEN** the mark goes away, and the queued print uses that slot

### Requirement: A queued print warns when its spool may be too short
Where the weights are known, both UIs SHALL warn when a queued print needs more filament than is left after the running print and the prints ahead of it, when it is added, in the queue, and in the plate question. The warning SHALL say how much is left and how much is needed, and SHALL NOT keep the print from being queued or started.

#### Scenario: Two prints on one spool
- **WHEN** a spool has 300 g left, the running print still needs 200 g of it, and a print that needs 150 g of it is added
- **THEN** both UIs warn that the spool may be too short, and the print is queued

#### Scenario: Weight not known
- **WHEN** the slot has no spool with a known weight, or the file doesn't say how much of its filament it uses
- **THEN** nothing is said about it

### Requirement: The warning counts every copy and backup spool
The short spool warning SHALL count all of a print's copies, and with its own spool the loaded ones the print would go on to by itself at a runout. A spool the print wouldn't go on to SHALL NOT count, even with the same filament. With several copies it SHALL say how many there is enough for, and SHALL follow the number as the operator changes it.

#### Scenario: More copies than filament
- **WHEN** 1A has 45 g left, nothing takes over from it, and the operator sets 4 copies of a print that needs 14 g
- **THEN** the UI says that 4 copies need 56 g and that there is enough for 3, and the copies can still be queued

#### Scenario: A backup spool covers the copies
- **WHEN** 1A has 45 g left, its backup 1B has 500 g, and the operator sets 4 copies of a print that needs 14 g
- **THEN** nothing is said about it

#### Scenario: The same filament that wouldn't take over
- **WHEN** 1A has 45 g left and no backup, a runout pauses the print, 1B has 500 g of the same filament, and the operator sets 4 copies of a print that needs 14 g
- **THEN** the UI warns that there is enough for 3

### Requirement: A backup slot can be chosen from the plate question
When the plate question warns about a spool, both UIs SHALL offer to choose a backup slot for it, and SHALL name the slot that takes over once one is set.

#### Scenario: A backup for the next print
- **WHEN** the plate question warns that 1C may run out, and the operator chooses 1D, with the same filament type, as its backup
- **THEN** the question says that 1D takes over, and a runout of 1C in that print continues from 1D

#### Scenario: Backup spool put in now
- **WHEN** no loaded slot can be the backup, and the operator puts a spool of the same type in an empty slot
- **THEN** that slot can be chosen as the backup without leaving the question

### Requirement: A queued file that changed asks again
A queued print whose file was replaced since it was queued SHALL need its slots chosen again, and one whose file is gone SHALL say so and SHALL NOT start. Neither SHALL keep the prints after it from starting.

#### Scenario: Sliced again under the same name
- **WHEN** a queued file is uploaded again with other filaments
- **THEN** the queue says that the file changed, and the print doesn't start with the slots of the earlier file

#### Scenario: File deleted
- **WHEN** the next print's file was deleted
- **THEN** the queue shows the file as missing, and the operator is asked about the print after it

### Requirement: A queued print waits for the timelapse
After the plate is confirmed, a queued print SHALL wait while the last print's timelapse video or frames are being saved. Both UIs SHALL show the progress and offer to start without the video, or to stop waiting. The wait SHALL end when saving ends or fails, and Klipper restarting SHALL end it without a start.

#### Scenario: Video still being made
- **WHEN** the operator confirms the plate with the last print's video at 40 percent
- **THEN** both UIs show the video's progress, and the print starts once the video is saved

#### Scenario: Start without the video
- **WHEN** the operator chooses to start without the video
- **THEN** the video is given up and the print starts

#### Scenario: Moonraker stops during the video
- **WHEN** Moonraker stops while the video is being made
- **THEN** the queued print doesn't wait for it longer than about a minute
