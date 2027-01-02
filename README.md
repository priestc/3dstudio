# 3D Studio

A web page between my projects and the 3D printer, at `http://3dstudio.lan`. It watches the projects installed on it, asks whether
to print each new revision, slices it, prints it on the Bambu Lab H2D, and counts the filament.

- **Pages.** The front page has the printer's state and the print history. Ready to print (new revisions and projects), Filament and Inventory have their own.
- **Revisions.** It checks each project's GitHub repo every minute. A new revision is offered on the page.
- **Only what changed.** Parts whose shape has already been printed are left out. Tick them to print them again.
- **Slicing.** Done with Bambu Studio's own command line and H2D profiles, with a Textured PEI plate and 0.4 mm nozzles.
- **Items.** Each thing printed has its own page, with all its revisions and prints, and what the test prints cost on the way to the final version.
  Mark it as done when it needs no more revisions; a newer revision opens it again.
- **Prompt Claude.** An item's page has a link that starts a Claude Code session about it in Claude Desktop, in your own copy of its repo, so it can
  commit. Under Settings, fill in the folder your repos are in. Claude asks to confirm the folder, and sends nothing until you do.
- **Place on the plate.** Each print goes where the fewest earlier ones were, to spread the wear. ABS, ASA and nylon stay in the middle, as they warp.
- **Pauses.** A part can stop the print to have a nut or magnet dropped in. The page says what to do, before and during the print.
- **Printing.** Straight to the printer over the network. One spool per print.
- **What's loaded.** It reads the AMS and spool holders from the printer, and links each slot to the spool with that material and colour. When
  several spools fit, or none, it asks which one it is.
- **Camera.** While something prints, the front page shows the printer's camera. It needs `ffmpeg` on the server, and LAN Mode Liveview on at the printer.
- **Filament.** Each finished print's sliced weight comes off its spool. A stopped print counts for the share of its time that ran, which
  is an estimate; press Correct to change it. Prints started from Bambu Studio are listed too, with their grams to be filled in.

## Filament from smart-home

Under Filament, "Get my purchases from smart-home" asks smart-home for access. After you press Grant access there, it gives 3D Studio
its own key, which can only read filament purchases. Each spool bought is then listed, with its material, colour and weight worked out from
the product name: tick the ones you still have. Colours are approximate; press a spool to change it. Revoke the key at `smart-home.lan/apps`.

### What a print costs

"Get prices from smart-home" asks for one more key, which can read what the filament cost, before tax. A pack's price is shared between its spools,
and each print then shows the cost of its filament, before printing and after. Prices can also be typed in per spool. Electricity isn't counted.

## Inventory

Things that can go into a print, such as magnets, inserts, nuts and circuit boards: every product in smart-home's **Projects** zone except filament.
Under Inventory, "Get my products from smart-home" asks for access, with a key of its own. Counts start as what the receipts say was
bought; press an object to correct its count, note its size, or leave it out of the list. Later purchases are added to your count.
Things that aren't in smart-home are added with "Add something"; their ids start at 1000000 and `last_bought` is null.
Press an object to give it a photo of your own, which is kept with the data on tank2 and shown instead of smart-home's.

Any app or script on the home network can read the list:

```
curl http://3dstudio.lan/api/inventory
{"objects": [{"id": 647, "name": "Super Powerful Magnets Strong Disc M (5x2-50pcs)", "count": 46, "counted": true,
              "note": "5 mm across, 2 mm thick", "last_bought": "2026-04-27", "photo": "http://smart-home.lan/api/products/647/photo"}]}
```

`counted` is false while the count, or part of it, is only worked out from receipts or a label. `photo` can be null. Objects that have run out or are left out aren't
listed. If the list can't be read, the answer has an error status and `{"error": "why"}`.

## My prints

My own prints are in this repo, which is installed on the page like any other project:

- `3d_prints/`: what is offered for printing, a folder per print. `project` in its `print.toml` says what it belongs to, such as smart-home.
- `designs/`: the models they come from, with their sources and READMEs. Those without a folder in `3d_prints/` aren't offered.
  - `phone_mount/`, `recording_cart/`, `streamdeck_mount/`: from takeloom. MIT, see `designs/LICENSE`.
  - `relay-enclosure/`, `softener-cap/`: from smart-home.

## Adding prints to a project

Put a folder per print in `3d_prints/`, each with a `print.toml`. The STL files can be anywhere in the repo.

```toml
title = "USB cradle test"    # the part, or the set when there are several parts
project = "Audio recording cart"      # optional: what it belongs to. Otherwise the repo's name
revision = 8                 # raise it once this one has been printed
kind = "test"                # or "final"
material = "PLA"             # what it's meant to be printed in
notes = "What changed, and what to try."

[settings]                   # all optional; the rest is Bambu's 0.20 mm Standard
layer_height = 0.2
walls = 3
infill = 12                  # percent
infill_pattern = "gyroid"
supports = false
brim = 4                     # mm

[[parts]]
name = "Cradle, fit D"
file = "../../recording_cart/printed/stl/usb_test_cradle_d.stl"      # relative to this file, turned the way it prints
since = 8                    # the revision it last changed in
pauses = [{ at = 7.2, note = "Drop an M5 nut into the round pocket" }]      # optional
```

`at` is in mm: the height of the first layer printed after the pause, as on the slider in Bambu Studio's preview. To seal in a nut, that is the first
layer that covers its pocket. Everything on the plate waits, and the print goes on when Resume is pressed on the printer.

A part is always one: how many copies to print is chosen on the page, each time.

The number only goes up after the previous revision has been printed. Until then, change the parts and leave the number as it is: the page
offers the new shapes. A number that was raised too early can be put back, as long as nothing above it was sent to the printer.

List every part, also the unchanged ones. `since` tells 3D Studio what was printed before it knew the project; after that it goes by the
shapes themselves. Run `3dstudio check` in the repo before committing.

### Projects made of several prints

Something bigger, such as the recording cart, gets a page of its own with a `project.toml` in a folder in `3d_prints/`. Its sub parts are
the prints whose `project` is its title. It isn't offered for printing itself.

```toml
title = "Audio recording cart"
design = "../../designs/recording_cart"      # optional: the folder with its models
notes = "What it is, and how far along."
```

## Installing on tank2

1. Unpack Bambu Studio's Ubuntu 24.04 AppImage: run it with `--appimage-extract` and move `squashfs-root` to
   `~/.local/share/3dstudio/bambu-studio`.
2. `pipx install git+https://github.com/priestc/3dstudio.git`
3. Install `3dstudio.service` as a user service; see the top of the file.
4. Name: point `3dstudio.lan` at tank2 in the router's DNS, and copy `3dstudio.nginx` to `/etc/nginx/sites-enabled/3dstudio`.
5. On the printer: Settings, LAN Only Mode, turn on Developer Mode. Then enter its access code on the page, under Settings.

Data is in `~/.local/share/3dstudio`, readable only by its user, as it holds the printer's access code.

The page has no login: anyone on the home network can start a print. Other websites can't.

## Developing

`python -m pytest tests` needs Bambu Studio, as it slices for real. It uses a pretend printer.
