#!/usr/bin/env bash
# Count findings by severity from findings.csv: the cut | sort | uniq idea.
# Usage: scripts/summary.sh [findings.csv]
set -euo pipefail

file="${1:-findings.csv}"
[ -f "$file" ] || { echo "error: $file not found" >&2; exit 1; }

# Severity is column 3. Columns 1-3 never contain commas (only the free-text
# reason, column 4, can), so a plain comma split is safe here.
tail -n +2 "$file" | cut -d, -f3 | sort | uniq -c | sort -rn

total=$(tail -n +2 "$file" | wc -l | tr -d ' ')
count() { tail -n +2 "$file" | cut -d, -f3 | grep -cx "$1" || true; }
echo "---"
echo "$total findings: $(count High) High, $(count Medium) Medium, $(count Low) Low"
