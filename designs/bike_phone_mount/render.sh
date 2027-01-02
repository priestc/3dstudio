#!/bin/bash
# Make the STL files from clamp_test.scad
set -euo pipefail
cd "$(dirname "$0")"
for p in half_bar half_stem ring_bar ring_stem; do openscad -q -D "part=\"$p\"" -o "stl/clamp_test_$p.stl" clamp_test.scad; done
