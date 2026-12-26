#!/usr/bin/env bash
set -eu
printf '%s\n' 'class Foo { private int readCount(long value) { return (int)value; } }' > Foo.java
javac -d . Foo.java
