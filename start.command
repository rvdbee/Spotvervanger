#!/bin/sh
# macOS: dubbelklikken in Finder start Spotvervanger in een Terminal-venster. Doet hetzelfde als ./start.sh.
exec /bin/sh "$(dirname "$0")/start.sh" "$@"
