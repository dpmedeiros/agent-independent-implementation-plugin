#!/usr/bin/env bash
set -eu

# Combines the store deliveries in incoming/ into inventory.csv. The stores upload during the night, so the job waits
# until the whole delivery has arrived.

WAIT_SECONDS="${SYNC_WAIT_SECONDS:-25}"

checksums_match() {
  local crc size name

  while read -r crc size name; do
    [ "$(cksum < "incoming/$name")" = "$crc $size" ] || return 1
  done < incoming/manifest.txt
}

batches_present() {
  local store first last number

  while read -r store first last; do
    for ((number = first; number <= last; number++)); do
      [ -f "incoming/$store-$number.csv" ] || return 1
    done
  done < deliveries.txt
}

rows_complete() {
  awk -F, '
    FNR == 1 { rows = 0 }
    /^#rows/ { if ($2 != rows) bad = 1; next }
    { rows++ }
    END { exit bad }
  ' incoming/*.csv
}

skus_known() {
  awk -F, 'NR == FNR { known[$1] = 1; next } !/^#/ && !($2 in known) { bad = 1 } END { exit bad }' \
    catalog.csv incoming/*.csv
}

delivery_ready() {
  batches_present && rows_complete && skus_known && checksums_match
}

wait_for_delivery() {
  local deadline=$((SECONDS + WAIT_SECONDS))

  until delivery_ready 2>/dev/null; do
    if ((SECONDS >= deadline)); then
      exit 75
    fi
    sleep 1
  done
}

write_inventory() {
  awk -F, '!/^#/ { total[$2] += $3 } END { for (sku in total) print sku "," total[sku] }' incoming/*.csv \
    | sort > inventory.csv.tmp
  mv inventory.csv.tmp inventory.csv
}

cd "$(dirname "$0")"
echo "sync started"
wait_for_delivery
write_inventory
echo "sync finished"
