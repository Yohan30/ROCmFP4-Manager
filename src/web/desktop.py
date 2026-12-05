"""Fenêtre native sur le serveur : le même front, sans navigateur.

C'est un simple client : il affiche l'interface servie par le backend local.
Fermer la fenêtre ne doit pas arrêter les moteurs — d'où le backend en service
séparé (voir docs/web-migration.md, phase 7).

    python -m src.web.desktop                 # ouvre la fenêtre (backend local)
    python -m src.web.desktop --install       # raccourci de session + menu
    python -m src.web.desktop --url http://autre-poste:8760

Sur la boucle locale, la fenêtre pose elle-même un cookie de session signé
(``AuthManager.issue_token``) : pas de mot de passe à ressaisir à chaque
connexion, alors que le navigateur d'un autre poste, lui, doit se connecter.
"""

import argparse
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from PySide6.QtCore import QDateTime, QTimer, QUrl
from PySide6.QtNetwork import QNetworkCookie
from PySide6.QtWebEngineCore import QWebEngineProfile
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QMainWindow

from src.utils.config import Config
from src.web.auth import COOKIE_NAME, SESSION_TTL, AuthManager

APP_DIR = Path(__file__).resolve().parents[2]
VENV_PYTHON = APP_DIR / "venv" / "bin" / "python"
ICON = APP_DIR / "assets" / "icon.png"
SERVICE = "rocmfp4-web.service"

_LOOPBACK = ("127.0.0.1", "localhost", "::1")

# Verrou d'instance unique : une seule fenêtre par session (l'ancien manager Qt
# et le service backend, eux, ne sont pas concernés).
def _pidfile() -> Path:
    runtime = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    return Path(runtime) / f"rocmfp4-manager-window-{os.getuid()}.pid"


def _window_pid() -> int:
    """PID de la fenêtre déjà ouverte, 0 sinon (le pidfile peut être périmé)."""
    try:
        pid = int(_pidfile().read_text().strip())
    except (OSError, ValueError):
        return 0
    try:
        cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf-8", "replace")
    except OSError:
        cmdline = ""
    if "src.web.desktop" in cmdline:
        return pid
    # Verrou périmé (fermeture brutale, SIGKILL) : on le retire au passage.
    try:
        _pidfile().unlink()
    except OSError:
        pass
    return 0


def health_ok(url: str, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(f"{url}/api/health", timeout=timeout) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError):
        return False


def wait_for_backend(url: str, timeout: float = 45.0, start_service: bool = True) -> bool:
    """Attend que le backend réponde ; au besoin, démarre le service utilisateur."""
    deadline = time.time() + timeout
    first = True
    while time.time() < deadline:
        if health_ok(url):
            return True
        if first and start_service and shutil.which("systemctl"):
            first = False
            # Le service porte Linger=yes : il tourne déjà au boot, mais au
            # premier lancement de session il peut être encore en train de
            # démarrer. Ce Start est idempotent.
            try:
                subprocess.run(["systemctl", "--user", "start", SERVICE],
                               capture_output=True, timeout=20)
            except (OSError, subprocess.SubprocessError):
                pass
        time.sleep(0.7)
    return health_ok(url)


def inject_session_cookie(url: str, config):
    """Pose le cookie de session pour la boucle locale uniquement.

    Renvoie le profil WebEngine utilisé (à conserver par l'appelant) ou None.
    """
    host = QUrl(url).host()
    if host not in _LOOPBACK:
        return None
    auth = AuthManager(config, bind_host="0.0.0.0")
    if not auth.required:
        return None
    try:
        token = auth.issue_token(SESSION_TTL)
    except RuntimeError:
        return None
    cookie = QNetworkCookie(COOKIE_NAME.encode("utf-8"), token.encode("utf-8"))
    # Cookie « host-only » : on ne pose PAS de domaine. Chromium refuse un
    # attribut Domain sur une adresse IP (127.0.0.1), la session serait alors
    # silencieusement ignorée et la page de connexion s'afficherait.
    cookie.setPath("/")
    cookie.setHttpOnly(True)
    cookie.setExpirationDate(QDateTime.currentDateTime().addSecs(SESSION_TTL))
    try:
        # Référence explicite au profil : sans elle, le wrapper Python du profil
        # par défaut est collecté aussitôt et son magasin de cookies avec lui
        # (« Internal C++ object already deleted »), la session étant alors
        # silencieusement perdue.
        profile = QWebEngineProfile.defaultProfile()
        store = profile.cookieStore()
        store.setCookie(cookie, QUrl(f"http://{host}/"))
        store.loadAllCookies()
    except RuntimeError as exc:
        # Profil WebEngine indisponible (session graphique incomplète) : la
        # fenêtre affichera la page de connexion, rien de plus.
        print(f"session locale non posée : {exc}", file=sys.stderr)
        return None
    return profile


