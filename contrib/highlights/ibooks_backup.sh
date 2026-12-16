#!/bin/bash
# Apple Books backup. Only READS the originals; writes only into $BOOKS_BACKUP_DIR/<date>[-N]/
# (default ~/Documents/book-backups).
# Run in Terminal.app (not inside Claude) after quitting Books:
#   bash contrib/highlights/ibooks_backup.sh
set -u
SRC="$HOME/Library/Containers/com.apple.iBooksX/Data/Documents"
STORE="$HOME/Library/Containers/com.apple.BKAgentService/Data/Documents/iBooks/Books"
BASE="${BOOKS_BACKUP_DIR:-$HOME/Documents/book-backups}"
DAY=$(date +%Y-%m-%d)

if pgrep -x Books >/dev/null; then
  echo "STOP: Books is still running. Quit it (Cmd-Q) and run this again."
  exit 1
fi
if ! ls "$SRC" >/dev/null 2>&1; then
  echo "STOP: Terminal can't read $SRC."
  echo "Click Allow if macOS asks, or add Terminal under System Settings > Privacy & Security > Full Disk Access, then run again."
  exit 1
fi

# Never overwrite an earlier backup: a second run today goes to <date>-2, then -3, ...
DEST="$BASE/$DAY"; n=2
while [ -e "$DEST" ]; do DEST="$BASE/$DAY-$n"; n=$((n+1)); done
mkdir -p "$DEST/AEAnnotation" "$DEST/BKLibrary" "$DEST/books" || exit 1

# 1. Record what is actually at the expected paths (path verification).
{
  echo "# Path check, $(date '+%Y-%m-%d %H:%M:%S %Z')"
  for d in "$SRC" "$SRC/AEAnnotation" "$SRC/BKLibrary" "$STORE"; do
    echo; echo "== $d"; ls -la "$d" 2>&1
  done
} > "$DEST/paths.txt"

# 2. Copy the two databases plus any -wal / -shm files, with checksums of original and copy.
copied=0; bad=0
printf "file\tbytes\tmodified\tsha256_original\tsha256_copy\tmatch\n" > "$DEST/manifest.tsv"
for sub in AEAnnotation BKLibrary; do
  for f in "$SRC/$sub/$sub"*.sqlite*; do
    [ -f "$f" ] || continue
    if ! cp -p "$f" "$DEST/$sub/"; then echo "COPY FAILED: $f"; bad=$((bad+1)); continue; fi
    c="$DEST/$sub/$(basename "$f")"
    h1=$(shasum -a 256 "$f" | cut -d' ' -f1); h2=$(shasum -a 256 "$c" | cut -d' ' -f1)
    m=yes; [ "$h1" = "$h2" ] || { m=NO; bad=$((bad+1)); }
    printf "%s\t%s\t%s\t%s\t%s\t%s\n" "$sub/$(basename "$f")" "$(stat -f %z "$f")" \
      "$(stat -f '%Sm' -t '%Y-%m-%d %H:%M:%S' "$f")" "$h1" "$h2" "$m" >> "$DEST/manifest.tsv"
    copied=$((copied+1))
  done
done
chmod a-w "$DEST"/AEAnnotation/* "$DEST"/BKLibrary/* 2>/dev/null   # make the copies read-only

# 3. Store-purchased books: list what is on disk (names and sizes only), copy Books.plist if present,
#    and copy the container / package / table-of-contents files of ONE book to test readability.
sample=""
if ls "$STORE" >/dev/null 2>&1; then
  ( cd "$STORE" && for b in *; do
      [ -e "$b" ] || continue
      if [ -d "$b" ]; then printf "dir\t%s\t%s\n" "$(du -sk "$b" | cut -f1)" "$b"
      else printf "file\t%s\t%s\n" "$(( $(stat -f %z "$b") / 1024 ))" "$b"; fi
    done ) > "$DEST/books/store-books-listing.tsv"
  [ -f "$STORE/Books.plist" ] && cp -p "$STORE/Books.plist" "$DEST/books/"
  sample=$(cd "$STORE" && ls -d *.epub 2>/dev/null | head -1)
  if [ -n "$sample" ]; then
    mkdir -p "$DEST/books/sample/$sample"
    ( cd "$STORE/$sample" && find . -type f | sort > "$DEST/books/sample-file-list.txt"
      find . -maxdepth 4 -type f \( -path './META-INF/*' -o -name '*.opf' -o -name '*.ncx' \
        -o -iname '*nav*.xhtml' -o -iname 'toc*.xhtml' -o -iname 'toc*.html' -o -name 'iTunesMetadata*.plist' \) \
        | cpio -pdm "$DEST/books/sample/$sample" 2>/dev/null )
  fi
else
  echo "could not read $STORE" > "$DEST/books/store-books-listing.tsv"
fi

cat > "$DEST/README.txt" <<EOF
Apple Books backup made $(date '+%Y-%m-%d %H:%M:%S %Z') by ibooks_backup.sh.
Originals: $SRC/{AEAnnotation,BKLibrary}. Copies are read-only; checksums in manifest.tsv.
Do not open these copies directly with sqlite (opening can write -shm/-wal files). Query a separate working copy.
EOF

echo
echo "Backup folder: $DEST"
echo "Database files copied: $copied    checksum mismatches or failures: $bad"
column -t -s $'\t' "$DEST/manifest.tsv" | cut -c1-120
[ "$copied" -eq 0 ] && echo "WARNING: no database files found at the expected paths. See paths.txt."
echo "Store-book entries listed: $(grep -c . "$DEST/books/store-books-listing.tsv")"
[ -n "$sample" ] && echo "Sample book for the readability check: $sample"
echo "Done. Nothing was changed in the Books folders."
