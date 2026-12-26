#!/bin/bash
# Create a stable, self-signed code-signing identity for local builds.
#
# Why: an ad-hoc signed bundle has a *different* signature on every rebuild, and
# macOS ties both the Keychain ACL and the TCC grant ("record system audio") to
# the signature. Every rebuild therefore revoked the audio permission and raised
# a system prompt. A stable identity keeps the designated requirement constant,
# so the grants survive rebuilds.
#
# The identity lives in its own keychain with a generated password, so nothing
# touches the login keychain and no interactive password is needed.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SIGN_DIR="${HOME}/Library/Application Support/LiveInterpreter/dev-signing"
KEYCHAIN="${SIGN_DIR}/build.keychain-db"
PASSWORD_FILE="${SIGN_DIR}/keychain-password"
IDENTITY="Live Interpreter Dev"

mkdir -p "$SIGN_DIR"
chmod 700 "$SIGN_DIR"

if [ ! -f "$PASSWORD_FILE" ]; then
  # 32 random bytes, base64'd: the keychain password only guards a throwaway
  # development key and is stored next to nobody else's secrets.
  openssl rand -base64 32 > "$PASSWORD_FILE"
  chmod 600 "$PASSWORD_FILE"
fi
PASSWORD="$(cat "$PASSWORD_FILE")"

if [ -f "$KEYCHAIN" ] && security find-identity -v -p codesigning "$KEYCHAIN" 2>/dev/null | grep -q "$IDENTITY"; then

echo "$KEYCHAIN"
  exit 0
fi

# A self-signed certificate is only usable for codesign once it is trusted.
# User-level trust needs no admin rights (unlike system trust).
trust_dev_certificate() {
  local source_keychain="$1"
  local pem
  pem="$(mktemp)"
  security find-certificate -a -c "$IDENTITY" -p "$source_keychain" > "$pem" 2>/dev/null || return 0
  [ -s "$pem" ] || return 0
  security add-trusted-cert -r trustRoot -p codeSign \
    -k "$HOME/Library/Keychains/login.keychain-db" "$pem" >/dev/null 2>&1 || true
  rm -f "$pem"
}

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

openssl req -x509 -newkey rsa:2048 -sha256 -days 3650 -nodes \
  -keyout "$WORK/key.pem" -out "$WORK/cert.pem" \
  -subj "/CN=${IDENTITY}/O=Live Interpreter/C=CN" \
  -addext "keyUsage=critical,digitalSignature" \
  -addext "extendedKeyUsage=critical,codeSigning" \
  -addext "basicConstraints=critical,CA:false" >/dev/null 2>&1

# macOS's importer only understands the legacy PKCS#12 ciphers; OpenSSL 3
# defaults to AES-256/PBES2 and fails with "MAC verification failed".
# A real password: `security import` with an empty one fails on this platform
# ("MAC verification failed"), regardless of the cipher choice.
P12_PASSWORD="${PASSWORD:0:16}"
openssl pkcs12 -export -out "$WORK/id.p12" \
  -inkey "$WORK/key.pem" -in "$WORK/cert.pem" -passout "pass:${P12_PASSWORD}" \
  -certpbe PBE-SHA1-3DES -keypbe PBE-SHA1-3DES -macalg sha1 >/dev/null 2>&1

security create-keychain -p "$PASSWORD" "$KEYCHAIN" 2>/dev/null || true
security set-keychain-settings -lut 21600 "$KEYCHAIN"
security unlock-keychain -p "$PASSWORD" "$KEYCHAIN"
security import "$WORK/id.p12" -k "$KEYCHAIN" -P "$P12_PASSWORD" \
  -T /usr/bin/codesign -T /usr/bin/security >/dev/null
# Allow codesign to use the key without an approval dialog. This needs the
# keychain's own password, which we generated above -- not the login password.
security set-key-partition-list -S apple-tool:,apple:,codesign: \
  -s -k "$PASSWORD" "$KEYCHAIN" >/dev/null 2>&1 || true

trust_dev_certificate "$KEYCHAIN"

echo "$KEYCHAIN"