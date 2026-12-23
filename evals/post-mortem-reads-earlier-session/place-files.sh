#!/usr/bin/env bash
set -eu

# Builds the same repository as the analyst dispatch case, from that case's files.

exec "$(dirname "$0")/../post-mortem-dispatches-analyst/place-files.sh"
