# Spec Delta

## Purpose

How Valve Oil printers find and pair with each other, how an operator reaches all of them from one address, and what they share, without one printer ever costing another its print.

## ADDED Requirements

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
- **WHEN** a camera is watched through another printer
- **THEN** it shows as stills, at most one a second while the printer in between prints

#### Scenario: Uploading through a printing printer
- **WHEN** a large file is uploaded to the Plus 5 through a Max 4 that is printing
- **THEN** the file arrives whole, takes no storage on the Max 4, and its print carries on

### Requirement: Each printer chooses what it shares
Settings → Paired printers and the VO screen SHALL each have a switch for filaments, spools, temperature presets, notification services, alerts, and update downloads. Two printers SHALL share something only while both have it on. The switches SHALL start on, show as soon as another printer is found, and be kept by updates. Turning one off SHALL leave what the printer has.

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
