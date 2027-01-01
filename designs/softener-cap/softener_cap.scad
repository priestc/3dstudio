// Cap for the water softener's brine well (the vertical float tube), with a
// gauge strip hanging down the outside of the tube. A FULL line marks the
// highest the salt should go; the strip's tip is one 40 lb bag below that.
// Open the tank: if the tip is showing above the salt, add a bag, and the
// salt comes back up to about FULL.
//
// All sizes in mm. Set the values in the first block; levels are measured
// DOWN from the top edge of the tube.
//
// Print upside down (top of the cap on the bed, gauge pointing up): no
// supports needed. PETG is a good choice (brine-proof, a bit flexible for the
// friction fit). To make the lines stand out, pause for a filament change at
// the layer heights echoed in the console when it renders.
//
// Render:  openscad -o softener_cap.stl softener_cap.scad

// ── Measure these ─────────────────────────────────────────────────────────
tube_od           = 101.6;  // outside diameter of the brine well tube (4" = 101.6)
full_below_top    = 75;     // FULL salt level, distance down from the tube's top edge
bag_inches        = 5;      // how far one 40 lb bag raises the salt, in inches.
                            // Measure the level just before and after a bag
                            // (the Salt page works it out) and put it here.
skirt_depth       = 12;     // how far the cap slides down over the tube; keep it
                            // above the brine line hole and the screw boss

// ── Fit and shape ─────────────────────────────────────────────────────────
fit_clearance = 0.4;   // radial gap between skirt and tube; raise if too tight
top_thick     = 3;
skirt_wall    = 2.4;
gauge_width   = 24;    // across the strip (it's curved to follow the tube)
gauge_thick   = 3;
line_width    = 1.6;   // groove marking each level
line_depth    = 1.0;
text_size     = 5.5;
text_depth    = 0.8;
// Optional slot in the skirt, e.g. if the cap has to pass the brine line.
// Angle is measured from the gauge (0 = centred on the gauge).
notch_width   = 0;     // 0 = no notch
notch_angle   = 120;

$fn = 180;

skirt_ir  = tube_od / 2 + fit_clearance;
skirt_or  = skirt_ir + skirt_wall;
gauge_ir  = skirt_or - 0.01;                // flush with the skirt's outside
gauge_or  = gauge_ir + gauge_thick;
tip_below_top = full_below_top + bag_inches * 25.4;
gauge_len = tip_below_top;                  // the strip's tip is the add-a-bag mark
gauge_deg = gauge_width / gauge_ir * 180 / PI;

assert(full_below_top > skirt_depth + text_size + 4, "FULL level must be below the skirt");
assert(bag_inches > 1, "bag_inches must be more than 1");

echo(str("Gauge tip (add a bag): ", tip_below_top, " mm = ", tip_below_top / 25.4, " in below the tube top"));
echo(str("Total height (print height): ", top_thick + gauge_len, " mm"));
echo(str("Colour-change layer (printed upside down): FULL at ",
         top_thick + full_below_top - line_width / 2, " mm"));

// Ring segment centred on +X, from z0 down to z0 - h
module arc_segment(r_in, r_out, deg, z0, h) {
    translate([0, 0, z0 - h])
        rotate([0, 0, -deg / 2])
            rotate_extrude(angle = deg) translate([r_in, 0]) square([r_out - r_in, h]);
}

// Text cut into the gauge's outer face, centred at depth z (below tube top);
// vertical = running down the strip, read from above
module label(s, z, vertical = false) {
    translate([gauge_or - text_depth - 0.6, 0, z])
        rotate([90, 0, 90])
            linear_extrude(5)
                rotate([0, 0, vertical ? -90 : 0])
                    text(s, size = text_size, font = "Liberation Sans:style=Bold",
                         halign = "center", valign = "center");
}

module level_mark(s, below_top) {
    z = -below_top;
    // groove all the way across the strip
    arc_segment(gauge_or - line_depth, gauge_or + 1, gauge_deg + 2, z + line_width / 2, line_width);
    // label just above the line
    label(s, z + line_width / 2 + 2 + text_size / 2);
}

module cap() {
    // Top disc with a chamfered edge; the tube's top edge sits at z = 0
    translate([0, 0, 0])
        cylinder(h = top_thick - 1, r = gauge_or);
    translate([0, 0, top_thick - 1])
        cylinder(h = 1, r1 = gauge_or, r2 = gauge_or - 1);
    // Skirt over the tube
    difference() {
        translate([0, 0, -skirt_depth]) cylinder(h = skirt_depth + 0.01, r = skirt_or);
        translate([0, 0, -skirt_depth - 1]) cylinder(h = skirt_depth + 1.01, r = skirt_ir);
        // lead-in chamfer so it starts onto the tube easily
        translate([0, 0, -skirt_depth - 0.01]) cylinder(h = 1.2, r1 = skirt_ir + 1, r2 = skirt_ir);
        if (notch_width > 0)
            rotate([0, 0, notch_angle])
                translate([skirt_ir - 1, -notch_width / 2, -skirt_depth - 1])
                    cube([skirt_wall + 2, notch_width, skirt_depth + 1]);
    }
}

module gauge() {
    difference() {
        union() {
            arc_segment(gauge_ir, gauge_or, gauge_deg, 0.01, gauge_len);
            // fillet-ish web joining the strip to the skirt
            arc_segment(skirt_ir + 0.5, gauge_ir + 0.5, gauge_deg, -skirt_depth + 0.01, 6);
        }
        level_mark("FULL", full_below_top);
        // "ADD BAG" running down the strip, ending just above the tip
        add_len = 7 * text_size * 0.72;
        label("ADD BAG", -tip_below_top + 5 + add_len / 2, vertical = true);
    }
}

// Model is built right side up; flip it for printing.
rotate([180, 0, 0]) translate([0, 0, -top_thick]) {
    cap();
    gauge();
}
