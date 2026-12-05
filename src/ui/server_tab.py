"""Onglet Serveur : contrôle, statut, logs, URLs API."""

from pathlib import Path

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QGroupBox, QPlainTextEdit, QFrame, QGridLayout, QApplication,
    QCheckBox, QComboBox, QSplitter,
    QSpinBox, QScrollArea
)
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont, QPixmap, QPainter

from src.core.server_controller import ServerController
from src.core.server_manager import ServerManager
from src.ui.instance_bar import InstanceBar
from src.ui.theme import card_header
from src.utils.config import Config
from src.utils.i18n import _


class ServerTab(QWidget):
    """Panneau de contrôle du serveur."""

    _server_signal = Signal(str, object)

    @property
    def server(self) -> ServerController:
        return self.server_manager.controller(self.current_id)

    def __init__(self, server_manager: ServerManager, config: Config, icon_path: Path = None):
        super().__init__()
        self.server_manager = server_manager
        self.config = config
        self.icon_path = icon_path
        self.current_id = "1"
        self._setup_ui()
        self._connect_signals()
        self._server_signal.connect(self._on_server_event_ui)

        # Timer rafraîchissement logs
        self._log_timer = QTimer(self)
        self._log_timer.setInterval(500)
        self._log_timer.timeout.connect(self._refresh_logs)
        self._log_timer.start()

        # Timer rafraîchissement statut
        self._status_timer = QTimer(self)
        self._status_timer.setInterval(2000)
        self._status_timer.timeout.connect(self._refresh_status)
        self._status_timer.start()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(0)
        layout.setContentsMargins(0, 0, 0, 0)

        # === Sélecteur d'instance ===
        self.instance_bar = InstanceBar(self.config, self.current_id)
        self.instance_bar.instance_changed.connect(self._on_instance_changed)
        layout.addWidget(self.instance_bar)

        # === Splitter vertical : contrôles (haut) / logs (bas) ===
        self.splitter = QSplitter(Qt.Vertical)
        self.splitter.setHandleWidth(6)

        # --- Widget haut : status + API + contrôles ---
        top_widget = QWidget()
        top_layout = QVBoxLayout(top_widget)
        # Les cartes n'ont plus de titre natif (donc plus de marge haute) :
        # l'espacement vertical vient entièrement du layout.
        top_layout.setSpacing(16)
        top_layout.setContentsMargins(16, 14, 20, 18)

        # === Barre d'état ===
        status_group = QGroupBox()
        status_group.setProperty("plain", True)
        status_v = QVBoxLayout(status_group)
        status_v.setSpacing(10)
        status_v.addWidget(card_header("Server Status", "🖥"))
        status_outer = QHBoxLayout()
        status_outer.setSpacing(6)

        status_grid = QGridLayout()
        status_grid.setSpacing(8)

        self.status_indicator = QLabel("● Stopped")
        self.status_indicator.setStyleSheet("font-size: 16px; font-weight: bold; color: #ea4335;")
        self.status_indicator.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        status_grid.addWidget(self.status_indicator, 0, 0, 2, 1)

        self.pid_label = QLabel("PID: —")
        status_grid.addWidget(self.pid_label, 0, 1)

        self.port_label = QLabel(f"Port: {self.config.instance_value(self.current_id, 'port', 1412)}")
        status_grid.addWidget(self.port_label, 0, 2)

        self.profile_label = QLabel(_("rocmfpx_profile_used") + ": " + self.server.active_profile_label)
        self.profile_label.setStyleSheet("font-family: monospace; font-size: 12px;")
        status_grid.addWidget(self.profile_label, 0, 3)

        self.uptime_label = QLabel("Uptime: —")
        status_grid.addWidget(self.uptime_label, 1, 1)

        self.tps_label = QLabel("Decode: —")
        status_grid.addWidget(self.tps_label, 1, 2)

        self.mem_label = QLabel("Memory: —")
        status_grid.addWidget(self.mem_label, 1, 3)

        self.api_mode_label = QLabel(_("api_mode_label") + ": —")
        status_grid.addWidget(self.api_mode_label, 1, 4)

        self.model_label = QLabel("Model: —")
        self.model_label.setWordWrap(True)
        status_grid.addWidget(self.model_label, 2, 0, 1, 4)

        status_outer.addLayout(status_grid, 1)

        # Logo à droite (SVG redessiné)
        svg_path = self.icon_path.parent / "icon.svg"
        if svg_path.exists():
            from PySide6.QtSvg import QSvgRenderer
            renderer = QSvgRenderer(str(svg_path))
            logo_pixmap = QPixmap(120, 120)
            logo_pixmap.fill(Qt.transparent)
            painter = QPainter(logo_pixmap)
            renderer.render(painter)
            painter.end()
            logo_lbl = QLabel()
            logo_lbl.setPixmap(logo_pixmap)
            logo_lbl.setAlignment(Qt.AlignCenter)
            logo_lbl.setStyleSheet("background: transparent; border: none;")
            status_outer.addWidget(logo_lbl, 0)

        status_v.addLayout(status_outer)
        top_layout.addWidget(status_group)

        # === URLs API ===
        api_group = QGroupBox()
        api_group.setProperty("plain", True)
        api_layout = QVBoxLayout(api_group)
        api_layout.addWidget(card_header("API Endpoints", "🔗"))

        self._url_labels: dict[str, QLabel] = {}

        def _url_row(label: str, url: str) -> QHBoxLayout:
            row = QHBoxLayout()
            row.setSpacing(8)
            row.addWidget(QLabel(label), 0)
            url_label = QLabel(url)
            url_label.setStyleSheet("color: #22d3ee; font-family: monospace;")
            url_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            row.addWidget(url_label, 1)
            self._url_labels[label] = url_label
            return row

        # Les quatre URLs simples tiennent sur deux colonnes : deux lignes de
        # gagnées, reversées au panneau de logs.
        grid = QGridLayout()
        grid.setHorizontalSpacing(28)
        grid.setVerticalSpacing(2)
        plain_urls = [
            ("Chat Completions", self.server.api_chat_url),
            ("Responses", self.server.api_responses_url),
            ("Completions", self.server.api_completions_url),
            ("Embeddings", self.server.api_embeddings_url),
        ]
        for index, (label, url) in enumerate(plain_urls):
            grid.addLayout(_url_row(label, url), index // 2, index % 2)
        api_layout.addLayout(grid)

        # Ligne « Health » : URL + mode API + LAN + port + bouton Open
        row = _url_row("Health", self.server.api_health_url)
        mode_label = QLabel(_("api_mode") + ":")
        row.addWidget(mode_label, 0)
        self.api_mode_combo = QComboBox()
        self.api_mode_combo.addItem("Chat Completions", "chat_completions")
        self.api_mode_combo.addItem("Responses", "responses")
        self.api_mode_combo.setToolTip(
            "Select API mode.\n"
            "Chat Completions: classic /v1/chat/completions endpoint.\n"
            "Responses: modern /v1/responses endpoint (requires adapter).\n\n"
            "Sélectionnez le mode API.\n"
            "Chat Completions: endpoint classique /v1/chat/completions.\n"
            "Responses: endpoint moderne /v1/responses (nécessite l'adaptateur)."
        )
        current_mode = self.config.instance_value(self.current_id, "api_mode", "chat_completions")
        idx = self.api_mode_combo.findData(current_mode)
        if idx >= 0:
            self.api_mode_combo.setCurrentIndex(idx)
        self.api_mode_combo.currentIndexChanged.connect(self._on_api_mode_changed)
        row.addWidget(self.api_mode_combo, 0)

        self.lan_check = QCheckBox("LAN")
        self.lan_check.setToolTip("Allow access from local network (binds to 0.0.0.0 instead of 127.0.0.1).\nRequires server restart.")
        self.lan_check.setChecked(self.config.instance_value(self.current_id, "host", "127.0.0.1") == "0.0.0.0")
        self.lan_check.toggled.connect(self._on_lan_toggled)
        row.addWidget(self.lan_check, 0)
        port_label = QLabel("Port:")
        row.addWidget(port_label, 0)
        self.port_spin = QSpinBox()
        self.port_spin.setRange(1024, 65535)
        self.port_spin.setValue(int(self.config.instance_value(self.current_id, 'port', 1412)))
        self.port_spin.setFixedWidth(80)
        self.port_spin.setToolTip("Change server port (requires restart)")
        self.port_spin.valueChanged.connect(self._on_port_changed)
        row.addWidget(self.port_spin, 0)
        open_btn = QPushButton("Open")
        open_btn.clicked.connect(lambda: self._open_webui())
        row.addWidget(open_btn, 0)
        api_layout.addLayout(row)

        # Ligne « Web Interface » : URL + profil ROCmFPX
        row = _url_row("Web Interface", self.server.api_url)
        rocm_label = QLabel(_("rocmfpx_profile") + ":")
        row.addWidget(rocm_label, 0)
        self.api_rocm_combo = QComboBox()
        self.api_rocm_combo.setMinimumWidth(280)
        self._populate_api_rocm_combo()
        self.api_rocm_combo.currentIndexChanged.connect(self._on_api_rocm_profile_changed)
        row.addWidget(self.api_rocm_combo, 0)
        api_layout.addLayout(row)

        top_layout.addWidget(api_group)


        # === Boutons d'action ===
        btn_group = QGroupBox()
        btn_group.setProperty("plain", True)
        # En-tête et boutons sur une seule ligne : la carte perd la hauteur
        # d'une rangée, reversée au panneau de logs.
        btn_layout = QHBoxLayout(btn_group)
        btn_layout.setSpacing(8)
        btn_layout.addWidget(card_header("Controls", "⚙", stretch=False), 0)

        self.start_btn = QPushButton("Start")
        self.start_btn.setProperty("accent", True)
        self.start_btn.setMinimumHeight(26)
        btn_layout.addWidget(self.start_btn)

        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setMinimumHeight(26)
        self.stop_btn.setEnabled(False)
        btn_layout.addWidget(self.stop_btn)

        self.restart_btn = QPushButton("Restart")
        self.restart_btn.setMinimumHeight(26)
        self.restart_btn.setEnabled(False)
        btn_layout.addWidget(self.restart_btn)

        self.open_btn = QPushButton("Open Web UI")
        self.open_btn.setMinimumHeight(26)
        btn_layout.addWidget(self.open_btn)

        self.copy_api_btn = QPushButton("Copy API URL")
        self.copy_api_btn.setMinimumHeight(26)
        btn_layout.addWidget(self.copy_api_btn)

        self.instance_autostart_check = QCheckBox(_("instance_autostart"))
        self.instance_autostart_check.setToolTip(_("instance_autostart_tip"))
        self.instance_autostart_check.setChecked(
            bool(self.config.instance_value(self.current_id, "autostart", False))
        )
        btn_layout.addWidget(self.instance_autostart_check)

        top_layout.addWidget(btn_group)
        top_widget.setMinimumHeight(290)
        top_widget.setMinimumWidth(940)

        # Scroll pour les contrôles du haut : évite le chevauchement des
        # champs quand la fenêtre est réduite (scroll vertical/horizontal).
        top_scroll = QScrollArea()
        top_scroll.setWidgetResizable(True)
        top_scroll.setFrameShape(QFrame.NoFrame)
        top_scroll.setWidget(top_widget)

        # --- Widget bas : logs ---
        log_widget = QWidget()
        log_layout = QVBoxLayout(log_widget)
        log_layout.setContentsMargins(12, 12, 12, 12)

        log_header = QHBoxLayout()
        log_title = QLabel("Server Logs")
        log_title.setStyleSheet("font-size: 14px; font-weight: bold;")
        log_header.addWidget(log_title)
        log_header.addStretch()

        self.maximize_log_btn = QPushButton("Maximize")
        self.maximize_log_btn.setFixedHeight(28)
        self.maximize_log_btn.setToolTip("Toggle log panel size")
        self.maximize_log_btn.clicked.connect(self._toggle_log_size)
        log_header.addWidget(self.maximize_log_btn)

        self.fullscreen_log_btn = QPushButton("Full Screen")
        self.fullscreen_log_btn.setFixedHeight(28)
        self.fullscreen_log_btn.setToolTip("Show logs in full screen")
        self.fullscreen_log_btn.clicked.connect(self._toggle_fullscreen_logs)
        log_header.addWidget(self.fullscreen_log_btn)

        self.clear_log_btn = QPushButton("Clear")
        self.clear_log_btn.setFixedHeight(28)
        log_header.addWidget(self.clear_log_btn)

        log_layout.addLayout(log_header)

        self.log_output = QPlainTextEdit()
        self.log_output.setReadOnly(True)
        self.log_output.setFont(QFont("monospace", 9))
        self.log_output.document().setMaximumBlockCount(500)
        log_layout.addWidget(self.log_output, 1)

        log_widget.setMinimumHeight(90)

        # Ajouter au splitter
        self.splitter.addWidget(top_scroll)
        self.splitter.addWidget(log_widget)
        self.splitter.setStretchFactor(0, 1)  # top
        self.splitter.setStretchFactor(1, 1)  # logs
        saved_sizes = self.config.get("server_splitter_sizes")
        if (isinstance(saved_sizes, list) and len(saved_sizes) == 2
                and all(isinstance(v, int) and v > 0 for v in saved_sizes)):
            self.splitter.setSizes(saved_sizes)
        else:
            # 20 % de hauteur en plus pour les logs au démarrage par rapport
            # au défaut d'origine (110 -> 132 sur une fenêtre de ~800 px).
            self.splitter.setSizes([700, 285])

        layout.addWidget(self.splitter, 1)

        self._log_maximized = False
        self._log_normal_sizes = [620, 180]

    def splitter_sizes(self) -> list:
        """Répartition courante contrôles / logs (mémorisée à la fermeture)."""
        return self.splitter.sizes()

    def _connect_signals(self):
        self.start_btn.clicked.connect(self._on_start)
        self.stop_btn.clicked.connect(self._on_stop)
        self.restart_btn.clicked.connect(self._on_restart)
        self.open_btn.clicked.connect(self._open_webui)
        self.copy_api_btn.clicked.connect(
            lambda: self._copy_url(self.server.api_url)
        )
        self.instance_autostart_check.toggled.connect(self._on_instance_autostart_toggled)
        self.clear_log_btn.clicked.connect(self.log_output.clear)
        self.server_manager.add_listener(self._on_manager_event)

    def _on_manager_event(self, instance_id: str, event: str, data):
        if instance_id == self.current_id:
            self._server_signal.emit(event, data)

    def _on_instance_changed(self, instance_id: str):
        """Bascule vers une autre instance : vide les logs et rafraîchit."""
        self.current_id = instance_id
        self.log_output.clear()
        self._refresh_instance_controls()
        self._refresh_status()

    def _refresh_instance_controls(self):
        """Recharge les contrôles (port, LAN, mode API, clé API) et les URLs
        pour l'instance actuellement affichée."""
        iid = self.current_id

        self.port_spin.blockSignals(True)
        self.port_spin.setValue(int(self.config.instance_value(iid, "port", 1412)))
        self.port_spin.blockSignals(False)

        self.lan_check.blockSignals(True)
        self.lan_check.setChecked(
            self.config.instance_value(iid, "host", "127.0.0.1") == "0.0.0.0"
        )
        self.lan_check.blockSignals(False)

        mode = self.config.instance_value(iid, "api_mode", "chat_completions")
        idx = self.api_mode_combo.findData(mode)
        if idx >= 0:
            self.api_mode_combo.blockSignals(True)
            self.api_mode_combo.setCurrentIndex(idx)
            self.api_mode_combo.blockSignals(False)

        self.port_label.setText(f"Port: {self.config.instance_value(iid, 'port', 1412)}")
        self.instance_autostart_check.blockSignals(True)
        self.instance_autostart_check.setChecked(
            bool(self.config.instance_value(iid, "autostart", False))
        )
        self.instance_autostart_check.blockSignals(False)
        self._refresh_urls()

    def _on_server_event_ui(self, event: str, data):
        if event == "started":
            self.status_indicator.setText("● Running")
            self.status_indicator.setStyleSheet("font-size: 16px; font-weight: bold; color: #34a853;")
            self.start_btn.setEnabled(False)
            self.stop_btn.setEnabled(True)
            self.restart_btn.setEnabled(True)
            self._refresh_status()
        elif event == "stopped":
            self.status_indicator.setText("● Stopped")
            self.status_indicator.setStyleSheet("font-size: 16px; font-weight: bold; color: #ea4335;")
            self.start_btn.setEnabled(True)
            self.stop_btn.setEnabled(False)
            self.restart_btn.setEnabled(False)
            self.pid_label.setText("PID: —")
            self.uptime_label.setText("Uptime: —")
            self.tps_label.setText("Decode: —")
            self.mem_label.setText("Memory: —")
            self.model_label.setText("Model: —")
            self.api_mode_label.setText(_("api_mode_label") + ": —")
        elif event == "adapter_started":
            self._refresh_api_mode_label()
        elif event == "adapter_stopped":
            self._refresh_api_mode_label()

    def _on_start(self):
        """Démarre le serveur avec le modèle sélectionné."""
        iid = self.current_id
        model_path = self.config.instance_value(iid, "last_model", "")
        mtp_path = self.config.instance_value(iid, "last_mtp_model", "")
        mmproj_path = self.config.instance_value(iid, "last_mmproj_model", "")
        if not model_path:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, "Warning",
                                "No model selected.\n"
                                "Go to the Configuration tab to choose one.")
            return
        self._save_model_port(model_path)
        try:
            success = self.server.start(model_path, mtp_path, mmproj_path)
            if not success:
                from PySide6.QtWidgets import QMessageBox
                msg = self.server.last_error or (
                    "Impossible de démarrer le serveur.\n"
                    "Un autre serveur est peut-être déjà en cours d'exécution.\n"
                    "Vérifiez dans l'onglet Server ou avec 'pgrep -a llama-server'."
                )
                QMessageBox.warning(self, "Erreur", msg)
        except FileNotFoundError as e:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.critical(self, "Erreur", str(e))
        except ValueError as e:
            # Arguments avancés malformés (ex: guillemet non fermé)
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.critical(self, "Erreur", str(e))

    def _on_stop(self):
        self.server.stop()

    def _on_restart(self):
        iid = self.current_id
        model_path = self.config.instance_value(iid, "last_model", "")
        mtp_path = self.config.instance_value(iid, "last_mtp_model", "")
        mmproj_path = self.config.instance_value(iid, "last_mmproj_model", "")
        self._save_model_port(model_path)
        self.server.restart(model_path, mtp_path, mmproj_path)

    def _save_model_port(self, model_path: str):
        """Sauvegarde le port courant de l'instance dans le profil du modèle."""
        if not model_path:
            return
        iid = self.current_id
        self.config.set_model_settings(model_path, {
            "port": int(self.config.instance_value(iid, "port", 1412)),
        })
        self.config.save()

    def _refresh_logs(self):
        if self.server.log_buffer:
            new_logs = list(self.server.log_buffer)
            self.server.log_buffer.clear()
            for line in new_logs:
                self.log_output.appendPlainText(line)
            # Scroller vers le bas
            scrollbar = self.log_output.verticalScrollBar()
            scrollbar.setValue(scrollbar.maximum())

    def _refresh_status(self):
        running = self.server.is_running
        # Synchroniser les boutons et l'indicateur avec L'INSTANCE AFFICHÉE
        self.start_btn.setEnabled(not running)
        self.stop_btn.setEnabled(running)
        self.restart_btn.setEnabled(running)
        if running:
            self.status_indicator.setText("● Running")
            self.status_indicator.setStyleSheet("font-size: 16px; font-weight: bold; color: #34a853;")
            self.uptime_label.setText(f"Uptime: {self.server.get_uptime_str()}")
            tps = self.server.tokens_per_sec
            prefill = self.server.last_prefill_s
            if tps > 0:
                tps_txt = f"Decode: {tps:.1f} t/s"
                if prefill > 0:
                    tps_txt += f" · Prefill: {prefill:.2f}s"
                self.tps_label.setText(tps_txt)
            else:
                self.tps_label.setText("Decode: —")
            mem = self.server.memory_mb
            self.mem_label.setText(f"Memory: {mem:.0f} MB" if mem else "Memory: —")
            self.pid_label.setText(f"PID: {self.server.pid}")
            model_path = self.config.instance_value(self.current_id, "last_model", "")
            self.model_label.setText(f"Model: {self.config.display_model_name(model_path) or '—'}")
            self.model_label.setToolTip(model_path)
        else:
            self.status_indicator.setText("● Stopped")
            self.status_indicator.setStyleSheet("font-size: 16px; font-weight: bold; color: #ea4335;")
            self.pid_label.setText("PID: —")
            self.uptime_label.setText("Uptime: —")
            self.tps_label.setText("Decode: —")
            self.mem_label.setText("Memory: —")
            self.model_label.setText("Model: —")
        self.profile_label.setText(_("rocmfpx_profile_used") + ": " + self.server.active_profile_label)
        model_path = self.config.instance_value(self.current_id, "last_model", "")
        self.api_rocm_combo.setEnabled(not self.config.is_ninfer_model(model_path))
        self._sync_api_rocm_combo()
        self._refresh_api_mode_label()

    def _refresh_api_mode_label(self):
        """Met à jour le label du mode API dans la barre d'état."""
        mode = self.config.instance_value(self.current_id, "api_mode", "chat_completions")
        if mode == "responses":
            adapter_on = self.server.adapter_running
            status = "🔄" if adapter_on else "⏸️"
            self.api_mode_label.setText(f"{_('api_mode_responses')} {status}")
        else:
            self.api_mode_label.setText(_("api_mode_chat"))

    def _toggle_log_size(self):
        """Bascule entre vue normale et logs maximisés (×2)."""
        total = self.splitter.height()
        if self._log_maximized:
            # Restaurer
            self.splitter.setSizes(self._log_normal_sizes)
            self.maximize_log_btn.setText("Maximize")
            self._log_maximized = False
        else:
            # Sauvegarder tailles normales
            self._log_normal_sizes = self.splitter.sizes()
            # Doubler la hauteur des logs
            log_h = self._log_normal_sizes[1] * 2
            self.splitter.setSizes([max(80, total - log_h), log_h])
            self.maximize_log_btn.setText("Restore")
            self._log_maximized = True

    def _toggle_fullscreen_logs(self):
        """Bascule entre vue normale et logs en plein écran."""
        if not hasattr(self, '_log_fullscreen'):
            self._log_fullscreen = False
        if self._log_fullscreen:
            # Restaurer
            self.splitter.widget(0).setVisible(True)
            if hasattr(self, '_log_fs_normal_sizes'):
                self.splitter.setSizes(self._log_fs_normal_sizes)
            self.fullscreen_log_btn.setText("Full Screen")
            self._log_fullscreen = False
        else:
            # Plein écran
            self._log_fs_normal_sizes = self.splitter.sizes()
            self.splitter.widget(0).setVisible(False)
            self.fullscreen_log_btn.setText("Restore")
            self._log_fullscreen = True

    def _copy_url(self, url: str):
        QApplication.clipboard().setText(url)

    def _open_webui(self):
        import webbrowser
        webbrowser.open(self.server.api_url)

    def _on_port_changed(self, port: int):
        """Met à jour le port de l'instance."""
        self.config.set_instance_value(self.current_id, "port", port)
        self.config.save()
        self.port_label.setText(f"Port: {port}")
        self._refresh_urls()

    def _on_instance_autostart_toggled(self, checked: bool):
        """Mémorise le démarrage automatique de l'instance affichée."""
        iid = self.current_id
        self.config.set_instance_value(iid, "autostart", checked)
        self.config.save()
        if not checked:
            return

        port = int(self.config.instance_value(iid, "port", 1412))
        conflicts = [
            other for other in self.config.autostart_instance_ids()
            if other != iid
            and int(self.config.instance_value(other, "port", 1412)) == port
        ]
        if conflicts:
            from PySide6.QtWidgets import QMessageBox
            names = ", ".join(
                self.config.instance_value(o, "name", f"Instance {o}") for o in conflicts
            )
            QMessageBox.warning(
                self, _("warning"),
                f"{names} utilise déjà le port {port}.\n"
                "Une seule instance par port peut démarrer automatiquement "
                "(la première de la liste l'emporte)."
            )

    def _on_lan_toggled(self, enabled: bool):
        """Active/désactive l'accès réseau local."""
        host = "0.0.0.0" if enabled else "127.0.0.1"
        self.config.set_instance_value(self.current_id, "host", host)
        self.config.save()
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.information(
            self, "Server restart required",
            f"LAN access {'enabled' if enabled else 'disabled'}.\n"
            "Restart the server for the change to take effect."
        )

    def _on_api_mode_changed(self, index: int):
        """Met à jour le mode API (chat_completions / responses)."""
        mode = self.api_mode_combo.itemData(index)
        self.config.set_instance_value(self.current_id, "api_mode", mode)
        self.config.save()
        self._refresh_urls()
        self._refresh_api_mode_label()

    def _refresh_urls(self):
        """Met à jour tous les labels d'URLs affichés."""
        url_map = {
            "Chat Completions": self.server.api_chat_url,
            "Responses": self.server.api_responses_url,
            "Completions": self.server.api_completions_url,
            "Embeddings": self.server.api_embeddings_url,
            "Health": self.server.api_health_url,
            "Web Interface": self.server.api_url,
        }
        for label, url in url_map.items():
            if label in self._url_labels:
                self._url_labels[label].setText(url)

    # ------------------------------------------------------------------
    # Sélecteur de version ROCmFPX dans API Endpoints
    # ------------------------------------------------------------------

    def _populate_api_rocm_combo(self):
        """Remplit le sélecteur de profil ROCmFPX avec les profils disponibles."""
        self.api_rocm_combo.blockSignals(True)
        self.api_rocm_combo.clear()
        profiles = self.config.get("rocmfpx_profiles", {})
        model_path = self.config.instance_value(self.current_id, "last_model", "")
        active = self.config.get_model_setting(model_path, "rocmfpx_active_profile", "charlie-main")
        for pid, info in profiles.items():
            label = info.get("label", pid)
            self.api_rocm_combo.addItem(label, pid)
            if pid == active:
                self.api_rocm_combo.setCurrentIndex(self.api_rocm_combo.count() - 1)
        self.api_rocm_combo.blockSignals(False)

    def _sync_api_rocm_combo(self):
        """Synchronise le combo avec la config (sans déclencher d'événement)."""
        model_path = self.config.instance_value(self.current_id, "last_model", "")
        active = self.config.get_model_setting(model_path, "rocmfpx_active_profile", "charlie-main")
        for i in range(self.api_rocm_combo.count()):
            if self.api_rocm_combo.itemData(i) == active:
                if self.api_rocm_combo.currentIndex() != i:
                    self.api_rocm_combo.blockSignals(True)
                    self.api_rocm_combo.setCurrentIndex(i)
                    self.api_rocm_combo.blockSignals(False)
                return

    def _on_api_rocm_profile_changed(self, index: int):
        """Callback quand l'utilisateur change la version ROCmFPX dans API Endpoints.
        Sauvegarde dans le profil du modèle si un modèle est sélectionné."""
        if index < 0:
            return
        new_profile = self.api_rocm_combo.itemData(index)
        model_path = self.config.instance_value(self.current_id, "last_model", "")
        current = self.config.get_model_setting(model_path, "rocmfpx_active_profile", "charlie-main")
        if new_profile == current:
            return

        if model_path:
            self.config.set_model_settings(model_path, {"rocmfpx_active_profile": new_profile})
        else:
            self.config.set("rocmfpx_active_profile", new_profile)
        self.config.save()
        # Mettre à jour le label dans la barre de statut
        self.profile_label.setText(_("rocmfpx_profile_used") + ": " + self.server.active_profile_label)
