// Test clamp for the custom_ebike phone mount: one PETG clamp with two sizes of TPU ring.
// The same clamp goes on the handlebar and on the stem; only the ring differs.
// Everything prints standing on end, with the bar's axis vertical, so that clamping doesn't pull the layers apart.
part = "assembly";   // half, ring_bar, ring_stem, assembly, section
$fn = 180;

bar_d = 32;          // measured, widest part of the handlebar (nominally 31.8)
stem_d = 33;         // measured

bore = 37;           // inside of the clamp, outside of every ring
width = 16;          // along the bar
wall = 5;
gap = 2;             // between the halves before tightening; this is how far the rings can be squeezed
ear = 6;             // thickness of each ear: an M6 x 25 flange bolt with two washers and a flange nut fits
bolt_x = 30;         // the bolt's 14 mm flange clears the round part
bolt_d = 6.5;
ear_x = bolt_x + 7.5;
ridge = 1;           // 45 degree ridge around the ring that keeps it from sliding out
slit = 1.5;          // the ring opens here to go over the bar

module groove(r, h) // a 45 degree V ridge of height h on radius r, halfway up
  translate([0, 0, width/2]) { translate([0,0,-h]) cylinder(h=h, r1=r, r2=r+h); cylinder(h=h, r1=r+h, r2=r); }

module half() difference() {
  union() {
    cylinder(h=width, d=bore + 2*wall);
    for (s=[-1,1]) translate([s*(ear_x)/2 - (ear_x)/2, 0, 0]) cube([ear_x, gap/2+ear, width]);
  }
  translate([0,0,-1]) cylinder(h=width+2, d=bore);
  groove(bore/2 - 0.01, ridge + 0.2);
  translate([-50, -100 + gap/2, -1]) cube([100, 100, width+2]);
  for (s=[-1,1]) translate([s*bolt_x, -1, width/2]) rotate([-90,0,0]) cylinder(h=20, d=bolt_d, $fn=48);
}

module ring(id) difference() {
  union() { cylinder(h=width, d=bore); groove(bore/2 - 0.01, ridge); }
  translate([0,0,-1]) cylinder(h=width+2, d=id);
  translate([0, -slit/2, -1]) cube([50, slit, width+2]);
}

module assembly() {
  color("#333") half();
  color("#555") rotate([0,0,180]) half();
  color("#4c8") ring(bar_d);
}

if (part == "half") half();
if (part == "ring_bar") ring(bar_d);
if (part == "ring_stem") ring(stem_d);
if (part == "assembly") assembly();
if (part == "section") difference() { assembly(); translate([-100,-100,-1]) cube([100,200,50]); }
// Must print 0 triangles: nothing of the ring may overlap the clamp
if (part == "overlap") intersection() { union() { half(); rotate([0,0,180]) half(); } ring(bar_d); }
