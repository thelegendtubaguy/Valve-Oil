# Paired printers

[← Back to the docs](README.md)

Pair the Valve Oil printers on your network and you can control all of them from one address. They can also share your filaments, spools, temperature presets, and notification services, tell you when another one needs you, pass Valve Oil updates on to each other, and print what another one has queued. Up to 16 printers can be paired.

Nothing is shared until you pair printers, and pairing has to be accepted on both of them.

## Pair two printers

1. Turn both printers on, on the same network. Valve Oil UI and the VO screen offer to pair when they find another one. You can also open **Settings → Paired printers** and press **Pair** beside it.
2. The other printer asks whether to pair, and names every printer that will be paired. Check that both show the same six digits.
3. Press **Accept** on the other printer, in Valve Oil UI or on its touchscreen. The request ends by itself after 5 minutes.

If the digits differ, press **Decline**. Something between the printers changed what they sent.

A printer that pairs with one of a group is paired with all of them. If a printer isn't found, use **Add by address** with its IP address, and see [Network and ports](#network-and-ports).

**Whoever can open one paired printer can control the others.** Pair only printers that the same people may use.

## Use every printer from one address

With printers paired, Valve Oil UI has a menu of them, with what each is doing. Pick one to see and control it. The address in your browser stays that of the printer you opened, so a bookmark, a phone's home screen icon, or [Tailscale](addons.md#tailscale) on one printer reaches all of them.

- Each printer shows its own Valve Oil UI, so two printers on different releases can look a little different.
- The first printer has to be on. If it's off, open any other printer's address.
- It works for the devices that the first printer's Moonraker trusts, which are all those with a private network address unless you changed `trusted_clients` in `moonraker.conf`. The other printers see such a device as the first printer.
- Another printer's camera comes straight from that printer. Where your browser can reach only the first one, as with Tailscale on one printer or over HTTPS, it comes through the first printer, as still pictures while that one prints.

## See every printer at once

While printers are paired, **Printers** in Valve Oil UI's sidebar has a card for each of them. A card shows the printer's camera, state, and temperatures. While it prints or is paused, it also shows the file, progress, and time left, or what the print start is doing. Between prints it shows the last print and how it ended. Press a card to open that printer.

The cameras are live and come straight from each printer, so your browser has to reach each one. Where it can't, as with Tailscale on one printer or over HTTPS, the card shows still pictures instead.

### Print statistics

Below the cards are the hours printed, the filament used, and how many prints finished in the last 7, 30, 60, 90, 180, or 365 days, for each printer and for all together. Paired printers always share these.

- The time and filament of finished, cancelled, and failed prints count, from each printer's own history. That includes prints from before you paired the printers. A running print counts once it ends.
- Weights are approximate.
- A print cut off by a power loss counts as not finished, without its time and filament, since the printer has no record of them.
- Jobs you delete from a printer's history stop counting after its next print or restart.
- A printer that's off keeps counting, and one you unpair no longer counts.

## Choose what to share

The question to pair names what the printers will share. To change that, before or after pairing, use the switches in **Settings → Paired printers** on each printer. Two printers share something only while it's on for both.

