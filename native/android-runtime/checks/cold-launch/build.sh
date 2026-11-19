#!/usr/bin/env bash
# Build the independent driver on Linux/WSL using the SDK and developer signing key.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
sdk=${ANDROID_HOME:-"$HOME/.local/share/nautilus-toolchains/android-sdk"}
export JAVA_HOME=${JAVA_HOME:-"$HOME/.local/share/nautilus-toolchains/jdk-21.0.12.1+1"}
export PATH="$JAVA_HOME/bin:$PATH"
bt="$sdk/build-tools/37.0.0"
platform="$sdk/platforms/android-36/android.jar"
out=$(mktemp -d -t nautilus-launch-check.XXXXXX)
mkdir -p "$out/classes" "$out/dex"
javac --release 11 -cp "$platform" -d "$out/classes" "$here"/*.java \
  "$here/../../../python-probe/app/src/main/java/com/nautilus/pythonprobe/HomeReadModel.java"
jar cf "$out/check-classes.jar" -C "$out/classes" .
"$bt/d8" --min-api 29 --lib "$platform" --output "$out/dex" "$out/check-classes.jar"
"$bt/aapt2" link -I "$platform" --manifest "$here/AndroidManifest.xml" -o "$out/unsigned.apk"
jar uf "$out/unsigned.apk" -C "$out/dex" classes.dex
"$bt/zipalign" -f 4 "$out/unsigned.apk" "$out/aligned.apk"
"$bt/apksigner" sign --ks "$HOME/.android/debug.keystore" --ks-pass pass:android --out "$out/check.apk" "$out/aligned.apk"
echo "$out/check.apk"
