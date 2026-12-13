#!/bin/bash
# The two release keys, kept on the maintainer's Mac only (never in the repository or CI).
#
#   release-keys.sh create    makes both; refuses to replace either
#   release-keys.sh show      prints the public update key and the app certificate's SHA-1
#   release-keys.sh unlock    unlocks the signing keychain before build-app.py --identity
#
# Folder: $SOLIDWORKS_RELEASE_KEYS, else ~/Library/Application Support/SOLIDWORKS ARM64 Release.
#   update-signing.key       Ed25519 key that signs update.json (update-tool.swift). The launcher installs
#                            only updates signed with a key listed in release.json at its build.
#   signing.keychain-db      the self-signed code-signing identity "SOLIDWORKS ARM64 Release", in a keychain
#                            of its own with an empty password. It is not added to the keychain search list
#                            and no trust setting is changed. macOS keeps the permissions it gave the app
#                            (Documents, Automation) across versions signed with the same certificate.
#   signing-certificate.pem  the public certificate, for reference.
# Back up the folder: without update-signing.key no launcher in use can be updated through itself.
set -euo pipefail

keys="${SOLIDWORKS_RELEASE_KEYS:-$HOME/Library/Application Support/SOLIDWORKS ARM64 Release}"
identity="SOLIDWORKS ARM64 Release"
keychain="$keys/signing.keychain-db"
here=$(cd "$(dirname "$0")" && pwd -P)

tool() {
    local bin="$keys/.update-tool"
    if [[ ! -x "$bin" || "$here/update-tool.swift" -nt "$bin" ]]; then
        xcrun --sdk macosx swiftc -O -swift-version 5 "$here/update-tool.swift" -o "$bin"
    fi
    "$bin" "$@"
}

case "${1:-}" in
create)
    test ! -e "$keys/update-signing.key" && test ! -e "$keychain" || { echo "$keys already has release keys" >&2; exit 1; }
    mkdir -p "$keys"
    chmod 700 "$keys"
    tool keygen "$keys/update-signing.key" >/dev/null

    work=$(mktemp -d "$keys/.create.XXXXXX")
    trap 'rm -rf -- "$work"' EXIT
    cat > "$work/req.cnf" <<EOF
[req]
distinguished_name = dn
prompt = no
x509_extensions = ext
[dn]
CN = $identity
[ext]
basicConstraints = critical,CA:false
keyUsage = critical,digitalSignature
extendedKeyUsage = critical,codeSigning
subjectKeyIdentifier = hash
EOF
    /usr/bin/openssl req -x509 -newkey rsa:3072 -sha256 -nodes -days 10950 -config "$work/req.cnf" \
        -keyout "$work/key.pem" -out "$keys/signing-certificate.pem" 2>/dev/null
    # The PKCS#12 password only carries the key into the keychain and is thrown away with it.
    transfer=$(/usr/bin/openssl rand -hex 24)
    /usr/bin/openssl pkcs12 -export -inkey "$work/key.pem" -in "$keys/signing-certificate.pem" -name "$identity" \
        -out "$work/identity.p12" -passout "pass:$transfer"
    security create-keychain -p "" "$keychain"
    security set-keychain-settings "$keychain"
    security unlock-keychain -p "" "$keychain"
    security import "$work/identity.p12" -k "$keychain" -P "$transfer" -T /usr/bin/codesign >/dev/null
    security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "" "$keychain" >/dev/null
    chmod 600 "$keychain"
    "$0" show
    ;;
show)
    echo "update key: $(tool public "$keys/update-signing.key")"
    echo "app certificate SHA-1: $(/usr/bin/openssl x509 -in "$keys/signing-certificate.pem" -noout -fingerprint -sha1 | sed 's/.*=//; s/://g')"
    ;;
unlock)
    security unlock-keychain -p "" "$keychain"
    echo "$keychain"
    ;;
*)
    echo "usage: release-keys.sh create | show | unlock" >&2
    exit 2
    ;;
esac
