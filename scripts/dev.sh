#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export PRL_WORKSPACE="${PRL_WORKSPACE:-$HOME/Pictures/PhotoRecipeLab}"
export PYTHONPATH="$PWD/apps/engine${PYTHONPATH:+:$PYTHONPATH}"
exec python -m photorecipelab.launch