| Switch | What is shared |
|---|---|
| **Filaments** | The [filaments you added](qidi-box.md#the-filament-library) and your edits of Valve Oil's |
| **Spools** | Spools with a tag or a weight in the [spool library](qidi-box.md#the-spool-library), what each printer used from them, and which spool is in which slot. It shows only while spools are kept on the printer. |
| **Temperature presets** | Each preset, on the printers that have its heaters and fans and can reach its temperatures |
| **Notification services** | The [services](notifications.md) you set up. Each printer still sends its own messages. |
| **Alerts** | A note in Valve Oil UI when another printer's print finished, failed, or paused, or its Klipper stopped |
| **Update downloads** | New Valve Oil releases. The first printer to install one downloads it, and the others copy it. Each printer still installs only when its own [automatic updates](install.md#automatic-updates) say so, and checks the copy against GitHub's checksum. |
| **Print queue** | The prints waiting on printers of the same model, so a free one can [print them](#print-it-on-a-free-printer). It shows only when you have two of a model. |

Other print files aren't shared.

A change reaches the other printers within a minute. One that is off gets it when it's back on. While a printer prints or is paused, it waits with changed filaments, presets, and notification services until the print ends.

### Items that look the same

Two printers can have a filament, preset, or notification service with the same name. Valve Oil doesn't guess whether they are one. **Settings → Paired printers** lists them, with identical ones already marked, so one press joins them. Where they differ, pick whose values to keep, or keep both under different names.

A tagged spool that both printers know is joined without asking, since each tag has its own serial number.

## Print it on a free printer

While a printer is free, it shows what is [queued](print-start.md#queue-prints) on your paired printers of the same model. It's in the queue, and on Home when nothing is queued on the free printer itself. Prints on other models don't show, since a file is sliced for one.

1. Press **Print here** beside a print, on the free printer.
2. Choose this printer's slots. A slot with the same filament and color is already chosen. Where nothing matches, pick one.
3. Take the last part off the bed and start it. The file is copied first, which takes about 25 seconds for 50 MB while the other printer is printing.

One copy leaves the other printer's queue. If the copying or the start fails, it goes back in its place. Once the print has started, it belongs to this printer, and you can print it again here if it fails.

Meanwhile the other printer shows which printer the copy is going to, and goes on with its next print. If the two lose each other, the copy stays marked like that, so it isn't printed twice. Press **Take back** to have it in the queue again. If the free printer had already started it, both then print it.

## Unpair

Press **Unpair** beside a printer in **Settings → Paired printers**, on any printer of the group. It keeps the filaments, spools, presets, and notification services it has, and later changes no longer cross. To stop someone who had access through it, also change what they know, such as a notification service's token.

## Network and ports

Paired printers talk to each other directly on your network. **No port has to be opened on your router, and nothing goes through a Valve Oil server.**

| Port | From and to | Used for | Encrypted |
|---|---|---|---|
| TCP 80 | Between paired printers, both ways | Pairing, everything they share, alerts, queued prints, and copies of updates | Yes, except the first greeting, the pairing request, and how two printers of a group agree on a key when they first talk. They sign that, so nothing can take a printer's place. |
| TCP 80 | From the printer you opened to the one you picked | Showing the other printer's Valve Oil UI | No, as when you open that printer yourself |
| UDP 5729 | Each printer to the whole network (broadcast) | Finding printers | No |
| UDP 5863 | Each printer to 239.255.255.250 (multicast) | Finding printers | No |
| TCP 80 | From your browser to each printer | Another printer's camera | No, as when you open that printer yourself |
| TCP 443 | Each printer to GitHub | Checking for updates, and downloading one that no paired printer has | Yes |
| TCP 7140 | Inside each printer only | The pairing service | It can't be reached from the network |

Printers send a UDP announcement every 5 seconds, to one of the two ports in turn, whether they are paired or not. QIDI's apps find printers by them, and every Valve Oil printer listens for them, paired or not. Each holds the printer's name, model, IP address, serial number, MAC address, Wi-Fi signal, and whether it's printing, and any device on the network can read it.

Any device on your network can ask a printer for its name, model, Valve Oil version, whether it can pair, and the random ID paired printers know it by. One that asks to pair also gets the names of the printers already paired, since the question on both printers names them. Everything else is only for the paired printers. Each pair of printers has its own key, which never leaves them.

### Firewalls and separate networks

- **Printers on the same network** need nothing, unless the router keeps devices apart. Guest Wi-Fi often does, and so does a setting called client isolation or AP isolation. Put the printers on a network without it.
- **Printers on two networks or VLANs** need TCP 80 allowed between them, both ways. That's all they need. They won't find each other, because announcements stay within a network, so use **Add by address**.
- **Your phone or computer** needs only the printer whose address you open, on TCP 80. To see the other printers' cameras live while that one prints, or on the **Printers** page, it needs TCP 80 on them too.
- **Give printers fixed addresses** in the router if they are on separate networks. On one network, a paired printer that gets a new address is found again by itself.

### A printer isn't found or isn't answering

1. Open the other printer's address in a browser. If its page doesn't open, the printer is off, on another network, or has a new address.
2. Check that both printers run a Valve Oil release with paired printers, in **System → Updates**.
3. Check that neither is on guest Wi-Fi, and that TCP 80 is allowed between them as above.
4. If its page opens and it's still not listed, use **Add by address**.

A printer that is paired and not answering keeps working by itself, and shares again once it's back. If **Settings → Paired printers** says that a printer needs an update, the two can't share that kind until it has one. Everything else is still shared.
