"""Application principale PySide6."""

from pathlib import Path
from typing import Optional

from PySide6.QtWidgets import (
    QApplication, QMessageBox, QAbstractSpinBox, QComboBox
)
from PySide6.QtCore import Qt, QTimer, QEvent, QObject
from PySide6.QtGui import QIcon, QFontDatabase, QFont

from src.utils.config import Config
from src.utils.i18n import set_language
from src.core.server_manager import ServerManager
from src.core.rocmfpx_manager import ROCmFPXManager
from src.core.model_manager import ModelManager
from src.core.autostart import AutostartManager
from src.core import applog
from src.ui.main_window import MainWindow
from src.ui.theme import apply_theme
from src.system_tray import SystemTray


class _WheelGuard(QObject):
    """Empêche la molette de modifier un champ sans clic.

    Dans une zone défilante, Qt transmet l'événement de molette au widget sous
    le curseur : un QSpinBox ou un QComboBox change alors de valeur et le
    défilement s'arrête. Ces contrôles n'acceptent plus la molette tant qu'ils
    n'ont pas le focus (clic préalable).
    """

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Wheel and isinstance(obj, (QAbstractSpinBox, QComboBox)):
            if not obj.hasFocus():
                event.ignore()
                return True
        return False


class ROCmFP4App(QApplication):
    """Application ROCmFP4 Manager."""

    def __init__(self, argv: list):
        super().__init__(argv)
        self.setApplicationName("ROCmFP4 Manager")
        self.setOrganizationName("ROCmFP4")
        self.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
        self._wheel_guard = _WheelGuard()
        self.installEventFilter(self._wheel_guard)

        # Charger la police emoji pour le rendu des icônes
        self._load_emoji_font()

        self.log = applog.setup()
        self.log.info("---- démarrage de l'application ----")

        # Initialiser les services
        self.config = Config()

        # Appliquer le thème depuis la config
        self._apply_style(self.config.get("theme", "dark"))

        # Icône globale de l'application
        self._icon_path = self._find_icon()
        app_icon = QIcon(str(self._icon_path))
        self.setWindowIcon(app_icon)
        # Initialiser la langue depuis la config (défaut: anglais)
        set_language(self.config.get("language", "en"))
        self.server_manager = ServerManager(self.config)
        self.rocmfpx = ROCmFPXManager(config=self.config)
        self.models_mgr = ModelManager(self.config.models_path)
        self.autostart = AutostartManager()

        # Icône
        # Fenêtre principale
        self.main_window = MainWindow(
            self.config, self.server_manager, self.rocmfpx,
            self.models_mgr, self.autostart, self._icon_path
        )

        # Systray
        self.system_tray = SystemTray(self)
        self.system_tray.show()
        self._connect_systray()

        # Toujours afficher la fenêtre au premier lancement
        self.main_window.show()

        # Nettoyer le serveur à la fermeture
        self.aboutToQuit.connect(self.cleanup)

        # Auto-démarrage : instances marquées « Démarrage automatique »
        QTimer.singleShot(3000, self._restore_active_instances)

        # Vérifier et proposer maj ROCmFPX après 5s
        QTimer.singleShot(5000, self._check_rocmfpx_update)

    def cleanup(self):
        """Arrête proprement les serveurs, les adaptateurs et les processus au quitting."""
        if hasattr(self, "log"):
            self.log.info("---- fermeture de l'application ----")
        if hasattr(self, 'server_manager'):
            self.server_manager.stop_all()
        if hasattr(self, 'system_tray'):
            self.system_tray.hide()

    def _primary_controller(self):
        """Retourne le premier contrôleur en cours d'exécution, sinon l'instance 1."""
        for iid in self.server_manager.ids():
            ctrl = self.server_manager.controller(iid)
            if ctrl.is_running:
                return ctrl
        return self.server_manager.controller("1")

    @staticmethod
    def _port_available(port: int) -> bool:
        """True si rien n'écoute déjà sur ce port (toutes interfaces).

        ``SO_REUSEADDR`` est indispensable : sans lui, ``bind()`` échoue tant
        qu'il reste des sockets en ``TIME_WAIT`` sur le port — typiquement
        celles des connexions que le moteur vient de servir. L'autostart
        s'abandonnait alors juste après l'arrêt d'un moteur. Un vrai
        processus à l'écoute fait toujours échouer le bind.
        """
        import socket
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("0.0.0.0", port))
                return True
            except OSError:
                return False

    def _autostart_instance(self, instance_id: str, inst: dict, reserved: set[int]) -> Optional[str]:
        """Démarre une instance si son modèle et son port le permettent.

        Retourne ``None`` si l'instance a démarré (ou tournait déjà), sinon la
        raison de l'échec — tracée dans le log de l'instance et remontée à
        l'utilisateur par ``_verify_autostart``.
        """
        model = (inst.get("last_model") or "").strip()
        if not model:
            self.log.warning("autostart %s: aucun modèle sélectionné", instance_id)
            return "no model selected"
        ctrl = self.server_manager.controller(instance_id)
        if ctrl.is_running:
            self.log.info("autostart %s: déjà en cours, rien à faire", instance_id)
            return None
        # Les instances partagent souvent le même port : une seule peut
        # écouter à la fois, les suivantes sont ignorées.
        port = int(inst.get("port", 1412))
        if port in reserved:
            self.log.warning("autostart %s: port %s déjà réservé par une instance démarrée avant",
                             instance_id, port)
            return f"port {port} already taken by an instance started earlier"
        if not self._port_available(port):
            self.log.warning("autostart %s: port %s occupé (moteur externe ou autre instance)",
                             instance_id, port)
            return f"port {port} already in use (external engine or another instance)"
        try:
            started = ctrl.start(
                model,
                inst.get("last_mtp_model", ""),
                inst.get("last_mmproj_model", ""),
            )
        except Exception as e:  # moteur absent, modèle illisible, etc.
            reason = f"{type(e).__name__}: {e}"
        else:
            if started:
                reserved.add(port)
                self.log.info("autostart %s: moteur lancé sur le port %s (%s)",
                              instance_id, port, Path(model).name)
                return None
            reason = ctrl.last_error or "engine refused to start"
        self.log.error("autostart %s: échec — %s", instance_id, reason)
        ctrl.report_autostart_failure(reason)
        return reason

    def _restore_active_instances(self):
        """Démarre au lancement les instances marquées « Démarrage automatique »."""
        started: list[str] = []
        failures: list[tuple[str, str]] = []
        reserved: set[int] = set()

        def _attempt(instance_id: str):
            inst = self.config.get_instance(instance_id)
            reason = self._autostart_instance(instance_id, inst, reserved)
            if reason is None:
                started.append(instance_id)
            else:
                failures.append((instance_id, reason))

        for iid in self.config.autostart_instance_ids():
            _attempt(iid)

        # Compatibilité : ancien réglage global (instances actives à la fermeture)
        if self.config.get("autostart_server", False):
            for iid in self.server_manager.ids():
                if iid in started or any(i == iid for i, _ in failures):
                    continue
                inst = self.config.get_instance(iid)
                if inst.get("active", False):
                    _attempt(iid)

        if started or failures:
            # Un moteur peut mourir juste après le spawn (VRAM insuffisante,
            # binaire incompatible…) : on vérifie une fois la montée en charge
            # passée, sinon l'échec reste invisible.
            QTimer.singleShot(5000, lambda: self._verify_autostart(started, failures))

    def _verify_autostart(self, started: list[str], failures: list[tuple[str, str]]):
        """Contrôle que les moteurs lancés automatiquement tournent encore."""
        for iid in started:
            ctrl = self.server_manager.controller(iid)
            if ctrl.is_running:
                continue
            reason = ctrl.last_failure_line() or "engine exited right after startup"
            ctrl.report_autostart_failure(reason)
            self.log.error("autostart %s: le moteur s'est arrêté juste après le démarrage — %s",
                           iid, reason)
            failures.append((iid, reason))

        if not failures:
            return
        named = [
            (self.config.instance_value(iid, "name", f"Instance {iid}"), reason)
            for iid, reason in failures
        ]
        lines = [f"• {name}: {reason}" for name, reason in named]
        box = QMessageBox(self.main_window)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle("Autostart")
        box.setText("Some instances marked for autostart did not start:")
        box.setInformativeText("\n".join(f"• {name}: {reason[:140]}" for name, reason in named))
        box.setDetailedText("\n".join(lines))
        box.setAttribute(Qt.WA_DeleteOnClose, True)
        box.open()

    def _find_icon(self) -> Path:
        """Cherche l'icône de l'application (PNG prioritaire, SVG fallback)."""
        candidates = [
            Path(__file__).parent.parent / "assets" / "icon.png",
            Path(__file__).parent.parent / "assets" / "icon.svg",
            Path(__file__).parent / "assets" / "icon.png",
        ]
        for c in candidates:
            if c.exists():
                return c
        # Fallback
        return Path(__file__).parent.parent / "assets" / "icon.svg"

    def _load_emoji_font(self):
        """Enregistre des polices emoji/symboles monochromes en fallback.

        NB : la police couleur COLRv1 (Noto-COLRv1.ttf) fait planter Qt 6.11
        lors du rendu de glyphes couleur ; on n'enregistre que des polices
        monochromes (Symbola, Noto Emoji) en substitution pour les familles
        sans-serif usuelles.
        """
        fallbacks = ["Symbola", "Noto Emoji"]
        emoji_path = Path("/usr/share/fonts/google-noto-emoji-fonts/NotoEmoji-Regular.ttf")
        if emoji_path.exists():
            font_id = QFontDatabase.addApplicationFont(str(emoji_path))
            if font_id >= 0:
                for fam in QFontDatabase.applicationFontFamilies(font_id):
                    if fam not in fallbacks:
                        fallbacks.append(fam)
        for family in ("Sans Serif", "sans-serif", "DejaVu Sans"):
            for sub in fallbacks:
                QFont.insertSubstitution(family, sub)

    def _apply_style(self, theme: str = "dark"):
        """Applique la feuille de style globale (voir ``src.ui.theme``)."""
        return apply_theme(self.config)

    def _connect_systray(self):
        tray = self.system_tray
        tray.action_copy_api.triggered.connect(
            lambda: self._copy_to_clipboard(self._primary_controller().api_url)
        )
        tray.action_logs.triggered.connect(self._show_logs)
        tray.action_bench.triggered.connect(self._show_bench)
        tray.action_stop.triggered.connect(self._stop_all)
        tray.action_restart.triggered.connect(self._restart_server)
        tray.action_config.triggered.connect(self.show_window)
        tray.action_autostart.toggled.connect(self._toggle_autostart)
        tray.action_update.triggered.connect(self._check_and_update)
        tray.action_quit.triggered.connect(self.quit)

        # Initialiser l'état auto-démarrage
        tray.set_autostart_checked(self.autostart.is_app_autostart_enabled())

        # Connecter les events serveur
        self.server_manager.add_listener(self._on_server_event)

    def _stop_all(self):
        self.server_manager.stop_all()

    def _on_server_event(self, instance_id: str, event: str, data):
        if event in ("started", "stopped"):
            running = [iid for iid in self.server_manager.ids()
                       if self.server_manager.controller(iid).is_running]
            n = len(running)
            if n == 0:
                self.system_tray.update_status("Server stopped", "")
            else:
                ports = ", ".join(str(self.config.instance_value(i, "port", "")) for i in running)
                self.system_tray.update_status(f"{n} running", f"ports {ports}")
        elif event == "error":
            self.system_tray.update_status("Error", "")
            self.system_tray.showMessage(
                "ROCmFP4 Error", str(data.get("message", "")),
                QIcon(str(self._icon_path)), 5000
            )

    def _open_url(self, url: str):
        import webbrowser
        webbrowser.open(url)

    def _open_api_webui(self):
        """Ouvre l'interface web du serveur avec la clé API si nécessaire."""
        import webbrowser
        ctrl = self._primary_controller()
        url = ctrl.api_url
        iid = ctrl.instance_id
        api_key = self.config.instance_value(iid, "api_key", "")
        api_enabled = self.config.instance_value(iid, "api_key_enabled", False)
        if api_enabled and api_key:
            url += f"?key={api_key}"
        webbrowser.open(url)

    def _copy_to_clipboard(self, text: str):
        from PySide6.QtWidgets import QApplication
        QApplication.clipboard().setText(text)

    def _show_logs(self):
        self.main_window.tabs.setCurrentIndex(0)  # Onglet Serveur
        self.show_window()

    def _show_bench(self):
        # Chercher l'index de l'onglet Bench
        for i in range(self.main_window.tabs.count()):
            if "Bench" in self.main_window.tabs.tabText(i):
                self.main_window.tabs.setCurrentIndex(i)
                break
        self.show_window()

    def _restart_server(self):
        ctrl = self._primary_controller()
        iid = ctrl.instance_id
        model_path = self.config.instance_value(iid, "last_model", "")
        mtp_path = self.config.instance_value(iid, "last_mtp_model", "")
        ctrl.restart(model_path, mtp_path)

    def _toggle_autostart(self, checked: bool):
        if checked:
            self.autostart.enable_app_autostart()
        else:
            self.autostart.disable_app_autostart()

    def _check_and_update(self):
        """Vérifie et propose les mises à jour ROCmFPX."""
        if not self.rocmfpx.is_installed:
            QMessageBox.information(self.main_window, "ROCmFPX",
                                    "ROCmFPX is not installed yet.\n"
                                    "Go to the ROCmFPX tab to install it.")
            return

        has_update = self.rocmfpx.check_update()
        if has_update:
            reply = QMessageBox.question(
                self.main_window, "Update available",
                "A ROCmFPX update is available.\n"
                "Would you like to install it now?\n\n"
                f"Current commit: {self.rocmfpx._current_commit}\n"
                f"New commit: {self.rocmfpx._remote_commit}",
                QMessageBox.Yes | QMessageBox.No
            )
            if reply == QMessageBox.Yes:
                self.rocmfpx.update()
                self.system_tray.showMessage(
                    "ROCmFPX", "Update in progress...",
                    QIcon(str(self._icon_path)), 3000
                )
        else:
            QMessageBox.information(self.main_window, "ROCmFPX",
                                    "ROCmFPX is up to date ✓")

    def _check_rocmfpx_update(self):
        """Vérification silencieuse au démarrage."""
        if self.rocmfpx.is_installed:
            try:
                has_update = self.rocmfpx.check_update()
                if has_update:
                    self.system_tray.showMessage(
                        "ROCmFPX Manager",
                        "🔄 A ROCmFPX update is available.\n"
                        "Open the app to install it.",
                        QIcon(str(self._icon_path)), 5000
                    )
            except Exception:
                pass

    def show_window(self):
        self.main_window.show_window()
