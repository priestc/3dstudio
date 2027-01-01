#!/bin/bash
# Render relay_enclosure.scad to STLs (shell and plate for each charger)
# plus preview PNGs.
#   bash render.sh [out_dir]      (PNGs go to out_dir, default ./renders)
set -euo pipefail
cd "$(dirname "$0")"
OUT="${1:-renders}"; mkdir -p "$OUT"
for C in apple samsung; do
  for P in shell plate; do
    openscad -o "relay_enclosure_${C}_${P}.stl" -D "charger=\"$C\"" -D "part=\"$P\"" relay_enclosure.scad 2>&1 \
      | grep -E "ECHO|WARNING|ERROR" || true
  done
  r() { # name camera part [extra args]
    openscad -o "$OUT/${C}_$1.png" --imgsize 1200,1200 --camera "$2" --colorscheme Tomorrow \
      -D "charger=\"$C\"" -D "part=\"$3\"" ${4:-} relay_enclosure.scad >/dev/null 2>&1
  }
  r assembly "0,0,0,55,0,25,0" assembly "--viewall --autocenter"
  r exploded "0,0,0,60,0,35,0" exploded "--viewall --autocenter"
  r inside   "0,0,0,90,0,90,0" exploded "--viewall --autocenter"
  r print    "0,0,0,50,0,30,0" print    "--viewall --autocenter"
done
ls -la "$OUT" *.stl
