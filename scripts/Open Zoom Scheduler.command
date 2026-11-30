#!/bin/bash
# Double-click in Finder. The working directory becomes this repo so
# ./config.yaml is the file the window edits.
cd "$(dirname "$0")/.." || exit 1
export PATH="${HOME}/.local/bin:/opt/homebrew/bin:/usr/local/bin:${PATH}"
exec uv run --extra gui zoom-scheduler-gui
