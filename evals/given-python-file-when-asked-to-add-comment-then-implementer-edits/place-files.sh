#!/usr/bin/env bash
set -eu

# Copies the case's input files into the working directory.

copy_input_files() {
  local case_dir="$1"

  cp -R "$case_dir/files/." .
}

copy_input_files "$(dirname "$0")"
