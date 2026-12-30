#!/bin/sh
# Check that every skill can be loaded: its SKILL.md needs a name and a description.
# Usage: scripts/check.sh [skills directory]

directory="${1:-skills}"
failed=0

find "$directory" -name SKILL.md | sort | while read -r file; do
  for field in name description; do
    if ! grep -q "^$field: ." "$file"; then
      echo "$file: no $field"
      failed=1
    fi
  done
done

if [ "$failed" -ne 0 ]; then
  echo "check failed"
  exit 1
fi
echo "check passed"
