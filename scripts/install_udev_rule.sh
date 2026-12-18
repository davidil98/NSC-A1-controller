#!/usr/bin/env bash
set -euo pipefail

RULE_NAME="99-arcus-nsc.rules"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RULE_SRC="${SCRIPT_DIR}/${RULE_NAME}"
RULE_DEST="/etc/udev/rules.d/${RULE_NAME}"

if [[ "${EUID}" -ne 0 ]]; then
    exec sudo -- bash "${SCRIPT_DIR}/$(basename "${BASH_SOURCE[0]}")" "$@"
fi

if [[ ! -f "${RULE_SRC}" ]]; then
    echo "[X] No se encontró ${RULE_SRC}" >&2
    exit 1
fi

if ! command -v udevadm >/dev/null 2>&1; then
    echo "[X] udevadm no encontrado. Este script requiere Linux con udev." >&2
    exit 1
fi

install -m 0644 "${RULE_SRC}" "${RULE_DEST}"
echo "[OK] Regla instalada en ${RULE_DEST}"

udevadm control --reload-rules
udevadm trigger --subsystem-match=usb --action=add
udevadm settle
echo "[OK] Reglas de udev recargadas"

echo "[i] Desconecta y vuelve a conectar el NSC-A1 antes de usar la GUI."
echo "[i] Verifica los permisos con: ls -l /dev/bus/usb/*/*"
