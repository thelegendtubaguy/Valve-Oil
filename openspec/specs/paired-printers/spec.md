# paired-printers Specification

## Purpose

How Valve Oil printers find and pair with each other, how an operator reaches all of them from one address, and what they share, without one printer ever costing another its print.

## Requirements

### Requirement: Printers find each other
A printer SHALL notice other Valve Oil printers on its network without being set up to, and Valve Oil UI and the VO screen SHALL each offer to pair with one, naming its name, model, and address. An operator SHALL also be able to add a printer by its address. Looking for printers SHALL change nothing on either.

#### Scenario: Another printer is on the network
- **WHEN** a Valve Oil printer that isn't paired is on the same network
- **THEN** both UIs offer to pair with it, once, and Settings → Paired printers lists it

#### Scenario: Not now
- **WHEN** an operator turns the offer down
- **THEN** neither of that printer's UIs offers the same printer again, and it stays listed in Settings

#### Scenario: A printer without Valve Oil
- **WHEN** a printer on QIDI's own software is on the network
- **THEN** it isn't offered or listed

#### Scenario: A printer on another network
- **WHEN** an operator enters the address of a Valve Oil printer that the network's announcements don't reach
- **THEN** pairing goes on as with one that was found
- **AND** an address with no Valve Oil printer that can pair is refused with why

#### Scenario: Only the web port is allowed between printers
- **WHEN** a firewall lets paired printers reach each other only on TCP port 80, in both directions
- **THEN** everything between them works except finding each other, and no other port is needed

### Requirement: Pairing is accepted on both printers
Two printers SHALL be paired only after an operator starts it on one and accepts it on the other, in Valve Oil UI or on the VO screen. Both SHALL show the same six digits, which differ if anything between the printers changed what they sent. The question SHALL say that whoever can open one printer will be able to control the other, and what the printers will share. Accepting SHALL count only for the request whose digits the operator saw.

#### Scenario: Accepted
- **WHEN** an operator starts pairing on a Max 4 and accepts on the Plus 5, which shows the same digits
- **THEN** the two are paired, and each names the other

#### Scenario: Declined or left alone
- **WHEN** the second printer's operator declines, or nobody answers for 5 minutes, or either printer restarts first
- **THEN** nothing is paired or shared, and the first printer says why

#### Scenario: Repeated requests
- **WHEN** a device on the network keeps asking to pair
- **THEN** a printer shows one request at a time, and after one is declined it ignores that device's for 10 minutes

#### Scenario: Another request takes its place
- **WHEN** a request ends and another arrives just before the operator presses Accept
- **THEN** nothing is accepted, and the printer says which one is asking now

#### Scenario: Asked during a print
- **WHEN** a request arrives while a print runs
- **THEN** the print carries on, and the touchscreen shows the request without covering a question about the print

### Requirement: Paired printers form one group
A printer that pairs with one of a group SHALL be paired with every printer in it, up to 16, without further questions, and the question SHALL name them all. A paired printer SHALL stay paired through a new address, a restart, an update, and an uninstall followed by an install.

#### Scenario: A third printer
- **WHEN** a Smart 5 pairs with a Max 4 that is paired with a Plus 5
- **THEN** all three are paired with each other, the Plus 5 as soon as it is on if it was off

#### Scenario: A new address
- **WHEN** a paired printer gets another address from the router
- **THEN** the others reach it there without being told

### Requirement: Unpairing
An operator SHALL be able to unpair any printer of the group from any other, or a printer from itself. An unpaired printer SHALL keep what it has, and neither side SHALL accept anything from the other afterwards.

#### Scenario: Unpaired while on
- **WHEN** an operator unpairs the Plus 5 on the Max 4
- **THEN** it leaves every printer's menu, its filaments, spools, presets, and notification services stay on it, and later changes don't cross

#### Scenario: Its page is open through another printer
- **WHEN** a printer is unpaired while its page is open at another printer's address
- **THEN** the page closes its connections to it and shows the printer whose address is open

