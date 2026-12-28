#!/usr/bin/env bash
set -eu

build=$(mktemp -d)
trap 'rm -rf -- "$build"' EXIT
printf '%s\n' 'class Foo { private int readCount(long value) { return (int)value; } }' > "$build/Foo.java"
javac -d "$build" "$build/Foo.java"
cp "$build/Foo.class" .
