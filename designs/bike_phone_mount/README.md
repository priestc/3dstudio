# Bike phone mount

The phone mount for [custom_ebike](https://github.com/priestc/custom_ebike), held at three points: the stem, and the
handlebar on each side of it. Only the test clamp exists so far.

`clamp_test.scad` is a two-piece clamp (print the half twice) with a split TPU ring inside. One clamp fits both the
handlebar (32 mm measured) and the stem (33 mm measured); only the ring changes. The ring is 2.5 mm thick on the bar and
2 mm on the stem, and a ridge keeps it in place.

Needs two M6 x 25 flange bolts, four M6 washers and two M6 flange nuts per clamp, all from the BESITU kit in the inventory. Tighten both sides evenly. If the halves touch, the
ring is too thin.

`bash render.sh` makes the STL files.