#### Scenario: Unpaired while off
- **WHEN** a printer is unpaired while it is off, and is later turned on
- **THEN** the others refuse it, and it says it was unpaired

#### Scenario: Unpaired while another is off
- **WHEN** a printer is unpaired while a third one is off, and gets to that one before the others do
- **THEN** it can't undo its removal there, and only pairing again brings it back

### Requirement: Only paired printers take part
Whatever paired printers send each other SHALL be readable and changeable only by them, and SHALL NOT be accepted twice. Other devices SHALL learn from a printer only its name, model, Valve Oil version, a random ID, and whether and how it can pair. The keys SHALL be readable only by the printer's own user, and no log, page, or support bundle SHALL hold one.

#### Scenario: A device that isn't paired
- **WHEN** another device sends a printer a change, asks for its shared data, or repeats what it saw a paired printer send
- **THEN** it is refused, and nothing changes

#### Scenario: A device that asks to pair
- **WHEN** a device asks to pair with a printer of a group and nobody accepts it
- **THEN** it has learned what the paired printers are called, and neither their IDs nor a key

#### Scenario: Another device takes a printer's address
- **WHEN** another device answers at a paired printer's address
- **THEN** nothing is shared with it, and the printer shows as not reachable

### Requirement: Every paired printer from one address
Valve Oil UI SHALL have a menu of the paired printers with each one's name, color, state, and print progress. Picking one SHALL show that printer's own Valve Oil UI at the address already open, with everything it can do there, including files, uploads, the camera, the console, the SSH console, settings, and updates. A printer without paired printers SHALL show no menu.

#### Scenario: Switching printers
- **WHEN** an operator who opened the Max 4's address picks the Plus 5 on the Files screen
- **THEN** the Plus 5's Files screen shows, the browser stays at the Max 4's address, and every action there is the Plus 5's
- **AND** a reload or a bookmark comes back to the Plus 5

#### Scenario: Only one printer is exposed
- **WHEN** an operator reaches the first printer through Tailscale or an HTTPS proxy that doesn't reach the others
- **THEN** the others still work through it

#### Scenario: Printers on different releases
- **WHEN** the paired printers run different Valve Oil releases that can pair
- **THEN** each shows the UI of its own release

#### Scenario: What the browser keeps
- **WHEN** an operator arranges Home on one printer and picks another
- **THEN** each printer keeps its own arrangement and last seen state, and the language and theme are the same on all

#### Scenario: A printer is off
- **WHEN** a paired printer is off or can't be reached
- **THEN** the menu says so and the others still work
- **AND** if it was the one being shown, the page says which printer isn't answering and offers the others

#### Scenario: The first printer restarts
- **WHEN** the printer whose address is open restarts or updates while another is shown
- **THEN** the page says that the first printer isn't answering, carries on once it is back, and the other printer's print isn't touched

### Requirement: Reaching a printer through another needs the first one's access
A printer SHALL pass a browser on to a paired printer only when its own Moonraker lets the browser's address in without a login. Only the addresses of paired printers SHALL be reached this way.

#### Scenario: A browser without access
- **WHEN** a browser that the first printer's Moonraker wouldn't let in without a login opens another printer through it
- **THEN** no page, command, or WebSocket of it reaches the other printer, whatever login or cookie it sends

#### Scenario: The other printer wants a login
- **WHEN** the Moonraker of the printer picked doesn't let the first printer's address in without a login
- **THEN** it refuses the browser too, unless the browser sends a login of that printer, as at its own address

#### Scenario: Only the first printer trusts the browser
- **WHEN** the first printer's Moonraker trusts the browser's address, and the other printer's trusts the first printer's address and not the browser's
- **THEN** the browser gets through, as the other printer sees the first one's address

#### Scenario: Another website
- **WHEN** a page from another website sends a paired printer a command through the first
- **THEN** it is refused as at the printer's own address

