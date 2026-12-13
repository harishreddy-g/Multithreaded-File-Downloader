#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"
classes=$(mktemp -d)
find src -name '*.java' > "$classes/sources"
javac --release 17 -encoding UTF-8 -d "$classes" @"$classes/sources"
mkdir -p build
jar --create --file build/UniFetch.jar --main-class src.Main -C "$classes" src -C . web
exec java -jar build/UniFetch.jar --open
