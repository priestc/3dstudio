// Test clamps for the custom_ebike phone mount: PETG clamps with a split TPU ring inside.
// One is round, for the handlebar, and one is oval, for the stem.
// Everything prints standing on end, with the bar's axis vertical, so that clamping doesn't pull the layers apart.
part = "assembly_stem";   // half_bar, half_stem, ring_bar, ring_stem, assembly_bar, assembly_stem, overlap_bar, overlap_stem
$fn = 180;

// Measured, [side to side, top to bottom]. The clamp splits into a top and a bottom half.
bar = [32, 32];      // widest part of the handlebar, beside the stem (nominally 31.8)
stem = [33, 37];

ring_t = 2.5;        // thickness of the rings
width = 16;          // along the bar
wall = 5;
gap = 2;             // between the halves before tightening; this is how far the rings can be squeezed
ear = 6;             // thickness of each ear: an M6 x 25 flange bolt with two washers and a flange nut fits
bolt_out = 6.5;      // from the round part to the bolt: its 14 mm flange clears it
ear_out = 7.5;       // from the bolt to the end of the ear
bolt_d = 6.5;
ridge = 1;           // 45 degree ridge around the ring that keeps it from sliding out
slit = 1.5;          // the ring opens here to go over the bar

module oval(size, grow, h) linear_extrude(h) scale([(size.x+2*grow)/100, (size.y+2*grow)/100]) circle(d=100);

module groove(size, grow, h) // a 45 degree V ridge of height h, halfway up
  hull() {
    translate([0, 0, width/2 - h]) oval(size, grow, 2*h);
    translate([0, 0, width/2 - 0.005]) oval(size, grow + h, 0.01);
  }

module half(size) {
  bolt_x = size.x/2 + ring_t + wall + bolt_out;
  ear_x = bolt_x + ear_out;
  difference() {
    union() {
      oval(size, ring_t + wall, width);
      translate([-ear_x, 0, 0]) cube([2*ear_x, gap/2 + ear, width]);
    }
    translate([0, 0, -1]) oval(size, ring_t, width + 2);
    groove(size, ring_t - 0.01, ridge + 0.2);
    translate([-50, -100 + gap/2, -1]) cube([100, 100, width + 2]);
    for (s=[-1,1]) translate([s*bolt_x, -1, width/2]) rotate([-90,0,0]) cylinder(h=20, d=bolt_d, $fn=48);
  }
}

module ring(size) difference() {
  union() { oval(size, ring_t, width); groove(size, ring_t - 0.01, ridge); }
  translate([0, 0, -1]) oval(size, 0, width + 2);
  translate([0, -slit/2, -1]) cube([50, slit, width + 2]);
}

module assembly(size) {
  color("#333") half(size);
  color("#555") rotate([0,0,180]) half(size);
  color("#4c8") ring(size);
}

// The volume must be 0: nothing of the ring may overlap the clamp
module overlap(size) intersection() { union() { half(size); rotate([0,0,180]) half(size); } ring(size); }

if (part == "half_bar") half(bar);
if (part == "half_stem") half(stem);
if (part == "ring_bar") ring(bar);
if (part == "ring_stem") ring(stem);
if (part == "assembly_bar") assembly(bar);
if (part == "assembly_stem") assembly(stem);
if (part == "overlap_bar") overlap(bar);
if (part == "overlap_stem") overlap(stem);