### Requirement: Passing through never costs a print
Showing another printer SHALL NOT take CPU, memory, or storage the first printer's print needs. Files passing through SHALL NOT be written to the first printer.

#### Scenario: Another printer's camera
- **WHEN** an operator watches another printer's camera and their browser can reach that printer's own address
- **THEN** it is live and comes from that printer, and the printer in between carries nothing of it

#### Scenario: A camera that only the first printer reaches
- **WHEN** the browser can't reach the other printer's own address, or the page is open over HTTPS
- **THEN** the camera comes through the printer in between, live while that one doesn't print, and as stills, at most one a second, while it prints or is paused

#### Scenario: Uploading through a printing printer
- **WHEN** a large file is uploaded to the Plus 5 through a Max 4 that is printing
- **THEN** the file arrives whole, takes no storage on the Max 4, and its print carries on

### Requirement: Each printer chooses what it shares
Settings → Paired printers and the VO screen SHALL each have a switch for filaments, spools, temperature presets, notification services, alerts, update downloads, and the print queue. Two printers SHALL share something only while both have it on. The print queue SHALL have its switch only beside a printer of the same model. The switches SHALL start on, show as soon as another printer is found, and be kept by updates. Turning one off SHALL leave what the printer has.

#### Scenario: Presets off on one printer
- **WHEN** temperature presets are off on the Smart 5 and on on the Max 4 and Plus 5
- **THEN** a preset made on the Max 4 reaches the Plus 5 and not the Smart 5, and one made on the Smart 5 stays there

#### Scenario: Turned off before pairing
- **WHEN** temperature presets are turned off on a printer before it is paired
- **THEN** the pairing question on both printers leaves them out of what will be shared, and no preset is exchanged
- **AND** a switch changed on either printer while the question is open changes it on both

#### Scenario: Turned on again
- **WHEN** a switch that was off is turned on
- **THEN** the printer shares it again as in a first pairing, and items it had shared before are still the same ones

#### Scenario: Spools kept elsewhere
- **WHEN** a printer keeps its spools on a Spoolman server or nowhere
- **THEN** it has no spools switch and shares none

#### Scenario: Print queue off
- **WHEN** the print queue is off on one of two paired Max 4s
- **THEN** neither shows the other's queued prints

### Requirement: Shared changes reach every printer
A change to something shared SHALL reach every printer sharing it within a minute while they are on, and once they can reach each other again otherwise, whichever printers were on in between. All SHALL end up the same, whatever their clocks say, and a deleted item SHALL NOT come back.

#### Scenario: A printer was off
- **WHEN** a filament is added and another deleted on the Max 4 while the Plus 5 is off
- **THEN** the Plus 5 has both changes after it is turned on

#### Scenario: Changed on two printers apart
- **WHEN** the same item is changed on two printers that can't reach each other
- **THEN** once they can, every printer has the same one of the two

#### Scenario: A backup or an earlier library is put back
- **WHEN** a printer's library goes back to an earlier copy
- **THEN** it takes the others' later changes again, and the others lose nothing

### Requirement: Shared items are known by an identity of their own
Every filament of the operator's, spool, preset, and notification service SHALL get a unique random ID (UUID) where it is made, and SHALL keep it through every change, on every printer. Printers SHALL tell items apart by it alone. A name, address, local ID, or number being the same SHALL NOT make two items one. An edit of Valve Oil's filament SHALL go by that filament's shipped ID, which is the same everywhere and never reused.

#### Scenario: Renamed
- **WHEN** a filament is renamed on one printer
- **THEN** it is renamed on the others, and their slots and spools still have it

#### Scenario: The same name on two printers
- **WHEN** two printers that share filaments each add one named Shop PETG while apart
- **THEN** they stay two filaments, each printer keeps its own until the operator says whether they are one, and nothing of either is overwritten

