# 3D Studio

A web page between my projects and the 3D printer, at `http://3dstudio.lan`. It watches the projects installed on it, asks whether
to print each new revision, slices it, prints it on the Bambu Lab H2D, and counts the filament.

- **Revisions.** It checks each project's GitHub repo every minute. A new revision is offered on the page.
- **Only what changed.** Parts whose shape has already been printed are left out. Tick them to print them again.
- **Slicing.** Done with Bambu Studio's own command line and H2D profiles, with a Textured PEI plate and 0.4 mm nozzles.
- **Printing.** Straight to the printer over the network. One spool per print.
- **Filament.** Each finished print's sliced weight comes off its spool. A stopped print counts for the share of its time that ran, which
  is an estimate; press Correct to change it. Prints started from Bambu Studio are listed too, with their grams to be filled in.

## Filament from smart-home

Under Filament, "Get my purchases from smart-home" asks smart-home for access. After you press Grant access there, it gives 3D Studio
its own key, which can only read filament purchases. Each spool bought is then listed, with its material, colour and weight worked out from
the product name: tick the ones you still have. Colours are approximate; press a spool to change it. Revoke the key at `smart-home.lan/apps`.

## Adding prints to a project

Put a folder per print in `3d_prints/`, each with a `print.toml`. The STL files can be anywhere in the repo.

```toml
title = "USB cradle test"
revision = 8                 # raise it to offer a new print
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
count = 1
since = 8                    # the revision it last changed in
```

List every part, also the unchanged ones. `since` tells 3D Studio what was printed before it knew the project; after that it goes by the
shapes themselves. Run `3dstudio check` in the repo before committing.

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
