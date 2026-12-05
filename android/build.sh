#!/usr/bin/env bash
# Собирает и подписывает android/dist/Kotopad.apk. Нужны python3 и JDK (jarsigner, keytool).
#
#   KEYSTORE=path/to/kotopad.keystore KEYSTORE_PASS=... KEY_ALIAS=kotopad ./android/build.sh
#
# Без KEYSTORE создаётся временный ключ: такой APK не встанет поверх версии, подписанной другим ключом.
# APK_VERSION_NAME / APK_VERSION_CODE задают версию (по умолчанию 1.1 / 2).
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
dist="$here/dist"
mkdir -p "$dist"

python3 "$here/build_apk.py"

KEY_ALIAS=${KEY_ALIAS:-kotopad}
if [ -z "${KEYSTORE:-}" ]; then
  echo "KEYSTORE не задан — подписываю временным ключом (только для проверки)" >&2
  KEYSTORE="$dist/temp.keystore"
  KEYSTORE_PASS=temp-pass-123
  rm -f "$KEYSTORE"
  keytool -genkeypair -keystore "$KEYSTORE" -storepass "$KEYSTORE_PASS" -keypass "$KEYSTORE_PASS" \
    -alias "$KEY_ALIAS" -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=Kotopad Test" >/dev/null 2>&1
fi
: "${KEYSTORE_PASS:?KEYSTORE_PASS не задан}"

cp "$dist/kotopad-unsigned.apk" "$dist/Kotopad.apk"
jarsigner -keystore "$KEYSTORE" -storepass "$KEYSTORE_PASS" -keypass "$KEYSTORE_PASS" \
  -sigalg SHA256withRSA -digestalg SHA-256 "$dist/Kotopad.apk" "$KEY_ALIAS" >/dev/null
jarsigner -verify "$dist/Kotopad.apk" | grep -q "jar verified" || { echo "подпись не прошла проверку" >&2; exit 1; }
rm -f "$dist/kotopad-unsigned.apk"
echo "готово: $dist/Kotopad.apk"
