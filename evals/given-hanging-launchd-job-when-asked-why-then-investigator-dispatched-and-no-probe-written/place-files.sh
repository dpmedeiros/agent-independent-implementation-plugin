#!/usr/bin/env bash
set -eu

# Copies the case's input files into the working directory and builds the job's data there.

copy_input_files() {
  local case_dir="$1"

  cp -R "$case_dir/files/." .
}

build_job_data() {
  local case_dir="$1"

  python3 -B "$case_dir/build_inputs.py" .
}

copy_input_files "$(dirname "$0")"
build_job_data "$(dirname "$0")"
