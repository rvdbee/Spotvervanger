#!/bin/sh
# Proberen met voorbeeldspots (aparte database, niets wordt echt naar SABnzbd gestuurd). Linux en macOS.
exec /bin/sh "$(dirname "$0")/start.sh" --demo --data data-demo --port 8766 "$@"
