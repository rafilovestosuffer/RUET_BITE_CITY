#!/bin/sh
# Installs the break-time rule into this clone: sh tools/git-hooks/install.sh
here="$(cd "$(dirname "$0")" && pwd)"
hooks="$(git rev-parse --git-path hooks)"
mkdir -p "$hooks"
for h in pre-commit pre-merge-commit pre-push; do
    cp "$here/no-break-commits.sh" "$hooks/$h"
    chmod +x "$hooks/$h"
    echo "installed $hooks/$h"
done
