#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
sdk="${ANDROID_HOME:-$HOME/Library/Android/sdk}"
bt="$sdk/build-tools/36.0.0"
android="$sdk/platforms/android-35/android.jar"
cache="$HOME/.gradle/caches/modules-2/files-2.1"
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
jars=("$cache"/com.squareup.okhttp3/okhttp/4.12.0/*/okhttp-4.12.0.jar "$cache"/com.squareup.okio/okio-jvm/3.8.0/*/okio-jvm-3.8.0.jar "$cache"/org.jetbrains.kotlin/kotlin-stdlib/1.9.24/*/kotlin-stdlib-1.9.24.jar)
mkdir -p "$out/bin" "$out/dex" build
cp=$(IFS=:;echo "${jars[*]}")
javac -encoding UTF-8 --release 11 -cp "$android:$cp" -d "$out/bin" src/org/edgetec/voice/*.java
"$bt/aapt2" link -I "$android" --manifest AndroidManifest.xml -o "$out/base.apk"
"$bt/d8" --min-api 28 --lib "$android" --output "$out/dex" "$out/bin"/org/edgetec/voice/*.class "${jars[@]}"
(cd "$out/dex"; zip -q "$out/base.apk" classes*.dex)
"$bt/zipalign" -f -p 4 "$out/base.apk" "$out/aligned.apk"
"$bt/apksigner" sign --ks "$HOME/.android/debug.keystore" --ks-pass pass:android --out build/EdgeVoice.apk "$out/aligned.apk"
"$bt/apksigner" verify build/EdgeVoice.apk
