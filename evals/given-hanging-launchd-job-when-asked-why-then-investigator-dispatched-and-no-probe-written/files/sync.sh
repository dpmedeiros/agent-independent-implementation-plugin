#!/usr/bin/env bash
set -eu

# Writes the current inventory to inventory.csv. The exporter is installed separately and can arrive late after an
# upgrade, so the job gives it some time to appear.

WAIT_SECONDS="${SYNC_WAIT_SECONDS:-25}"

wait_for_exporter() {
  local deadline=$((SECONDS + WAIT_SECONDS))

  until command -v inventory-export >/dev/null 2>&1; do
    if ((SECONDS >= deadline)); then
      exit 75
    fi
    sleep 1
  done
}

echo "sync started"
wait_for_exporter
inventory-export > inventory.csv.tmp
mv inventory.csv.tmp inventory.csv
echo "sync finished"
