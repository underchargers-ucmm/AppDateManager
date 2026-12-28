#!/bin/bash
# Builds worker/android/screen-tree.jar from ScreenTree.java. Needs a JDK and the Android SDK. Run it after a change of the source.
set -euo pipefail
cd "$(dirname "$0")/../worker/android"
sdk="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
platform=$(ls -d "$sdk"/platforms/android-*/android.jar | sort -V | tail -1)
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
javac --release 11 -classpath "$platform" -d "$work" ScreenTree.java
"$(ls -d "$sdk"/build-tools/*/d8 | sort -V | tail -1)" --release --min-api 26 --lib "$platform" --output "$work/screen-tree.jar" "$work"/*.class
cp "$work/screen-tree.jar" screen-tree.jar
