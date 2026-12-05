"""Installation du service web en `systemd --user` (Linux).

Le backend doit survivre à la fermeture du navigateur et au logout : c'est un
service utilisateur, pas un processus lancé depuis un terminal.

    python -m src.web.service install --host 0.0.0.0 --port 8760
    python -m src.web.service status
    python -m src.web.service uninstall

Le service lance ``python -m src.web`` depuis la racine du dépôt, avec
l'interpréteur du venv courant, et redémarre en cas de plantage.
"""

import argparse
import subprocess
import sys
from pathlib import Path

UNIT_NAME = "rocmfp4-web.service"
ROOT = Path(__file__).resolve().parent.parent.parent
UNIT_DIR = Path.home() / ".config" / "systemd" / "user"

TEMPLATE = """[Unit]
Description=ROCmFP4 Manager — interface web
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory={root}
ExecStart={python} -m src.web --host {host} --port {port}
Restart=on-failure
RestartSec=3
# L'arrêt doit rester rapide même avec un navigateur connecté (SSE).
TimeoutStopSec=15
KillSignal=SIGINT
Environment=PYTHONUNBUFFERED=1
# Les moteurs lancés par l'interface doivent survivre à un redémarrage du
# service : ils sont suivis par PID file, pas tués avec le service.
KillMode=process

[Install]
WantedBy=default.target
"""


def _run(*args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=30)
        return result.returncode, (result.stdout + result.stderr).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)


def install(host: str, port: int) -> int:
    UNIT_DIR.mkdir(parents=True, exist_ok=True)
    unit_path = UNIT_DIR / UNIT_NAME
    unit_path.write_text(TEMPLATE.format(
        root=ROOT, python=sys.executable, host=host, port=port), encoding="utf-8")
    print(f"unité écrite : {unit_path}")
    _run("systemctl", "--user", "daemon-reload")
    code, out = _run("systemctl", "--user", "enable", "--now", UNIT_NAME)
    print(out or "service activé")
    if code == 0:
        print(f"interface web : http://{'127.0.0.1' if host == '0.0.0.0' else host}:{port}/server")
        print("pour démarrer au boot sans session ouverte : "
              "loginctl enable-linger $USER")
    return code


def uninstall() -> int:
    _run("systemctl", "--user", "disable", "--now", UNIT_NAME)
    unit_path = UNIT_DIR / UNIT_NAME
    if unit_path.exists():
        unit_path.unlink()
        print(f"unité supprimée : {unit_path}")
    _run("systemctl", "--user", "daemon-reload")
    return 0


def status() -> int:
    code, out = _run("systemctl", "--user", "status", UNIT_NAME, "--no-pager")
    print(out)
    return 0 if code == 0 else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description="Service web ROCmFP4 Manager")
    parser.add_argument("command", choices=["install", "uninstall", "status"])
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8760)
    args = parser.parse_args(argv)

    if args.command == "install":
        return install(args.host, args.port)
    if args.command == "uninstall":
        return uninstall()
    return status()


if __name__ == "__main__":
    sys.exit(main())