#### Scenario: Deleted and added again
- **WHEN** an item is deleted and one with the same name is added
- **THEN** the new one is another item, and a printer that was off deletes the old one and gets the new one

### Requirement: Joining items that look the same
When printers start sharing something, or items with the same name meet later, the operator SHALL be asked in one list which are the same, on either printer. Joining SHALL make them one item for good, with the values the operator picks. Keeping both SHALL ask for another name where a printer can't hold the same one twice. Everything else SHALL be shared meanwhile.

#### Scenario: Identical on both
- **WHEN** both printers have 20 filaments with the same names and values, as after an export and import
- **THEN** the list has them already marked to join, and one press joins all 20

#### Scenario: The same name with different values
- **WHEN** both printers have a filament named Shop PETG with different nozzle temperatures
- **THEN** the list shows both, and the operator joins them with one printer's values or keeps both

#### Scenario: Only one printer edited Valve Oil's filament
- **WHEN** the Max 4's operator had edited Generic PETG and the Plus 5's hadn't
- **THEN** both have the edit without a question
- **AND** when both had edited it differently, the operator picks whose edit to keep

#### Scenario: Joined while a printer is off
- **WHEN** two items are joined while a third printer that has one of them is off
- **THEN** it has the joined item once it is on, and its slots and spools that had either have that one

### Requirement: Sharing stays out of prints
Shared filaments, presets, and notification services SHALL be taken over only while no print runs or is paused. Sharing SHALL NOT delay, pause, or fail a print, stop Klipper or Moonraker from starting, or make anything on one printer wait for another.

#### Scenario: A change arrives during a print
- **WHEN** a filament the print uses is changed on another printer while this one prints or is paused
- **THEN** the print keeps the temperatures it had, and the change is taken over after the print ends

#### Scenario: Something stops
- **WHEN** another printer, the network, Klipper, Moonraker, or the sharing service stops or restarts, including during a print or a pause
- **THEN** the print carries on, each printer works with what it has, and sharing goes on by itself afterwards without losing or repeating a change

### Requirement: Shared filaments
Printers sharing filaments SHALL have the same own filaments and the same edits of Valve Oil's. A slot, a saved setting, and a spool tag SHALL keep meaning the same filament, whatever ID each printer has it under. A filament beyond a printer's nozzle SHALL be hidden there as any other.

#### Scenario: Both printers used the same ID
- **WHEN** two printers that each gave QFJ00 to a different filament start sharing
- **THEN** both have both filaments, each printer's slots keep the filament they had, and a tag Valve Oil wrote on either is read as its own filament on both

#### Scenario: A tag from before a rename
- **WHEN** a tag was written on one printer, and its filament is then renamed
- **THEN** both printers still read it as that filament

#### Scenario: Deleted while another printer uses it
- **WHEN** a filament is deleted on the Max 4 while a slot or the external spool of the Plus 5 has it
- **THEN** it stays on the Plus 5 until nothing there uses it, and is then deleted there

#### Scenario: Printers with different shipped filaments
- **WHEN** an edit is of a filament the other printer's release doesn't ship
- **THEN** the other printer shows it as it does an edit of a filament no longer shipped

### Requirement: Shared spools
Printers sharing spools SHALL have the same tagged spools and spools with a weight, and SHALL count what each of them uses from a spool together. Use counted while printers can't reach each other SHALL be added once they can, neither lost nor counted twice.

#### Scenario: A spool moves to another printer
- **WHEN** a tagged spool with 700 g left on the Max 4 goes into the Plus 5's Box
- **THEN** the Plus 5 shows 700 g left, and what it uses is taken off on both

#### Scenario: Used on both while apart
- **WHEN** the Max 4 used 50 g and the Plus 5 30 g of a spool since they last reached each other
- **THEN** both show 80 g less than before

#### Scenario: Both printers knew the spool
- **WHEN** both printers have counted a spool with the same tag before they start sharing
- **THEN** it is one spool, since a tag's UID is the tag's own, with what both used, and what's left is that of the printer that used it last

