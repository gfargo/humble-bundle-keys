#!/bin/sh
# Rebuild icon.png, icon-512.png, icon.icns and icon.ico from icon.svg.
# Needs rsvg-convert (brew install librsvg) and macOS iconutil.
set -eu
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

rsvg-convert -w 1024 -h 1024 icon.svg -o icon.png
rsvg-convert -w 512 -h 512 icon.svg -o icon-512.png

set_dir="$tmp/icon.iconset"
mkdir "$set_dir"
for size in 16 32 128 256 512; do
  rsvg-convert -w "$size" -h "$size" icon.svg -o "$set_dir/icon_${size}x${size}.png"
  double=$((size * 2))
  rsvg-convert -w "$double" -h "$double" icon.svg -o "$set_dir/icon_${size}x${size}@2x.png"
done
iconutil -c icns "$set_dir" -o icon.icns

# A Windows .ico holding PNG images (supported since Windows Vista).
for size in 16 24 32 48 64 128 256; do
  rsvg-convert -w "$size" -h "$size" icon.svg -o "$tmp/ico-$size.png"
done
python3 - "$tmp" <<'PY'
import struct, sys
from pathlib import Path
tmp = Path(sys.argv[1])
sizes = [16, 24, 32, 48, 64, 128, 256]
images = [(tmp / f"ico-{s}.png").read_bytes() for s in sizes]
offset = 6 + 16 * len(sizes)
out = struct.pack("<HHH", 0, 1, len(sizes))
for size, data in zip(sizes, images):
    out += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(data), offset)
    offset += len(data)
Path("icon.ico").write_bytes(out + b"".join(images))
PY
echo "Rebuilt icon.png, icon-512.png, icon.icns and icon.ico."
