// Plug-in enclosure for an ESP32 BLE relay: one box holding the USB charger
// and the dev board, which plugs straight into the wall like a night light.
//
//   wall | back plate | charger ............ |
//        |            | cable bay            |   (board stands on edge,
//        |            | board (antenna up)   |    its edge toward the wall)
//
// Two printed parts:
//   plate  - goes against the wall. The charger's prongs pass through it, a
//            low pocket locates the charger, and a fin holds the board by its
//            header pins (they push into two slots, like the foam it sits on now).
//   shell  - five-sided cover that slides over the plate from the front. Ribs
//            inside press the charger into the outlet, and two M2 screws through
//            its left side into the fin hold it all together, so pulling the
//            box out of the wall brings the charger with it.
//
// Assembly: push the charger's prongs through the plate, plug in the short
// USB cable, press the board's pins into the fin, coil the cable in the bay,
// slide the shell on, and drive in two M2 x 8 self-tapping screws.
// Cable: a 6" / 15 cm micro-USB cable with a right-angle USB-A plug and a
// right-angle micro plug.
//
// Print both parts in PETG (the charger runs warm) with no supports:
// the plate back-side down, the shell front-face down.
//
// Plug into the TOP socket with the board above the charger; the lower socket
// stays free. (Both chargers are non-polarised, so it also works upside down
// in the bottom socket.)
//
// All sizes in mm. Measure your parts with calipers and correct the tables:
// the charger figures are from listings, not measurements.
//
// Render: bash render.sh

// ── Choose ───────────────────────────────────────────────────────────────
charger = "apple";      // "apple" | "samsung"
board   = "devkit_v1";  // "devkit_v1" | "devkitc"
label   = "";           // debossed on the front, e.g. "patio"; "" for none
part    = "assembly";   // "shell" | "plate" | "print" | "assembly" | "exploded"

// ── Measure these ────────────────────────────────────────────────────────
CHARGERS = [
  // name,     width (across), height, depth (wall to front, no prongs),
  //           USB port on the "front" or "bottom",
  //           prong centre offset from the back face's centre: x, y (up)
  ["apple",    25.6, 25.6, 28.6, "front",  0, 0],
  ["samsung",  41.0, 56.0, 22.5, "bottom", 0, 8],
];
BOARDS = [
  // name,      PCB length, PCB width, header row spacing (pin centre to centre)
  ["devkit_v1", 51.5, 28.3, 25.4],   // DOIT ESP32 DevKit V1, 30 pins
  ["devkitc",   54.4, 27.9, 25.4],   // Espressif ESP32-DevKitC, 38 pins
];
pin_len    = 6.0;   // header pins below the black plastic strip
board_tall = 9.0;   // plastic strip + PCB + tallest part (module, USB jack, buttons)

// ── Fit and shape ────────────────────────────────────────────────────────
clr        = 0.25;  // gap per side between plate and shell, charger and pocket
wall       = 2.2;
plate_t    = 2.4;   // keep thin: the prongs lose this much reach into the outlet
corner_r   = 3;
fin_t      = 8.5;   // thickness of the fin the pins push into
pin_slot   = 1.0;   // slot width; 1.0 grips 0.64 mm square pins, raise if too tight
bay        = 22;    // between charger and board, for the cable and micro-USB plug
top_gap    = 6;     // above the board's antenna
cable_room = 6;     // beside the board
pocket_h   = 5;     // height of the charger's locating pocket on the plate
pocket_w   = 1.2;
screw_d    = 2.4;   // M2 clearance through the shell
pilot_d    = 1.7;   // M2 self-tapping into the fin
vent_w     = 1.6;

// ── Derived ──────────────────────────────────────────────────────────────
function pick(t, n) = let(i = search([n], t)[0]) assert(is_num(i), str("unknown preset: ", n)) t[i];
C = pick(CHARGERS, charger);
B = pick(BOARDS, board);
cw = C[1]; ch = C[2]; cd = C[3]; port = C[4]; pdx = C[5]; pdy = C[6];
bl = B[1]; bw = B[2]; rs = B[3];

bottom_gap = port == "bottom" ? 16 : 1;   // right-angle USB-A plug under the charger
front_gap  = port == "front"  ? 16 : 7;   // plug in front, or the cable running up
in_w  = max(cw + 2 * (clr + pocket_w) + 2 * clr, fin_t + board_tall + cable_room);
bz0   = 1.5;                               // board's wall-side edge, off the plate
fin_d = bz0 + bw + 1.5;
in_d  = max(cd + front_gap, fin_d + 8);
cy0   = bottom_gap;                        // charger bottom
yb    = cy0 + ch + bay;                    // board bottom (USB end)
in_h  = yb + bl + top_gap;
xl    = -in_w / 2;                         // inside of the left wall
fin_x = xl + clr;                          // fin against the left wall
row_z = [bz0 + (bw - rs) / 2, bz0 + (bw + rs) / 2];
screw_y = [yb + 8, yb + bl - 8];
screw_z = fin_d / 2;

echo(str("Outside: ", in_w + 2 * wall, " wide x ", in_h + 2 * wall, " tall x ",
         in_d + wall + plate_t, " deep (from the wall)"));

$fn = 40;

module rbox(x0, x1, y0, y1, z0, z1, r) {
  r = min(r, (x1 - x0) / 2 - 0.01, (y1 - y0) / 2 - 0.01);
  if (r <= 0.01) translate([x0, y0, z0]) cube([x1 - x0, y1 - y0, z1 - z0]);
  else hull() for (x = [x0 + r, x1 - r], y = [y0 + r, y1 - r])
    translate([x, y, z0]) cylinder(h = z1 - z0, r = r);
}