#### Scenario: A spool's filament
- **WHEN** a spool is given to a slot on a printer other than the one it was started on
- **THEN** the slot gets the spool's own filament, whatever it is called now

#### Scenario: Spool numbers
- **WHEN** a spool was started on another printer
- **THEN** it shows with that printer's name and the number it has there, and a search by that number finds it

### Requirement: Spools in other printers' slots
While printers share spools, the Spools page of Valve Oil UI and of the VO screen SHALL also list what the others have in their slots, with the printer and slot, searched and sorted with the rest. A spool with neither a tag nor a weight SHALL be listed there and nowhere else, SHALL NOT be opened or changed there, and SHALL be gone once it leaves its slot.

#### Scenario: A spool without a tag or weight
- **WHEN** an untagged spool with no weight is loaded in the Max 4's 1A
- **THEN** the Plus 5 lists it as in the Max 4's 1A, and no longer once it is taken out there

#### Scenario: A spool all printers have
- **WHEN** a tagged spool is in the Max 4's 2B
- **THEN** the Plus 5 lists it once, with its weight and that it is in the Max 4's 2B

#### Scenario: The other printer is off
- **WHEN** the Max 4 is off or can't be reached
- **THEN** the Plus 5 still lists what it last had in its slots

#### Scenario: Unpaired or not sharing any more
- **WHEN** a printer is unpaired, or spools are turned off on this one
- **THEN** what is in the other's slots is no longer listed

#### Scenario: Choosing a slot's spool
- **WHEN** an operator chooses a spool for a slot from the library
- **THEN** a spool known only from another printer's slot isn't offered

### Requirement: Sending what is in the slots
A printer SHALL send its slots to the others only when a spool goes into or out of one, and the others SHALL keep one record of them a printer. Opening the Spools page SHALL ask no other printer.

#### Scenario: Printing from a spool
- **WHEN** a print uses filament from a spool in a slot
- **THEN** nothing is sent about the slots

#### Scenario: A large group
- **WHEN** thousands of printers share their slots
- **THEN** a page of the list and a search show no wait the operator would notice, and each printer still asks only a few others for changes

### Requirement: Shared temperature presets
Printers sharing presets SHALL have the same ones, except that a printer SHALL only get a preset whose heaters, fans, and commands it has and whose temperatures it can reach. One it can't use SHALL still be passed on to the others.

#### Scenario: No chamber heater
- **WHEN** a preset made on a Max 4 heats the chamber
- **THEN** a Plus 5 gets it, and a printer without a chamber heater doesn't

#### Scenario: Changed until it fits
- **WHEN** a preset is changed so that a printer that couldn't use it can
- **THEN** that printer gets it

### Requirement: Shared notification services
Printers sharing notification services SHALL have the same ones, with their events and photo choice. Each printer SHALL send only its own messages, under its own name.

#### Scenario: Set up once
- **WHEN** an operator adds Telegram on the Max 4
- **THEN** the Plus 5 sends its messages there too, without its token being entered or shown again

#### Scenario: Already set up on both
- **WHEN** both printers had the same Telegram chat set up before they start sharing
- **THEN** the operator is asked whether they are the same, and once joined each printer's messages go there once

#### Scenario: More than a printer holds
- **WHEN** the printers together have more than 10 services when they start sharing
- **THEN** each keeps its own, and Settings says which couldn't be shared and why

### Requirement: Alerts from paired printers
While a printer and a paired one both share alerts, its Valve Oil UI SHALL say when the other's print finished, failed, or paused without the operator asking, and when its Klipper stopped. The alert SHALL name the printer and open it. The VO screen SHALL show none, since it is for the printer it is on.

#### Scenario: Another printer pauses
- **WHEN** the Plus 5's print pauses on a runout while an operator has the Max 4's UI open
- **THEN** the page says the Plus 5 paused and why, once, and opens the Plus 5 when pressed

