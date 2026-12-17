#!/bin/sh
# Stops and removes the Command Center's four services for this user (web, worker, tick, ui). Safe to run again. It does not touch ~/cc-live,
# ~/cc-releases or the data folder.
set -eu
agents="$HOME/Library/LaunchAgents"
domain="gui/$(id -u)"
for name in web worker tick ui; do
  label="ai.missiondeck.$name"
  launchctl bootout "$domain/$label" 2>/dev/null || true
  rm -f "$agents/$label.plist"
  echo "$label: removed"
done
