#!/bin/sh
# Cron usage (no chmod needed):  0 9 * * 1 /bin/sh /full/path/to/scripts/scheduled_run.sh
# Run from anywhere: moves to the repo root, then runs the scheduled run with the project venv.
cd "$(dirname "$0")/.." || exit 1
exec .venv/bin/python -m scheduled_run "$@"
