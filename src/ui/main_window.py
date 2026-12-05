"""Fenêtre principale de l'application."""

from pathlib import Path

from PySide6.QtWidgets import (
    QMainWindow, QTabWidget, QWidget, QHBoxLayout,
    QLabel, QStatusBar, QMessageBox, QApplication
)
from PySide6.QtCore import Qt, QTimer, Signal, QByteArray
from PySide6.QtGui import QIcon

from src.ui.server_tab import ServerTab
from src.ui.config_tab import ConfigTab
from src.ui.models_tab import ModelsTab
from src.ui.bench_tab import BenchTab
from src.ui.rocmfpx_tab import ROCmFPXTab
from src.ui.settings_tab import SettingsTab
from src.ui.api_keys_tab import ApiKeysTab
from src.core.server_manager import ServerManager
from src.core.rocmfpx_manager import ROCmFPXManager
from src.core.model_manager import ModelManager
from src.core.autostart import AutostartManager
from src.utils.config import Config
from src.utils.i18n import _


class MainWindow(QMainWindow):
    """Fenêtre principale avec les onglets."""

    APP_NAME = "ROCmFP4 Manager"
    VERSION = "0.2.0"

    _server_signal = Signal(str, str, object)  # (instance_id, event, data)

    def __init__(self, config: Config, server_manager: ServerManager,
                 rocmfpx: ROCmFPXManager, models: ModelManager,
                 autostart: AutostartManager, icon_path: Path):
        super().__init__()
        self.config = config
        self.server_manager = server_manager
        self.rocmfpx = rocmfpx
        self.models_mgr = models
        self.autostart = autostart
        self._icon_path = icon_path
        self.current_instance_id = "1"

        self.setWindowTitle(self.APP_NAME)
        self.setMinimumSize(1100, 720)
        self._restore_window_state()
        self.setWindowIcon(QIcon(str(icon_path)))

        self._setup_ui()
        self._setup_statusbar()
        self._connect_signals()

        # Timer rafraîchissement
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(2000)
        self._refresh_timer.timeout.connect(self._refresh_status)
        self._refresh_timer.start()

    def _get_icon_path(self) -> Path:
        return self._icon_path

    def _setup_ui(self):
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)

        # Onglets
        self.server_tab = ServerTab(self.server_manager, self.config, self._icon_path)
        self.config_tab = ConfigTab(self.config, self.server_manager)
        self.models_tab = ModelsTab(self.models_mgr, self.config)
        self.bench_tab = BenchTab(self.config, self.rocmfpx, self.server_manager)
        self.rocmfpx_tab = ROCmFPXTab(self.rocmfpx, self.config)
        self.settings_tab = SettingsTab(self.config, self.autostart, self._icon_path)

        self.tabs.addTab(self.server_tab, "🖥️ Server")
        self.tabs.addTab(self.config_tab, "⚙️ Configuration")
        self.tabs.addTab(self.models_tab, "📦 Models")
        self.tabs.addTab(self.rocmfpx_tab, "🔧 ROCmFPX")
        self.tabs.addTab(self.bench_tab, "🏋️ Bench")

        # Chat tab (créé après le reste pour avoir l'API)

        self.tabs.addTab(self.settings_tab, "🔧 Settings")
        self.api_keys_tab = ApiKeysTab(self.config)
        self.tabs.addTab(self.api_keys_tab, "🔑 " + _("api_keys_tab"))
        self.tabs.currentChanged.connect(self._on_tab_changed)

        self.setCentralWidget(self.tabs)

    def _on_tab_changed(self, index: int):
        widget = self.tabs.widget(index)
        if widget is getattr(self, "api_keys_tab", None):
            widget.reload()

    def _setup_statusbar(self):
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)

        self.status_label = QLabel("Ready")
        self.server_status_label = QLabel("🔴 Server stopped")
        self.model_label = QLabel("")
        self.model_label.setAlignment(Qt.AlignCenter)
        self.tps_label = QLabel("")
        self.tps_label.setAlignment(Qt.AlignCenter)

        self.status_bar.addWidget(self.status_label, 1)
        self.status_bar.addPermanentWidget(self.model_label)
        self.status_bar.addPermanentWidget(self.tps_label)
        # Conteneur centré pour le statut serveur (côté droit)
        server_container = QWidget()
        server_layout = QHBoxLayout(server_container)
        server_layout.setContentsMargins(0, 0, 0, 0)
        server_layout.addStretch()
        server_layout.addWidget(self.server_status_label)
        server_layout.addStretch()
        self.status_bar.addPermanentWidget(server_container)

    def _connect_signals(self):
        self.server_manager.add_listener(self._on_server_event_threadsafe)
        self._server_signal.connect(self._on_server_event_ui)
        # Quand un modèle est sélectionné dans l'onglet Models,
        # mettre à jour le champ model_path du ConfigTab → déclenche le
        # rechargement complet des paramètres spécifiques au modèle.
        self.models_tab.model_selected.connect(self._on_model_selected_from_models_tab)
        # Synchroniser les sélecteurs d'instance des deux onglets
        self.server_tab.instance_bar.instance_changed.connect(self._on_instance_selected)
        self.config_tab.instance_bar.instance_changed.connect(self._on_instance_selected)
        self.server_tab.instance_bar.add_requested.connect(self._add_instance)
        self.config_tab.instance_bar.add_requested.connect(self._add_instance)
        self.server_tab.instance_bar.remove_requested.connect(self._remove_instance)
        self.config_tab.instance_bar.remove_requested.connect(self._remove_instance)

    def _on_model_selected_from_models_tab(self, model_path: str):
        """Assigne le modèle à l'instance courante et met à jour le ConfigTab."""
        self.config.set_instance_value(self.current_instance_id, "last_model", model_path)
        self.config.save()
        self.config_tab.model_path_input.setText(model_path)
        # Forcer le rechargement immédiat (si le champ avait déjà la même valeur,
        # textChanged ne serait pas émis)
        self.config_tab._reload_model_specific_fields()
        self.config_tab._load_model_args()
        self.config_tab._update_model_label()
        self.server_tab.instance_bar.rebuild()
        self.config_tab.instance_bar.rebuild()

    def _on_instance_selected(self, instance_id: str):
        self.current_instance_id = instance_id
        self.server_tab.instance_bar.set_current(instance_id)
        self.config_tab.instance_bar.set_current(instance_id)
        # Mettre à jour les deux onglets (leurs combos étant bloqués, leurs
        # callbacks internes ne sont pas déclenchés)
        self.server_tab.current_id = instance_id
        self.server_tab.log_output.clear()
        self.server_tab._refresh_status()
        self.config_tab.current_id = instance_id
        self.config_tab._load_config()
        self.models_tab.set_target_instance(instance_id)
        self._refresh_status()

    def _add_instance(self):
        iid = self.server_manager.add_instance()
        self.server_tab.instance_bar.rebuild()
        self.config_tab.instance_bar.rebuild()
        self._on_instance_selected(iid)

    def _remove_instance(self, instance_id: str):
        ids = self.server_manager.ids()
        if len(ids) <= 1:
            QMessageBox.warning(self, "Suppression impossible",
                                "Au moins une instance doit être conservée.")
            return

        ctrl = self.server_manager.controller(instance_id)
        if ctrl.is_running:
            ret = QMessageBox.question(
                self, "Supprimer l'instance",
                f"L'instance {instance_id} est en cours d'exécution.\n"
                "Elle sera arrêtée et supprimée. Continuer ?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        else:
            ret = QMessageBox.question(
                self, "Supprimer l'instance",
                f"Supprimer l'instance {instance_id} ?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if ret != QMessageBox.Yes:
            return

        self.server_manager.remove_instance(instance_id)
        remaining = self.server_manager.ids()
        new_current = remaining[0] if remaining else "1"
        self.server_tab.instance_bar.rebuild()
        self.config_tab.instance_bar.rebuild()
        self._on_instance_selected(new_current)

    def _on_server_event_threadsafe(self, instance_id: str, event: str, data):
        self._server_signal.emit(instance_id, event, data)

    def _on_server_event_ui(self, instance_id: str, event: str, data):
        if event in ("started", "stopped"):
            self._refresh_status()

    def _refresh_status(self):
        running = [iid for iid in self.server_manager.ids()
                   if self.server_manager.controller(iid).is_running]
        n = len(running)
        total = len(self.server_manager.ids())
        if n == 0:
            self.server_status_label.setText("🔴 Server stopped")
            self.model_label.setText("")
            self.tps_label.setText("")
            return

        self.server_status_label.setText(f"🟢 {n}/{total} instance(s) running")
        cur = self.server_manager.controller(self.current_instance_id)
        if cur.is_running:
            self.model_label.setText(f"📄 {cur._model_name}")
            parts = []
            if cur.tokens_per_sec > 0:
                parts.append(f"⚡ {cur.tokens_per_sec:.1f} tok/s")
            if getattr(cur, "last_prefill_s", 0) > 0:
                parts.append(f"⏳ prefill {cur.last_prefill_s:.2f}s")
            mem = cur.memory_mb
            if mem:
                parts.append(f"💾 {mem:.0f} MB")
            if cur.uptime_seconds > 0:
                parts.append(f"⏱ {cur.get_uptime_str()}")
            self.tps_label.setText("  |  ".join(parts))
        else:
            self.tps_label.setText("")

    def show_window(self):
        self.show()
        self.raise_()
        self.activateWindow()

    def _restore_window_state(self):
        """Rouvre la fenêtre à la taille/position de la dernière fermeture.

        Sans géométrie enregistrée, on occupe l'essentiel de l'écran : la
        taille par défaut précédente (1280x832) coupait le panneau de logs.
        """
        saved = self.config.get("window_geometry", "")
        if isinstance(saved, str) and saved:
            try:
                if self.restoreGeometry(QByteArray.fromBase64(saved.encode("ascii"))):
                    return
            except Exception:
                pass
        screen = QApplication.primaryScreen()
        area = screen.availableGeometry() if screen else None
        if area is None:
            self.resize(1290, 860)
            return
        width = min(1606, int(area.width() * 0.84))
        height = min(1078, int(area.height() * 0.83))
        self.resize(width, height)
        self.move(area.x() + (area.width() - width) // 2,
                  area.y() + (area.height() - height) // 2)

    def _save_window_state(self):
        """Mémorise taille/position et la répartition logs/contrôles."""
        try:
            self.config.set("window_geometry",
                            bytes(self.saveGeometry().toBase64()).decode("ascii"))
            self.config.set("server_splitter_sizes", self.server_tab.splitter_sizes())
            self.config.save()
        except Exception:
            pass

    def closeEvent(self, event):
        """Masquer dans la systray au lieu de fermer."""
        self._save_window_state()
        parent = self.parent()
        if parent and hasattr(parent, 'system_tray') and parent.system_tray.isVisible():
            event.ignore()
            self.hide()
        else:
            event.accept()