// ── Plate (wall side) ────────────────────────────────────────────────────
module plate() {
  ccx = 0; ccy = cy0 + ch / 2;
  difference() {
    union() {
      rbox(xl + clr, -xl - clr, clr, in_h - clr, -plate_t, 0, corner_r - wall);
      // charger pocket (open at the bottom when the port is there)
      difference() {
        rbox(-cw / 2 - clr - pocket_w, cw / 2 + clr + pocket_w,
             cy0 - clr - pocket_w, cy0 + ch + clr + pocket_w, 0, pocket_h, 1);
        rbox(-cw / 2 - clr, cw / 2 + clr, cy0 - clr, cy0 + ch + clr, -1, pocket_h + 1, 0.5);
        if (port == "bottom") translate([-cw / 2, cy0 - 5, -1]) cube([cw, 6, pocket_h + 2]);
      }
      // fin for the board's header pins
      translate([fin_x, yb - 1, 0]) cube([fin_t, bl + 2, fin_d]);
    }
    // prong holes (US blades: 6.35 x 1.5, 12.7 apart)
    for (s = [-1, 1]) translate([ccx + pdx + s * 6.35 - 1.3, ccy + pdy - 3.7, -plate_t - 1])
      cube([2.6, 7.4, plate_t + 2]);
    // pin slots
    for (z = row_z) translate([fin_x + fin_t - pin_len - 0.5, yb + 1, z - pin_slot / 2])
      cube([pin_len + 1, bl - 2, pin_slot]);
    // screw pilots from the left
    for (y = screw_y) translate([fin_x - 1, y, screw_z]) rotate([0, 90, 0])
      cylinder(h = 7, d = pilot_d);
  }
}

// ── Shell (cover) ────────────────────────────────────────────────────────
module shell() {
  difference() {
    rbox(xl - wall, -xl + wall, -wall, in_h + wall, -plate_t, in_d + wall, corner_r);
    rbox(xl, -xl, 0, in_h, -plate_t - 1, in_d, corner_r - wall);
    // screws into the fin
    for (y = screw_y) translate([xl - wall - 1, y, screw_z]) rotate([0, 90, 0])
      cylinder(h = wall + 2, d = screw_d);
    // vents: top (over the antenna) and bottom (under the charger)
    for (i = [-2 : 2]) {
      translate([i * in_w / 6 - vent_w / 2, in_h - 1, 5]) cube([vent_w, wall + 2, in_d - 10]);
      translate([i * in_w / 6 - vent_w / 2, -wall - 1, 5]) cube([vent_w, wall + 2, in_d - 10]);
    }
    // vents in both sides beside the charger
    for (s = [-1, 1], k = [0 : 3]) translate([s * (in_w / 2 + wall / 2), cy0 + ch * (k + 1) / 5, 5])
      translate([-wall, -vent_w / 2, 0]) cube([wall * 2, vent_w, in_d - 10]);
    if (label != "")
      translate([0, yb + bl / 2, in_d + wall - 0.6]) linear_extrude(1)
        text(label, size = min(6, in_w * 0.17), halign = "center", valign = "center",
             font = "Liberation Sans:style=Bold");
  }
  // ribs that press the charger into the outlet (clear of the USB plug)
  if (port == "front") {
    for (s = [-1, 1]) translate([s * (cw / 2 - 1.5) - 1.5, cy0 + 2, cd + 0.3])
      cube([3, ch - 4, in_d - cd - 0.3 + 0.01]);
  } else {
    translate([-cw / 2 + 4, cy0 + 4, cd + 0.3]) cube([cw - 8, ch - 8, in_d - cd - 0.3 + 0.01]);
  }
}

// ── Stand-ins for the preview ────────────────────────────────────────────
module charger_mock() {
  color([0.95, 0.95, 0.95]) translate([-cw / 2, cy0, 0]) cube([cw, ch, cd]);
  color([0.75, 0.75, 0.7]) for (s = [-1, 1])
    translate([pdx + s * 6.35 - 0.75, cy0 + ch / 2 + pdy - 3.17, -16]) cube([1.5, 6.35, 16]);
}
module board_mock() {
  x0 = fin_x + fin_t;
  color([0.1, 0.1, 0.1]) translate([x0, yb, bz0]) cube([2.5, bl, 2.5]);            // header strip (one shown)
  color([0.1, 0.1, 0.1]) translate([x0, yb, bz0 + bw - 2.5]) cube([2.5, bl, 2.5]);
  color([0.15, 0.2, 0.15]) translate([x0 + 2.5, yb, bz0]) cube([1.6, bl, bw]);     // PCB
  color([0.8, 0.8, 0.82]) translate([x0 + 4.1, yb + bl - 25.5, bz0 + bw / 2 - 9]) cube([3.2, 25.5, 18]); // module
  color([0.7, 0.7, 0.7]) translate([x0 + 4.1, yb - 0.5, bz0 + bw / 2 - 4]) cube([3, 5.5, 8]);         // micro-USB
}

if (part == "plate") plate();
else if (part == "shell") shell();
else if (part == "print") {
  plate();
  translate([in_w + 2 * wall + 10, 0, in_d + wall]) rotate([180, 0, 0]) translate([0, -in_h, 0]) shell();
}
else if (part == "exploded") {
  color([0.16, 0.47, 0.62]) plate(); charger_mock(); board_mock();
  color([0.85, 0.55, 0.2], 0.9) translate([0, 0, in_d + 30]) shell();
}
else {
  color([0.16, 0.47, 0.62]) plate(); charger_mock(); board_mock();
  color([0.85, 0.55, 0.2], 0.35) shell();
}
