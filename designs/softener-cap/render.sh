#!/bin/bash
# Render softener_cap.scad to STL plus preview PNGs.
#   bash render.sh [out_dir]      (PNGs go to out_dir, default ./renders)
set -euo pipefail
cd "$(dirname "$0")"
OUT="${1:-renders}"; mkdir -p "$OUT"
LOG=$(openscad -o softener_cap.stl softener_cap.scad 2>&1); echo "$LOG" | grep ECHO || true
TIP=$(echo "$LOG" | sed -n 's/.*Gauge tip (add a bag): \([0-9.]*\) mm.*/\1/p')
[ -n "$TIP" ] || { echo "Couldn't read the gauge tip depth from OpenSCAD's output" >&2; exit 1; }
TMP=$(mktemp -d); cp softener_cap.stl "$TMP/"
CAP='color([0.16,0.47,0.62]) rotate([180,0,0]) import("softener_cap.stl");'
TUBE_OD=$(grep -m1 '^tube_od' softener_cap.scad | sed 's/[^=]*= *\([0-9.]*\).*/\1/')
TUBE="color([0.93,0.93,0.9]) translate([0,0,-3-260]) difference(){cylinder(h=260,d=$TUBE_OD,\$fn=160);translate([0,0,-1])cylinder(h=262,d=$TUBE_OD-5,\$fn=160);}"
r() { # name eye-and-center scad [extra args]
  echo "$3" > "$TMP/$1.scad"
  openscad -o "$OUT/$1.png" --imgsize 1400,1400 --camera "$2" --colorscheme Tomorrow ${4:-} "$TMP/$1.scad" >/dev/null 2>&1
}
r installed "560,-350,40,0,0,-105"  "$CAP $TUBE"
r full      "240,-60,-58,40,0,-72"   "$CAP $TUBE"
r tip       "260,-60,-$(echo "$TIP - 38" | bc),40,0,-$(echo "$TIP - 22" | bc)" "$CAP $TUBE"
r cap       "380,-380,100,0,0,-105"  "$CAP"
r print     "480,-520,300,0,0,80"    "color([0.16,0.47,0.62]) import(\"softener_cap.stl\"); color([0.25,0.25,0.27]) translate([-128,-128,-1.5]) cube([256,256,1.5]);"
r section   "50,-95,-12,50,0,-12"    "intersection(){ union(){ $CAP $TUBE } translate([-200,0,-400]) cube([400,200,500]); }" "--render force"
rm -rf "$TMP"
ls -la "$OUT"
