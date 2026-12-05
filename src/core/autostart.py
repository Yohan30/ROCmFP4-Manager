"""Gestion de l'auto-démarrage (session graphique Fedora / KDE).

L'application est une interface Qt : elle doit démarrer *dans* la session
graphique, avec DISPLAY/WAYLAND_DISPLAY et XDG_RUNTIME_DIR hérités. Sur ce
poste Fedora, Plasma est lancé par le service `vncserver@1` (activé au boot)
et la session n'exporte pas `graphical-session.target` : un service systemd
utilisateur n'aurait ni écran ni bus adapté.

Le mécanisme fiable est donc l'auto-démarrage XDG, honoré par Plasma :
`~/.config/autostart/rocmfp4-manager.desktop`. Les anciennes unités systemd
`rocmfp4-manager.service` créées par les versions précédentes sont retirées
pour éviter un double lancement.
"""

import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional


SERVICE_NAME = "rocmfp4-manager"
SERVICE_DISPLAY = "ROCmFP4 Manager"
DESKTOP_FILE = f"{SERVICE_NAME}.desktop"

DESKTOP_TEMPLATE = """[Desktop Entry]
Type=Application
Version=1.0
Name={display}
Comment=Gestionnaire de serveurs LLM locaux (ROCmFPX, NInfer, Halogen)
Exec="{python}" "{entrypoint}"
Path={workdir}
Icon={icon}
Terminal=false
StartupNotify=false
Categories=Utility;
X-GNOME-Autostart-enabled=true
X-KDE-autostart-after=panel
"""

SERVER_SERVICE_TEMPLATE = """[Unit]
Description={display} - llama-server
After={manager_service}.service

[Service]
ExecStart={server_bin} {server_args}
Restart=on-failure
RestartSec=10
Environment=HSA_OVERRIDE_GFX_VERSION=11.5.1
Environment=GGML_HIP_ENABLE_UNIFIED_MEMORY=1

[Install]
WantedBy=default.target
"""


class AutostartManager:
    """Active/désactive le lancement de ROCmFP4 Manager à l'ouverture de session."""

    def __init__(self):
        self.service_dir = Path.home() / ".config" / "systemd" / "user"
        self.autostart_dir = Path.home() / ".config" / "autostart"
        self.app_dir = Path(__file__).resolve().parents[2]

    @property
    def app_service_path(self) -> Path:
        return self.service_dir / f"{SERVICE_NAME}.service"

    @property
    def server_service_path(self) -> Path:
        return self.service_dir / f"{SERVICE_NAME}-server.service"

    @property
    def desktop_path(self) -> Path:
        return self.autostart_dir / DESKTOP_FILE

    def _python_bin(self) -> str:
        """Interpréteur qui fait tourner l'application (venv du projet si possible)."""
        exe = sys.executable
        if exe and Path(exe).exists():
            return exe
        return shutil.which("python3") or "/usr/bin/python3"

    def _icon_name(self) -> str:
        for candidate in ("assets/icon.png", "assets/icon.svg"):
            if (self.app_dir / candidate).exists():
                return str(self.app_dir / candidate)
        return "applications-development"

    def is_app_autostart_enabled(self) -> bool:
        """Vrai si l'entrée XDG autostart existe et n'est pas masquée."""
        path = self.desktop_path
        if not path.exists():
            return False
        try:
            content = path.read_text()
        except OSError:
            return False
        return "Hidden=true" not in content

    def enable_app_autostart(self) -> bool:
        """Installe l'entrée XDG autostart de l'application."""
        try:
            self.autostart_dir.mkdir(parents=True, exist_ok=True)
            self.desktop_path.write_text(DESKTOP_TEMPLATE.format(
                display=SERVICE_DISPLAY,
                python=self._python_bin(),
                entrypoint=str(self.app_dir / "src" / "main.py"),
                workdir=str(self.app_dir),
                icon=self._icon_name(),
            ))
            self.desktop_path.chmod(0o755)
            self._remove_legacy_service()
            return True
        except OSError:
            return False

    def disable_app_autostart(self) -> bool:
        """Supprime l'entrée XDG autostart."""
        try:
            if self.desktop_path.exists():
                self.desktop_path.unlink()
            self._remove_legacy_service()
            return True
        except OSError:
            return False

    def _remove_legacy_service(self):
        """Retire l'unité systemd utilisateur des versions précédentes."""
        try:
            subprocess.run(["systemctl", "--user", "disable", SERVICE_NAME],
                           capture_output=True, text=True)
            if self.app_service_path.exists():
                self.app_service_path.unlink()
            subprocess.run(["systemctl", "--user", "daemon-reload"],
                           capture_output=True, text=True)
        except (subprocess.SubprocessError, OSError):
            pass

    def enable_server_autostart(self, server_bin: str, server_args: list):
        """Active l'auto-démarrage du serveur."""
        content = SERVER_SERVICE_TEMPLATE.format(
            display=f"{SERVICE_DISPLAY} - llama-server",
            manager_service=SERVICE_NAME,
            server_bin=server_bin,
            server_args=" ".join(server_args),
        )

        self.server_service_path.write_text(content)

        try:
            subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
            subprocess.run(["systemctl", "--user", "enable", f"{SERVICE_NAME}-server"], check=True)
            return True
        except (subprocess.CalledProcessError, FileNotFoundError):
            return False

    def disable_server_autostart(self):
        try:
            subprocess.run(["systemctl", "--user", "disable", f"{SERVICE_NAME}-server"],
                           capture_output=True)
            if self.server_service_path.exists():
                self.server_service_path.unlink()
            subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
            return True
        except (subprocess.CalledProcessError, FileNotFoundError):
            return False

    def get_service_status(self, name: str = SERVICE_NAME) -> str:
        """Retourne le statut du service."""
        try:
            result = subprocess.run(
                ["systemctl", "--user", "is-active", name],
                capture_output=True, text=True
            )
            return result.stdout.strip()
        except (subprocess.CalledProcessError, FileNotFoundError):
            return "unknown"


def shutil_which(cmd: str) -> Optional[str]:
    """Cherche un exécutable dans le PATH."""
    from subprocess import CalledProcessError
    try:
        result = subprocess.run(["which", cmd], capture_output=True, text=True)
        if result.returncode == 0:
            return result.stdout.strip()
    except (CalledProcessError, FileNotFoundError):
        pass
    return None