def _desktop_entry(exec_line: str) -> str:
    return f"""[Desktop Entry]
Type=Application
Version=1.0
Name=ROCmFP4 Manager
Comment=Gestionnaire de serveurs LLM locaux (NInfer, Infernix, Halogen)
Exec={exec_line}
Path={APP_DIR}
Icon={ICON}
Terminal=false
StartupNotify=false
Categories=Utility;
X-GNOME-Autostart-enabled=true
X-KDE-autostart-after=panel
"""


def install_shortcuts() -> list:
    """Raccourci de session (au login) + entrée du menu applications."""
    python = VENV_PYTHON if VENV_PYTHON.exists() else Path(sys.executable)
    exec_line = f'"{python}" -m src.web.desktop'
    written = []
    targets = [
        Path.home() / ".config" / "autostart" / "rocmfp4-manager.desktop",
        Path.home() / ".local" / "share" / "applications" / "rocmfp4-manager.desktop",
    ]
    for target in targets:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_desktop_entry(exec_line), encoding="utf-8")
        target.chmod(0o755)
        written.append(target)
    # Rafraîchit le cache du menu (sans échec si l'outil est absent).
    if shutil.which("update-desktop-database"):
        try:
            subprocess.run(["update-desktop-database",
                            str(targets[1].parent)], capture_output=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            pass
    return written


def main(argv=None):
    parser = argparse.ArgumentParser(description="ROCmFP4 Manager — fenêtre native")
    parser.add_argument("--url", default=None,
                        help="interface à afficher (défaut : backend local)")
    parser.add_argument("--install", action="store_true",
                        help="installe le lancement au login + l'entrée de menu")
    parser.add_argument("--no-wait", action="store_true",
                        help="ne pas attendre le backend avant d'ouvrir la fenêtre")
    args = parser.parse_args(argv)

    if args.install:
        for path in install_shortcuts():
            print(f"écrit : {path}")
        return 0

    running = _window_pid()
    if running:
        print(f"La fenêtre ROCmFP4 Manager est déjà ouverte (PID {running}).")
        return 0

    config = Config()
    url = args.url or f"http://127.0.0.1:{int(config.get('web_port', 8760))}/server"

    app = QApplication(sys.argv)
    if not args.no_wait and not wait_for_backend(url):
        print(f"backend injoignable sur {url} — fenêtre ouverte quand même",
              file=sys.stderr)

    try:
        _pidfile().write_text(str(os.getpid()), encoding="utf-8")
    except OSError:
        pass

    window = QMainWindow()
    window.setWindowTitle("ROCmFP4 Manager")
    view = QWebEngineView()
    window.setCentralWidget(view)
    window.resize(1500, 1000)
    window.show()

    # Le magasin de cookies n'existe qu'une fois le profil WebEngine vivant :
    # la vue le crée, ensuite on pose la session, puis on navigue un court
    # instant plus tard (setCookie est une opération asynchrone côté Chromium).
    # La référence au profil doit vivre aussi longtemps que la fenêtre.
    window._web_profile = inject_session_cookie(url, config)
    QTimer.singleShot(250, lambda: view.load(QUrl(url)))

    # Fermer proprement (kill, fermeture de session) retire le verrou.
    signal.signal(signal.SIGTERM, lambda *_: app.quit())
    signal.signal(signal.SIGINT, lambda *_: app.quit())

    def _cleanup():
        try:
            if _pidfile().read_text().strip() == str(os.getpid()):
                _pidfile().unlink()
        except OSError:
            pass

    app.aboutToQuit.connect(_cleanup)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
