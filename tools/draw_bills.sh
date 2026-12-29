#!/bin/sh
# Draws the six bills in tools/bills.html as pictures for the readers and the page.
cd "$(dirname "$0")/.." || exit 1
for name in paper internet directory rent printing water; do
  google-chrome --headless=new --disable-gpu --hide-scrollbars --force-device-scale-factor=1.25 --window-size=640,800 \
    --user-data-dir="${TMPDIR:-/tmp}/impostor-bills" --screenshot="$PWD/web/bills/$name.png" "file://$PWD/tools/bills.html#$name" 2>/dev/null
done
ls -l web/bills
