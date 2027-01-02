# Valve Oil UI

[← Back to the README](../README.md)

Valve Oil UI is this project's own web interface for the printer, and the page that opens at `http://<your printer's ip>/`. `http://<your printer's ip>/valve-oil/` opens it too, so bookmarks and home screen icons made there keep working. It does everything Fluidd does on these printers, plus Valve Oil's own screens. [Fluidd](fluidd.md) is at `http://<your printer's ip>/fluidd/`, and both can be open at once. They share their settings on the printer, such as macro categories, temperature presets, cameras, and console history.

## What's in it

The screens are along the left, or along the bottom on a phone with the rest under **More**.

- **Home** has the print in progress with **Pause**, **Tune**, and **Cancel**, the camera or the current layer, the toolhead's moves, temperatures with charts and **Dry** for [drying filament on the bed](tools.md#drying-filament-on-the-bed), fans and lights, recent files, macros, and a console. **Cancel** asks first when tapped and cancels straight away when held. On a phone, tapping a card's title folds it, and each card stays folded or open in that browser.
  - **The Box card**, with a QIDI Box connected, shows each slot's spool and the filament path, and has Load, Unload, Eject, Cut, the [**Use QIDI Box** switch](qidi-box.md#printing-from-the-external-spool-with-a-box-attached), the Box heater, tool mapping, filament editing, [writing spool tags](qidi-box.md#writing-spool-tags), and the Box settings. The Box heater holds a temperature until it's turned off, or [dries the filament](qidi-box.md#drying) when you pick a time under **Turn off after**. A slot shows only the buttons that fit where its filament is. Filament loaded to the toolhead has **Unload**, **Eject**, and **Cut**, and filament waiting at its slot has **Load** and **Eject**. While a print is printing, a slot the print doesn't use has **Eject** and its filament's pencil, to [swap its spool](qidi-box.md#ejecting-during-a-print) without pausing. With [Spoolman](spoolman.md) set up, it also shows each slot's spool.
  - **The External spool card** takes the Box card's place on a printer with no QIDI Box, with **Load**, **Unload**, and **Cut** for the external spool. While the external spool isn't loaded, here or on the Box card, it reads **Not loaded** and its filament is greyed out.
  - <a id="the-rgb-light"></a>**The Fans and lights card** has the printer's switches and lights, a slider for each fan, and each light's color and brightness. On the Max 4, Plus 5, and Smart 5, **Light control** also picks the RGB light's effect (Solid, Breathe, Flow, Rainbow, Comet, Spread, or Flash), or **Printer status**, QIDI's own light that follows the print's progress. Any other effect lasts until Klipper restarts or you pick **Printer status** again. Slicer G-code can set the same effects with [`VO_LIGHT_EFFECT`](settings.md#commands). The lamp button in the top bar turns the case light on and off from any page.
- **Printers**, while printers are paired, shows [all of them at once](paired-printers.md#see-every-printer-at-once) with their cameras, and their print statistics.
- **Files** has the G-code files and the printer's configuration, with the editor and the G-code preview. Tick several files, or use **Select all**, to download, move, or delete them together, or to add them to the [print queue](print-start.md#queue-prints). With a [network share](network-shares.md) set up, it has its files too. Starting a print with a QIDI Box connected first matches each filament in the file to a loaded slot, or prints every filament from the external spool for that print.
- **Library** has every spool the printer or your [Spoolman server](spoolman.md#browsing-your-spools) knows, with what's left on each, and the [filament library](qidi-box.md#the-filament-library).
- **Control** has the toolhead, heaters, fans, lights, macros, and the speed and acceleration limits, and between prints **Lubricate**, which helps with [oiling the rods and greasing the screws](tools.md#oiling-the-rods-and-greasing-the-screws). Both jobs are also in the menu on Home's Toolhead card, and Home shows a line when one is due. The nozzle, bed, and chamber go no higher than the temperatures QIDI advertises for the printer, here, in temperature presets, and on the VO screen. That's a 370 °C nozzle, a 120 °C bed, and a 65 °C chamber on the Max 4, Plus 5, Q2, and Q2C, and a 300 °C nozzle and an 80 °C bed on the Smart 5. Klipper shuts the printer down a few degrees above them. A higher target from the console, a macro, or a print file heats to the same limit, and the console says so.
- **Console** sends G-code and shows Klipper's replies. It works while Klipper is stopped, to read why. **Flip layout** puts the newest line at the top, and search, filters, **Copy**, **Clear**, and the command list are there too. Home's console has the same controls.
- **Tune** starts with **Full calibration**. It guides you through input shaper, optional [chopper tuning](tools.md#chopper-tuning) and phase correction where the printer has them, a full bed mesh, the [nozzle's temperature control](tools.md#nozzle-temperature-control), and the print Z offset, in that order, with the camera beside it. A warning after the toolhead firmware is flashed links straight to it. **Bed**, **Probe**, **Motion**, **Filament**, and **Skew** keep the individual tools below. **Bed** shows and calibrates the bed mesh, runs the [bed soak test](tools.md#bed-soak-test), and levels the bed, with the [bed screws](tools.md#bed-screws) check and its dial at each screw. **Probe** runs probe accuracy and charts each sample, and has the [load-cell check](tools.md#nozzle-load-cell-check) and the endstops. **Motion** runs [Shake&Tune](tools.md#shaketune), [chopper tuning](tools.md#chopper-tuning), and [phase correction](tools.md#phase-correction), and shows the toolhead's accelerometer live, on printers with a `[resonance_tester]` section. **Filament** measures the loaded filament's [pressure advance](tools.md#pressure-advance) and [max flow](tools.md#max-flow). **Skew** has the [skew profiles](tools.md#skew-correction) that correct slanted prints. **Bed** and **Probe** show the camera beside their calibrations. The mesh's corners are named as you face the printer, and X0 Y0 is the front left on every supported printer.
- **History**, **Queue**, and **Timelapse** are past prints, the [prints waiting to start](print-start.md#queue-prints), and timelapse videos. Select several timelapses, or all of them, to download them as one zip or delete them. With a QIDI Box, **Box** shows [what the Box did](#what-the-box-did).
- **System** shows the printer's load, each board's firmware, [Updates](#updates), services, logs, and [Diagnostics](#diagnostics). A dot marks it while an update waits or runs.
- **The printer menu** switches between your [paired printers](paired-printers.md) at the same address.
- **Settings** is covered [below](#settings).

### Arrange Home

Home has **Normal** and **Compact** views. Choose one from the **Home view** button in the top bar, which shows only on Home. Each view has its own arrangement, saved in this browser for this printer. Other browsers keep their own arrangements. Print and Filament remain separate so their controls are always available.

Choose **Edit Home** from the same menu to move or resize cards for the current screen width. Drag a card by its label or resize it from the bottom right. The dashed cells show where it will land. Use the gear to change the current widget’s settings, or the card menu to fit or remove that card. A card you resize or fit keeps that height, and the others still grow and shrink with their contents. Select several cards to move them together or combine them as tabs from the toolbar. The toolbar also lets you add widgets and adjust a selection without dragging. You can reorder tabs, move a tab to another group, or separate it again. **Preview** shows the result without letting the cards operate the printer. **Save** keeps the arrangement; **Cancel** restores what you had. Leaving with unsaved changes asks whether to keep editing, save, or discard them.

If a print needs attention while you edit, Home returns to its operating view so you can deal with it. Your unsaved arrangement is held, and you can return to editing afterwards. Reset from the editor to restore the chosen view's original arrangement without changing the other view. Your ordinary card preferences, such as a folded card, remain unchanged.

When Klipper stops, every screen stays as it was, and a strip across the top gives Klipper's error with **Firmware restart** and **Restart Klipper**.

For a full calibration after installation, open **Tune → Full calibration**. It runs the same steps as the [VO screen's Settings → Calibration](vo-screen.md#full-calibration), one at a time, and shows the same progress while each runs. A step already done shows **Done**, and **Calibrate again** or **Mesh again** runs it again. Finally, start a print and adjust the *print* Z offset on **Home** while it prints. Don't use the probe's factory Z offset for that. If the connection drops before the printer confirms the bed mesh, check it in **Tune → Bed**, then choose **I checked the saved mesh**.

## Your own macros

**Control → Macros → New macro** adds a macro of your own, which runs from Control and Home like any other macro. Build it from **Steps**, such as Home, Move back and forth, Repeat, Heat, and Wait, and the G-code they send shows beside them. **Start from the relube example** builds one that runs each axis end to end to spread fresh grease. Or switch to **G-code** and write it as you would a `[gcode_macro]`, with Jinja, parameters, and variables. Pasting a whole `[gcode_macro NAME]` section, such as one you already use, takes its name, description, variables, and G-code. The pencil beside one of your macros opens it again.

Saving loads the macro straight away, without restarting Klipper. If Klipper can't load one, Control and the editor show why, and your other macros and Klipper itself still load. A name that is already a printer command, such as `G28`, can't be taken.

Your macros don't show and won't run from the screen or the console while a print is running or paused, since they could move the toolhead the print is using. The print's own G-code and other macros can still call them.

They're kept in `vo-user-macros.cfg` in the config folder, in Klipper config syntax, so you can also edit them in **Files**. Send `VO_USER_MACROS_RELOAD` after editing the file by hand. Installs and updates leave the file as it is.

## Telling printers apart

With several printers open in one browser, **Settings → General** sets each one apart. They're kept on the printer, so every browser shows them.

- **Printer name** shows in the top bar and in the browser tab's title. While a print runs or is paused, the tab's title starts with its progress. Without a name, the top bar shows the printer's model on wide screens.
- **Color** replaces Valve Oil's amber on that printer's pages and tab icon, and is the color the RGB light [breathes when a print finishes](print-start.md#finished-print-light). Text in the color is made darker or lighter where it needs to be readable. **Default** puts the amber back. The swatches beside the picker are suggested colors, starting with TubaMakes' orange and red, and the picker takes any other color.
- **Icon** takes an SVG file of up to 64 KB and shows it in place of Valve Oil's logo, in the top left of the page and on the browser tab.

## On a phone's home screen

Valve Oil UI can go on a phone's home screen like an app. Open it in the phone's browser and add it to the home screen.

- **iPhone and iPad.** In Safari, tap **Share**, then **Add to Home Screen**. It opens full screen, without Safari's address bar, and is named after the printer when it has a name.
- **Android.** In Chrome, open the **⋮** menu, then **Add to Home screen**. It opens in a Chrome tab.

Each printer is added on its own. The icon opens the address it was added from, so give the printer a fixed address on your router first, or the icon stops working when the printer's address changes. The icon is Valve Oil's, even when the printer has its own.

Browsers don't offer to install it as an app, because the printer serves it over plain HTTP.

## Settings

| Page | What's there |
|---|---|
| **General** | The printer's name, color, icon, [time zone](#time-zone), and [clock](#clock), and this browser's [language](#language) and theme |
| **Add-ons** | [Remote access and AI failure detection](addons.md) |
| **Alerts** | [Notifications](notifications.md), the [load alert](qidi-box.md#load-alert)'s tune and light, the [finished print light](print-start.md#finished-print-light), and [quiet hours](settings.md#quiet-hours) |
| **Camera and timelapse** | Cameras, the printer's [camera picture](#camera-picture), and timelapse videos |
| **Filament and Box** | What happens [when a spool runs out](qidi-box.md#when-a-spool-runs-out), the [humidity warning](qidi-box.md#box-humidity), temperature presets, which can also set the auxiliary fan's speed, [where spools are kept](spoolman.md#where-spools-are-kept), and the QIDI Box's fans under **Advanced** |
| **Hardware** | The fitted [hotend](tools.md#hotends) and [polar cooler](print-start.md#polar-cooler), step loss, and fans, with the bed mesh's area under **Advanced** |
| **Network** | [Wi-Fi and Ethernet](#network), the [network share](network-shares.md), and the [password](#password) |
| **Paired printers** | [Pairing, and what the printers share](paired-printers.md) |
| **Printing** | [Print start](print-start.md), long pauses, and when the motors turn off |
| **Touchscreen** | Brightness, sleep, and the screensaver |

**Toolhead options**, such as the Z direction and the Z offset steps, are in the menu of Home's toolhead card and behind the gear in **Control → Move**. The G-code preview has its own options beside it.

## Time zone

**Settings → General → Time zone** sets the printer's [time zone](settings.md#time-zone), which the printer's clock, the VO screen, and the update window use. It shows the printer's time, and offers your browser's zone when the printer is on another. Valve Oil UI itself shows times in your browser's zone.

## Find a setting

**Search settings** matches setting names, descriptions, and common terms in the language Valve Oil UI is showing. For example, in English, try **out of filament** to find what your QIDI Box does when a spool runs out. Choose a result to open its page. When a result names a setting, the page scrolls to it and outlines its row. Toolhead and G-code preview options open in place. Results follow the settings available on your printer.

## Printer settings

Valve Oil's [saved settings](settings.md#saved-settings) are in **Settings**, on **Printing**, **Filament and Box**, **Hardware**, and **Alerts**. The sweeping resonance test is in **Tune → Motion**, and the Box link monitor is in **System → Diagnostics**. Each is saved on the printer as soon as you change it, as `SAVE_VARIABLE` does, so it applies to every browser and the touchscreen. It takes effect at once unless it says it waits for Klipper to restart.

- Settings the printer has no use for aren't shown. The X/Y homing guard, step-loss, [quiet Z motors](tools.md#max-4-z-motors), and [mainboard fan](tools.md#max-4-fans) settings are only on the Max 4, and the QIDI Box settings need a Box. The circulation fan and heater switching settings need a USB Box, and the fans' heating plate temperatures show once a fan is set below 100%.
- A setting that does nothing while another is off shows once that one is on, such as the hours of **Quiet hours**.
- Settings few people need are under **Advanced**. Press it to open them.
- Turning on **Correct the position after a slip** turns the step-loss monitor on too, and the monitor stays on until it's turned off.
- The **?** beside each setting opens its section of these docs.

## Camera picture

**Settings → Camera and timelapse** has **Picture** beside the printer's own camera. It opens the camera live, with its settings beside it. A change shows at once, and the camera keeps it after a restart.

- **Zoom** goes up to 4×. Drag the picture to choose what it shows. Everything that opens the printer's camera at its usual address, `/webcam/`, shows the zoomed picture, including Fluidd and timelapses. Reload a page that already showed the camera. Photos in [notifications](notifications.md) always show the whole picture. Zooming enlarges part of the picture, so it has less detail. A higher **Resolution** gives some of it back. A zoomed stream has at most 10 frames a second.
- **Brightness**, **Contrast**, **Saturation**, **Sharpness**, **Hue**, and white balance are the camera's own. Exposure, gain, gamma, and flicker reduction are under **Advanced**. If the picture flickers under room lights, set **Flicker reduction** to your mains frequency, 50 or 60 Hz. Each camera shows only what it has. The Smart 5's sets its exposure itself.
- **Resolution** and **Frame rate** restart the camera, so you can change them only between prints. If the camera doesn't start with the new ones, the earlier ones come back.
- During a print with a timelapse, the zoom can't be changed, so every frame shows the same view.
- **Reset picture** puts the camera's own values back. It doesn't change the zoom, the resolution, or the frame rate.

The settings are saved in `crowsnest.conf`, where you can still edit them by hand.

## Other cameras

**Add camera** in **Settings → Camera and timelapse** adds a camera of your own, by its address. Home and Tune show it live. With more than one camera, press the camera's name on Home to choose which one shows, or to show two side by side.

- **HLS Stream** doesn't play in Firefox on a computer. Use Chrome, Edge, or Safari.
- WebRTC streams aren't supported. Programs such as go2rtc and MediaMTX also offer the camera as HLS, and go2rtc as MJPEG. Use one of those addresses.

## Network

**Settings → Network** shows whether the printer is on Wi-Fi or Ethernet, with its address on each, and lists the Wi-Fi networks it can reach, strongest first, with the one it's on marked **Connected**. It looks again each time the section opens, and **Scan** looks again. The list comes from the printer's own Wi-Fi, as the touchscreen's Wi-Fi page does. The Smart 5 shows no Ethernet, since its board's Ethernet port is inside the case.

- **Join** beside a network moves the printer to it, after asking for its password when it has one, and turns on the touchscreen's Wi-Fi switch. The printer stays on the network it's on until the new one connects and gets an address. A wrong password, a network that's out of range, or one that doesn't connect within about a minute leaves it on the network it was on, and the section says why.
- When the page reaches the printer over Wi-Fi, it loses the printer during a join. If the join works, the printer has a new address on the new network, which the section shows when the page can still reach the printer, as over Ethernet. Otherwise, look for the printer on the new network, such as in your router's list of devices or on the touchscreen's Wi-Fi page. If the join fails, the printer is back within two minutes and the section says why.
- Valve Oil UI doesn't join hidden, enterprise, or WEP networks.
- It doesn't scan, join, or turn Wi-Fi off or on while a print is running or paused.
- The switch on the **Wi-Fi** row turns the printer's Wi-Fi off and on, the same as the switch on the VO screen's **Settings → Network**. It's there to turn Wi-Fi off only while the printer is connected over Ethernet, so it can't take the printer off your network, and to turn Wi-Fi on whenever it's off. Wi-Fi stays off after a restart. A printer that starts without an Ethernet connection keeps Wi-Fi on.
- If the page reached the printer at its Wi-Fi address, turning Wi-Fi off loses it there, and the section links to its Ethernet address.

## Password

**Change password** in **Settings → Network** changes the printer's `qidi` password, after you enter the current one. The new one needs at least 8 characters, can't be QIDI's default, and can't have a colon. See [The `qidi` password](install.md#the-qidi-password).

## Printer screen

The screen button at the top of every screen, or under **More** on a phone, opens the printer's touchscreen, live, in a window over the screen you're on. Drag the window by its title to move it and from its corner to resize it, and it stays open as you go between screens. On a phone it opens along the bottom. The lock button turns on control, after asking, so clicks and taps on the picture press the touchscreen, during a print too. The window remembers where it was. If the touchscreen freezes, [restart the VO screen](fluidd.md#restart-the-touchscreen-app).

## SSH console

The console button at the top of every screen, under **More** on a phone, or Ctrl+\`, opens a shell on the printer, as over SSH, in a window over the screen you're on. It signs in with the `qidi` password, and doesn't ask while that's still QIDI's default. The window can be moved, docked to the bottom or right, or minimized, and the shell keeps running as you go between screens. Its toolbar copies, pastes, clears, sets the text size, goes full screen, and disconnects. On a phone it opens full screen, with a row of Esc, Tab, Ctrl, Alt, and arrow keys above the keyboard.

- Select text and press Ctrl+Shift+C, or Cmd+C on a Mac, to copy it. Ctrl+Shift+V or Cmd+V pastes, and right-clicking has both. Ctrl+C stops the running command. Pasting more than one line shows the lines first, so you can run them, paste them without running, or cancel.
- As you type at the prompt, the console suggests commands from Valve Oil's list of printer commands and from your shell history. Tab or → takes the suggestion. Bash's own Tab completion works whenever no suggestion is showing.
- Commands that restart Klipper are marked **Stops a print**. During a print, printing or paused, running one asks first, whether you typed it, ran it with **Paste and run**, picked it from the suggestions, or ran it from the quick commands. Inside a program that takes over the screen, such as `nano` or `top`, Enter goes straight through.
- The quick commands along the bottom of the window run common commands, such as following `klippy.log` or showing disk use. **Add** saves your own, which every browser then shows.
- The shell keeps running for 10 minutes after you close or reload the page, and the same browser picks it up again with what it showed. **Disconnect** ends it straight away. After 30 minutes without typing, the console asks for the password again, unless it's QIDI's default, and whatever you started keeps running meanwhile. Installing a Valve Oil update ends open shells.
- Three wrong passwords in a row make the console wait 30 seconds before the next try. Up to four shells can run at once.
- Commands run as `qidi`, as over SSH, and `sudo` asks for the password. During a print, don't run commands that read or copy very large files, which can take the memory Klipper needs.

## What the Box did

The **Box** tab of **History** lists every load, unload, filament change, eject, and insertion of a QIDI Box, with its time, how long it took, and whether it worked. Filter the list by slot, by what the Box did, or by result, for example to find every load that failed. It works during a print and while Klipper is stopped.

**Load distances** shows what a load is made of, and you can change the distances where they're drawn. They apply to every slot without its own value.

- **Parking distance** is how far behind the hub the filament waits.
- **Hub to toolhead** is the distance the printer measured over the loads so far.
- **Fast push** and **Slow push** share that distance, so changing one changes the other. The printer [sets them itself](qidi-box.md#what-the-printer-measures) until you save your own, and the arrow beside the field goes back to that.

Select a line to replay it. The replay shows where the filament's end was, what each sensor read, and how far and how fast each move went. The extruder changes speed as it goes, so its moves show an average. Play it, step from move to move, or drag the timeline. A replay moves nothing on the printer. The newest 500 can be replayed, and the newest 100 that failed or needed recovery stay after that.

**Save replay** saves it as a file, and **Open a replay** opens one saved on any printer. Attach the file when you [report a Box problem](troubleshooting.md#reporting-a-problem). It has the names of the filament and the print in it.

## Resuming after a power cut

When the power goes off during a print that got past its first layer, Home offers to resume it once the printer is back up, as the touchscreen does. So it does when Klipper stops during such a print because a board lost its connection, the nozzle didn't heat as expected, or the move queue overflowed. Valve Oil restarts Klipper then, and the heaters stay off until you resume. The print card says **Print interrupted**, with the file and the layer it stopped at.

- **Resume print** asks first, then heats up and carries on from where the nozzle was, or up to about a second before it. Before you confirm, check that the part is still on the bed and nothing is in the toolhead's way. It's refused while Valve Oil's installer or a QIDI firmware update runs, or while a Box dries.
- **Discard** marks the print cancelled, so neither Valve Oil UI nor the touchscreen offers it again.
- Starting another print ends the offer too, however you start it.
- **Load filament first** means the toolhead's filament sensor sees no filament, as after a runout pause. Load the slot or the external spool, and **Resume print** comes back once the filament reaches the toolhead.

## Language

Valve Oil UI is in English, French, Spanish, Hungarian, Japanese, Russian, and Simplified Chinese. It starts in your browser's language when it has it, and in English otherwise. **Settings → General → Language** picks another, kept in that browser. Fluidd's language is set in Fluidd.

Only Valve Oil UI's own text changes language. What the printer writes stays in English, such as Klipper's messages, the console, printer warnings, QIDI Box errors, and update messages. Macro, command, file, and product names stay as they are.

### Clock

Times follow the printer's [clock](settings.md#clock), 12-hour or 24-hour, whatever language your browser is in. **Settings → General → Clock** picks it for the whole printer, so the VO screen and Fluidd change too. Dates keep your browser's order, so a German browser shows `9 Dec`.

Corrections and new languages are welcome as pull requests. See [`ui/README.md`](../ui/README.md#translations).

## Updates

**System → Updates** has everything the **Valve Oil** section of Fluidd's Settings has, plus each install's steps as it runs and **Check now**. The installer's logs are in **System → Logs**. It shows the installed release, the QIDI firmware, each board's firmware, and what's waiting, with **Update now**, the **Automatic updates** and **Receive experimental updates** switches, **Check for updates**, and the **Update window**. See [Updating](install.md#updating) for how updates work.

- **Check now** checks for updates straight away and installs nothing, whether or not automatic updates are on. See [Automatic updates](install.md#automatic-updates).
- **Check for updates** sets how often the printer asks GitHub for a new release, every 6 hours unless you change it.
- If you changed Valve Oil's files on purpose, close the warning **Valve Oil needs to be installed again.** with its **X**. **System → Updates** still says it, and the warning comes back after an update if the files are changed again. With automatic updates on, closing it doesn't stop Valve Oil from being installed again.
- A waiting release lists what changed in each release since the one installed, with a link to each change on GitHub.

- While an update runs, a banner on every screen says not to turn the printer off. The page reconnects by itself when the printer's services come back.
- After an update that failed or stopped part way, **Report a problem** has **Download support bundle**, and **Open an issue**, which has you download the bundle before it opens a GitHub bug report. Both are always in [**System → Diagnostics**](#diagnostics). See [Reporting a problem](troubleshooting.md#reporting-a-problem).
- **Uninstall** runs the same [uninstall](install.md#uninstall) as the installer, without the questions, and puts QIDI's firmware back on the boards. Fluidd's **Valve Oil** settings don't have it.
- A QIDI firmware update that stopped part way says where, with **Continue the update**.
- A board Valve Oil doesn't support yet has **Open a support issue** and **Download the report**. See [Boards Valve Oil doesn't support yet](install.md#boards-valve-oil-doesnt-support-yet).

## Diagnostics

**System → Diagnostics → Fault check** reads the printer's logs for faults Valve Oil knows of, and says for each one what happened and what to do. Pick how far back to look (**Since Klipper started**, **Last 24 hours**, or **Whole log**), then press **Check the logs**. It runs at low priority, so it doesn't slow a print.

**Download report** saves what it found, to attach to an issue. **Download support bundle** downloads the printer's logs with that report, and **Open an issue** opens a bug report for it. What each finding means is in [Diagnostics](troubleshooting.md#diagnostics).

On the Max 4, **Stored driver faults** lists the faults the X and Y motor drivers remember. See [Faults stored in the motor drivers](troubleshooting.md#faults-stored-in-the-motor-drivers).

## What the installer does

The installer puts Valve Oil UI in `~/vo-valve-oil-ui` and serves it beside [this project's Fluidd](fluidd.md), through the same Moonraker connection, so there's nothing to set up. Updates replace it, and open tabs switch to the new version by themselves. If the installer doesn't recognize QIDI's web server configuration, `/valve-oil/` isn't served. See [Fluidd and the web server](under-the-hood.md#fluidd-and-the-web-server).

## Undoing it

Uninstalling, over SSH or with **Uninstall** in [System → Updates](#updates), removes Valve Oil UI and puts QIDI's Fluidd back.
