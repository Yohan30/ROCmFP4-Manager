#!/bin/bash
# Nettoyage des logs du ROCmFP4 Manager + journal systemd.
# Usage:
#   ./cleanup-logs.sh              # nettoyage standard
#   ./cleanup-logs.sh --loops      # + desactive les unites user dupliquees
#                                   #  (hermes-dashboard/openwebui version user
#                                   #   qui bouclent sur des ports tenus par les
#                                   #   unites systeme)
#   ./cleanup-logs.sh --install-timer  # installe un timer systemd user (quotidien)
#
set -u

LOG_DIR="$HOME/.cache/rocmfp4-manager/logs"
MAX_AGE_DAYS=7          # supprimer les .log non ouverts plus vieux que ca
MAX_SIZE_MB=100         # tronquer en place tout .log plus gros
JOURNAL_MAX="2G"

truncate_inplace() {
    # troncature en place : les moteurs ouvrent le log en append ; supprimer
    # le fichier ne libererait rien tant que le fd est ouvert. ": >" conserve
    # l'inode et libere l'espace immediatement.
    local f="$1"
    : > "$f" 2>/dev/null && echo "  tronque      $(basename "$f")"
}

echo "== Logs ROCmFP4 Manager ($LOG_DIR) =="
if [ -d "$LOG_DIR" ]; then
    for f in "$LOG_DIR"/*.log; do
        [ -e "$f" ] || continue
        size_kb=$(( $(stat -c %s "$f") / 1024 ))
        if fuser "$f" >/dev/null 2>&1; then
            # fichier ouvert par un moteur actif : troncature seulement si gros
            [ "$size_kb" -gt $(( MAX_SIZE_MB * 1024 )) ] && truncate_inplace "$f"
        else
            if find "$f" -mtime "+$MAX_AGE_DAYS" | grep -q .; then
                rm -f "$f" && echo "  supprime     $(basename "$f") (${MAX_AGE_DAYS}j+)"
            elif [ "$size_kb" -gt $(( MAX_SIZE_MB * 1024 )) ]; then
                truncate_inplace "$f"
            fi
        fi
    done
else
    echo "  (pas de dossier de logs)"
fi

echo "== Journal systemd (plafond $JOURNAL_MAX) =="
journalctl --vacuum-size="$JOURNAL_MAX" 2>/dev/null | tail -1
journalctl --disk-usage 2>/dev/null

case "${1:-}" in
    --loops)
        echo "== Unites user dupliquees (ports tenus par les unites systeme) =="
        # paires "unite-user:unite-systeme-qui-tient-le-port"
        for pair in "openwebui.service:open-webui.service" \
                    "hermes-dashboard.service:hermes-dashboard.service"; do
            u="${pair%%:*}"; sys="${pair##*:}"
            if systemctl --user --no-pager is-enabled "$u" >/dev/null 2>&1; then
                if systemctl --no-pager is-active "$sys" >/dev/null 2>&1; then
                    systemctl --user stop "$u" && systemctl --user disable "$u" \
                        && echo "  desactivee   $u (copie user ; $sys systeme reste active)"
                else
                    echo "  ignoree      $u ($sys systeme non active, on ne coupe pas)"
                fi
            fi
        done
        ;;
    --install-timer)
        UNIT_DIR="$HOME/.config/systemd/user"
        SCRIPT="$(cd "$(dirname "$0")" && pwd)/$(basename "$0")"
        cat > "$UNIT_DIR/cleanup-logs.service" <<EOF
[Unit]
Description=Nettoyage logs ROCmFP4 Manager + journal

[Service]
Type=oneshot
ExecStart=$SCRIPT
EOF
        cat > "$UNIT_DIR/cleanup-logs.timer" <<EOF
[Unit]
Description=Nettoyage quotidien des logs ROCmFP4

[Timer]
OnCalendar=*-*-* 04:30:00
Persistent=true

[Install]
WantedBy=timers.target
EOF
        systemctl --user daemon-reload
        systemctl --user enable --now cleanup-logs.timer
        echo "Timer installe (quotidien 04:30) : cleanup-logs.timer"
        ;;
esac

echo "Fait."