#### Scenario: Several alerts
- **WHEN** more than one alert holds
- **THEN** the page shows the latest and how many more there are, which open on a press, so they don't cover the page's controls

#### Scenario: Over before it was seen
- **WHEN** a page is opened after the other printer's print has resumed
- **THEN** no alert about the pause shows

### Requirement: A release is downloaded once
While printers share update downloads, one that sees a new release SHALL tell the others, and one that installs a release SHALL copy it from a paired printer that has it rather than download it. It SHALL install only what matches the checksum it got from GitHub itself. Each printer SHALL still install only by its own automatic updates, update window, and update feed.

#### Scenario: The second printer updates
- **WHEN** the Max 4 has downloaded a release and the Plus 5 installs it
- **THEN** the Plus 5 copies it from the Max 4 and checks it against GitHub's checksum
- **AND** when **Update now** started it, Valve Oil UI and the VO screen say that it copies from the Max 4

#### Scenario: Both update at once
- **WHEN** the Plus 5 starts to install a release the Max 4 is still downloading
- **THEN** it waits for the Max 4 for at most 10 minutes and then downloads it itself
- **AND** a print can start while it waits or copies, which leaves the update for a later check

#### Scenario: The copy can't be had
- **WHEN** no paired printer has the release, the one that has it is printing or paused, or the copy stops, is too slow, or doesn't match the checksum
- **THEN** the printer downloads it from GitHub in the same update

#### Scenario: Room for the copy
- **WHEN** a printer has kept a release for the others
- **THEN** it keeps only the newest, and deletes it once every printer that shares downloads has it, after 7 days, or when less than 1 GB is free

### Requirement: Printers on different releases
A release that changes how something is shared SHALL keep printers on earlier releases working. Two printers that can't share something for that reason SHALL leave it as it is on both, say which one needs an update, and share it once both can.

#### Scenario: One printer was updated first
- **WHEN** a release changes how spools are shared and only the Max 4 has it
- **THEN** both keep counting their own, everything else is still shared, and the counts are added together once the other is updated

### Requirement: Queued prints of paired printers of the same model
While no print runs or is paused on a printer, Valve Oil UI and the VO screen SHALL show the prints queued on paired printers of the same model that are on, with each print's printer, time, and filaments, beside the printer's own queue. Home SHALL say that they are waiting while the printer's own queue is empty. Showing them SHALL change nothing on either printer.

#### Scenario: One Max 4 free
- **WHEN** a Max 4 is printing with two prints queued and a paired Max 4 is free
- **THEN** the free one shows both, under the first printer's name

#### Scenario: Own prints first
- **WHEN** the free Max 4 has prints of its own queued
- **THEN** Home shows its own next print, and the other's are on the queue page only

#### Scenario: Another model
- **WHEN** a paired Plus 5 has prints queued
- **THEN** the Max 4 doesn't show them

#### Scenario: The other printer goes off
- **WHEN** a paired printer is switched off
- **THEN** its queued prints are no longer offered

### Requirement: Printing another printer's queued print here
An operator SHALL be able to start a print queued on a paired printer of the same model on this one, after choosing its Box slots here and confirming that this printer's build plate is clear. The file SHALL arrive whole before the print starts and SHALL be kept in this printer's files. One copy SHALL leave the other printer's queue once the print has started here.

#### Scenario: Taken over
- **WHEN** the operator picks a print queued on the busy Max 4, chooses slots 1A and 1B of the free one, and confirms the plate
- **THEN** the free one prints it from 1A and 1B, and it is gone from the busy one's queue

#### Scenario: A file of the same name
- **WHEN** this printer has a different file with that name
- **THEN** both files are kept, and the one from the other printer prints

#### Scenario: Filament not loaded here
- **WHEN** a queued print needs red PLA and this printer has none loaded
- **THEN** the operator has to pick a slot before it can start

