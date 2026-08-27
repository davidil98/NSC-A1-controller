#!/usr/bin/env bash
# Fetch vendor binaries for the NSC-A1 driver.
#
# These are NOT needed to run the Linux driver — they are reference material
# for reverse-engineering and for Windows users. The repo is kept lean by
# listing them in .gitignore; this script brings them back if you need them.
#
# Usage:
#   ./scripts/fetch_vendor_files.sh              # download everything
#   ./scripts/fetch_vendor_files.sh --verify     # verify SHA256 only, no download
#   ./scripts/fetch_vendor_files.sh --clean      # remove everything fetched
#
# Requires: curl, sha256sum.

set -euo pipefail

DEST="$(cd "$(dirname "$0")/.." && pwd)/exe_files"
mkdir -p "$DEST"

# vendor URL → file
declare -A URLS=(
    ["Performax USB Setup 4.01.3.exe"]="https://www.newmarksystems.com/downloads/software/NSC-A/Performax%20USB%20Setup%204.01.3.exe"
    ["QuickMotion_NSC-A1_Setup_1.0.2.exe"]="https://www.newmarksystems.com/downloads/software/NSC-A/NSC-A1/QuickMotion_NSC-A1_Setup_1.0.2.exe"
    ["Sample-Source-Code.zip"]="https://www.newmarksystems.com/downloads/software/NSC-A/Sample-Source-Code.zip"
    ["NSC-A1.STEP"]="https://www.newmarksystems.com/downloads/CADfiles/Controllers/NSC-A1.zip"
)

# SHA256 — verifies the binaries match what was originally on the system.
declare -A SHA256=(
    ["Performax USB Setup 4.01.3.exe"]="e5cac36246e54581665ef945d0b88548cb545602f2db7230d42f2bf3ec867503"
    ["QuickMotion_NSC-A1_Setup_1.0.2.exe"]="93b1df2735696d8eed19d29b56cba9a484bb53c72e850004755a2f0195009422"
    ["NSC-A1.STEP"]="ab9a462660e063fa626bd27a77172468ba5bd63ae2fb27ac8235a87795135e9b"
)

action="fetch"
case "${1:-}" in
    --verify) action="verify" ;;
    --clean)  action="clean" ;;
    "")       action="fetch" ;;
    *)        echo "Unknown option: $1" >&2; exit 1 ;;
esac

fetch_one() {
    local name="$1"
    local url="$2"
    local expected="$3"
    local out="$DEST/$name"

    if [[ -f "$out" ]]; then
        local actual
        actual=$(sha256sum "$out" | awk '{print $1}')
        if [[ "$actual" == "$expected" ]]; then
            echo "[OK] $name ya presente y verificado"
            return 0
        else
            echo "[!] $name presente pero SHA256 no coincide (esperado $expected)"
            echo "    Obtenido:  $actual"
            return 1
        fi
    fi

    echo "[..] Descargando $name"
    curl --fail --location --silent --show-error -o "$out" "$url"
    local actual
    actual=$(sha256sum "$out" | awk '{print $1}')
    if [[ "$actual" != "$expected" ]]; then
        echo "[X] SHA256 no coincide para $name" >&2
        echo "    Esperado: $expected" >&2
        echo "    Obtenido: $actual" >&2
        return 1
    fi
    echo "[OK] $name descargado y verificado"
}

verify_all() {
    local ok=1
    for n in "${!URLS[@]}"; do
        local f="$DEST/$n"
        if [[ ! -f "$f" ]]; then
            echo "[?] $n ausente"
            ok=0
            continue
        fi
        if [[ -z "${SHA256[$n]:-}" ]]; then
            echo "[?] $n sin hash para verificar"
            continue
        fi
        local actual
        actual=$(sha256sum "$f" | awk '{print $1}')
        if [[ "$actual" == "${SHA256[$n]}" ]]; then
            echo "[OK] $n"
        else
            echo "[X] $n: SHA256 no coincide"
            ok=0
        fi
    done
    return $((1 - ok))
}

clean_all() {
    for n in "${!URLS[@]}"; do
        local f="$DEST/$n"
        if [[ -f "$f" ]]; then
            rm -v "$f"
        fi
    done
    # The Sample-Source-Code tree is also recreated by this script; nuke it.
    if [[ -d "$DEST/Sample-Source-Code" ]]; then
        rm -rfv "$DEST/Sample-Source-Code"
    fi
}

case "$action" in
    fetch)
        for n in "${!URLS[@]}"; do
            fetch_one "$n" "${URLS[$n]}" "${SHA256[$n]:-}"
        done
        # Extract Sample-Source-Code.zip if present (or just downloaded).
        if [[ -f "$DEST/Sample-Source-Code.zip" ]]; then
            echo "[..] Extrayendo Sample-Source-Code.zip"
            unzip -uq "$DEST/Sample-Source-Code.zip" -d "$DEST"
            echo "[OK] Sample-Source-Code extraído"
        fi
        # Extract NSC-A1.zip → renames to NSC-A1.STEP.
        if [[ -f "$DEST/NSC-A1.zip" ]]; then
            echo "[..] Extrayendo NSC-A1.zip"
            tmp=$(mktemp -d)
            unzip -uq "$DEST/NSC-A1.zip" -d "$tmp"
            # Newmark zips put the STEP at the root or one level down.
            step=$(find "$tmp" -maxdepth 2 -iname "*.STEP" -print -quit || true)
            if [[ -n "$step" ]]; then
                mv -v "$step" "$DEST/NSC-A1.STEP"
            else
                echo "[X] NSC-A1.zip no contiene un .STEP" >&2
            fi
            rm -rf "$tmp"
        fi
        ;;
    verify) verify_all ;;
    clean)  clean_all ;;
esac