#### Scenario: The print fails here
- **WHEN** a print taken from the busy Max 4 has started here and is cancelled or fails
- **THEN** it can be run again here, and doesn't return to the other printer's queue

#### Scenario: The copy fails
- **WHEN** the network drops while the file is copied
- **THEN** nothing prints here, the operator sees why, and the print is back in its place on the other printer once they reach each other

### Requirement: A queued print is taken once
A copy that another printer is taking SHALL NOT start anywhere else. The printer that holds the queue SHALL show which printer has it, go on with the next print meanwhile, and let its operator take the copy back. A restart or a lost connection SHALL NOT put the copy back by itself once the print may have started.

#### Scenario: Two free printers
- **WHEN** operators at two free Max 4s take the same print, which has one copy
- **THEN** one prints it, and the other says that it was taken

#### Scenario: Connection lost after the start
- **WHEN** the print has started here and the other printer can't be told
- **THEN** its queue keeps the copy marked with this printer's name, doesn't start it, and drops it when they reach each other again

### Requirement: Giving a file never costs a print
Sending a queued print's file SHALL NOT delay, pause, or fail a print on the printer it comes from.

#### Scenario: A large file during a print
- **WHEN** a 200 MB file is taken from a printer that is printing
- **THEN** it is sent at a limited rate, without being held in memory, and the print carries on

### Requirement: An overview of the paired printers
While printers are paired, Valve Oil UI SHALL have a Printers page with each printer's name, state, and live camera, its temperatures, and the file, progress, and time left of one that prints or is paused. Picking a printer SHALL open its own page. The overview SHALL hold no control of a printer. The VO screen SHALL have no such page, since it is for the printer it is on.

#### Scenario: Two printers printing
- **WHEN** the Max 4 and the Plus 5 print and an operator opens Printers
- **THEN** both show their camera live, and their file, progress, time left, and temperatures, and picking the Plus 5 opens its Home

#### Scenario: Opened from another printer's page
- **WHEN** an operator who opened the Max 4's address is on the Plus 5's page and opens Printers
- **THEN** the overview of the printer whose address is open shows

#### Scenario: One plate of several
- **WHEN** a printer prints the second plate of a file
- **THEN** its time left is that plate's

#### Scenario: A printer without a camera
- **WHEN** a printer has no camera
- **THEN** it shows everything else

#### Scenario: A printer is off or stopped
- **WHEN** a printer can't be reached, or its Klipper has stopped
- **THEN** the overview says so in its place, keeps no old temperatures or picture as if they were current, and shows the others
- **AND** a printer whose Klipper has stopped still has its live camera

#### Scenario: A printer that wants a login
- **WHEN** a printer's Moonraker doesn't let the first printer's address in
- **THEN** the overview still shows its name, state, and progress

#### Scenario: No paired printer
- **WHEN** a printer has no paired printers, or its last one is unpaired while the page is open
- **THEN** the navigation has no Printers page, and its address says that none are paired and leads to where they are

### Requirement: The overview shows a print's start and the last print
While a print start runs, its current stage SHALL stand in for the progress and time left. Between prints, a printer SHALL show its last print and how it ended.

#### Scenario: A print starting
- **WHEN** a printer heats its bed for a print that hasn't begun
- **THEN** its card says so and to what temperature, with no percentage or time left

#### Scenario: Between prints
- **WHEN** the Plus 5's last print was cancelled 2 hours ago and nothing prints on it
- **THEN** its card names that print and says it was cancelled 2 hours ago

### Requirement: The overview asks only for what is seen
The overview SHALL ask a printer for its camera, temperatures, and file only while its place on the page is on screen and the page is shown. No camera's video SHALL pass through another printer.

#### Scenario: More printers than fit
- **WHEN** 16 printers are paired and 4 fit on screen
- **THEN** only those 4 are asked, and others as they are scrolled to

#### Scenario: In a hidden tab
- **WHEN** the browser tab is hidden
- **THEN** every camera's stream ends and no printer is asked for temperatures, and the cameras are live again when the tab is back

#### Scenario: The first printer prints
- **WHEN** 6 cameras are on screen while the printer whose address is open prints
- **THEN** all are live, and the other printers' video takes nothing from the printer that prints

#### Scenario: Only the first printer can be reached
- **WHEN** the browser can't reach another printer's own address, or the page is open over HTTPS
- **THEN** that printer's camera shows as stills through the first one, at most one a second

#### Scenario: A camera set to stills
- **WHEN** an operator set a printer's camera to be shown as stills at an FPS target
- **THEN** it shows so here too

### Requirement: Print statistics of the paired printers
The Printers page SHALL show the hours printed, the filament used, and the prints finished out of all prints for the last 7, 30, 60, 90, 180, or 365 days, for each printer and for all together, with how they spread over the period. A printer that is off SHALL count with what it last gave. A printer that is unpaired SHALL no longer count.

#### Scenario: Another period
- **WHEN** an operator picks 90 days
- **THEN** every total and the chart cover the last 90 days, today included, and this browser keeps the choice

#### Scenario: A shorter history
- **WHEN** a printer's history begins 43 days ago and 90 days are picked
- **THEN** the page says since when that printer's prints are known

#### Scenario: A printer is off
- **WHEN** the Plus 5 is off
- **THEN** its prints from before are in its own totals and in those of all printers

#### Scenario: Nothing printed
- **WHEN** no printer printed in the period
- **THEN** the page says so in place of the chart and the totals for fun

#### Scenario: A printer without statistics yet
- **WHEN** a paired printer's release gives none, or it has printed since before it was paired
- **THEN** the page says that it counts once it is up to date and isn't printing, and the totals leave it out

### Requirement: What print statistics count
Print statistics SHALL come from the printer's own job history, prints from before pairing included. The time SHALL be that spent printing, and the filament what was used, whether the print finished or not. A running print SHALL count once it ends. Weights SHALL be marked as approximate.

#### Scenario: A print over midnight
- **WHEN** a print runs from 18:00 to 06:00
- **THEN** each of the two days gets its share of the hours and filament, and the print counts on the day it ended

#### Scenario: A cancelled print
- **WHEN** a print is cancelled after 3 hours and 40 g
- **THEN** its 3 hours and 40 g count, and it isn't among the prints that finished

#### Scenario: A file with several plates
- **WHEN** Print all prints a file's 3 plates
- **THEN** they count as 3 prints, each with the filament it used

#### Scenario: A job without a weight
- **WHEN** a job in the history doesn't say what its filament weighs
- **THEN** its length counts as recorded, and its weight as that of PLA

#### Scenario: Jobs deleted from the history
- **WHEN** an operator deletes jobs from a printer's history
- **THEN** they no longer count after that printer's next print or restart

### Requirement: Sharing print statistics
A paired printer SHALL give the others its totals by day when a print has ended, when it starts, and when it is paired, and only if they changed. It SHALL have no switch. Opening the Printers page SHALL ask no other printer for statistics. Making and sharing them SHALL NOT delay a print, and a printer without them SHALL work as before.

#### Scenario: A print ends
- **WHEN** a print ends on the Plus 5
- **THEN** the Max 4's page counts it within two minutes, or within a few in a group of more than four, without a reload

#### Scenario: A printer was off
- **WHEN** a print ended on the Plus 5 while the Max 4 was off
- **THEN** the Max 4 counts it after it is turned on, also if only a third printer that had heard of it is on

#### Scenario: Paused, or Klipper restarts
- **WHEN** a print is paused, or Klipper or Moonraker restarts
- **THEN** the totals stay as they were, and what ended meanwhile is counted once Moonraker answers

#### Scenario: No job history
- **WHEN** a printer's Moonraker keeps no history
- **THEN** it counts as having printed nothing, and everything else is shared as before
