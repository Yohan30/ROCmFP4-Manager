"""Barre de sélection d'instance (serveur) partagée entre les onglets."""

from pathlib import Path

from PySide6.QtWidgets import (
    QWidget, QHBoxLayout, QLabel, QTabBar, QPushButton, QSizePolicy
)
from PySide6.QtCore import Qt, Signal, QSize
from PySide6.QtGui import QIcon

from src.utils.config import Config

ASSETS_DIR = Path(__file__).parent.parent.parent / "assets"


class InstanceBar(QWidget):
    """Sélecteur d'instance (onglets) + bouton d'ajout."""

    instance_changed = Signal(str)   # nouvelle instance sélectionnée
    add_requested = Signal()         # l'utilisateur demande l'ajout d'une instance
    remove_requested = Signal(str)   # l'utilisateur demande la suppression d'une instance

    def __init__(self, config: Config, current_id: str = "1"):
        super().__init__()
        self.config = config
        self._current_id = current_id

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        layout.addWidget(QLabel("Instance:"))
        self.tabs = QTabBar()
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setElideMode(Qt.ElideRight)
        self.tabs.setMinimumHeight(30)
        # Les noms d'instance sont longs : la barre doit pouvoir rétrécir et
        # passer en flèches de défilement au lieu de pousser la fenêtre.
        self.tabs.setMinimumWidth(120)
        # Ignored : la barre accepte toute la largeur restante et rétrécit
        # jusqu'à son minimum, sinon ses onglets poussent la fenêtre.
        self.tabs.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.tabs.currentChanged.connect(self._on_changed)
        layout.addWidget(self.tabs, 1)

        self.add_btn = QPushButton(" Add")
        self.add_btn.setIcon(QIcon(str(ASSETS_DIR / "add.png")))
        self.add_btn.setIconSize(QSize(18, 18))
        self.add_btn.setMinimumHeight(30)
        self.add_btn.setToolTip("Add a new server instance")
        self.add_btn.clicked.connect(self._on_add)
        layout.addWidget(self.add_btn, 0)

        self.close_btn = QPushButton()
        self.close_btn.setIcon(QIcon(str(ASSETS_DIR / "close.png")))
        self.close_btn.setIconSize(QSize(16, 16))
        self.close_btn.setMinimumHeight(30)
        self.close_btn.setFixedWidth(34)
        self.close_btn.setToolTip("Supprimer l'instance sélectionnée")
        self.close_btn.clicked.connect(self._on_close_clicked)
        layout.addWidget(self.close_btn, 0)

        layout.addSpacing(16)

        self.rebuild()

    def rebuild(self):
        """Reconstruit les onglets des instances depuis la config."""
        current = self._current_id
        self.tabs.blockSignals(True)
        while self.tabs.count():
            self.tabs.removeTab(0)
        for iid in self.config.instance_ids():
            inst = self.config.get_instance(iid)
            name = inst.get("name") or f"Instance {iid}"
            port = inst.get("port", "")
            model = Path(inst.get("last_model", "")).name if inst.get("last_model") else ""
            idx = self.tabs.addTab(name)
            self.tabs.setTabData(idx, iid)
            tooltip = f"{name} (port {port})"
            if model:
                tooltip += f" — {model}"
            self.tabs.setTabToolTip(idx, tooltip)
        idx = self._find_index(current)
        if idx >= 0:
            self.tabs.setCurrentIndex(idx)
        self.tabs.blockSignals(False)

    def _find_index(self, instance_id: str) -> int:
        for i in range(self.tabs.count()):
            if self.tabs.tabData(i) == instance_id:
                return i
        return -1

    def current_id(self):
        idx = self.tabs.currentIndex()
        if idx < 0:
            return None
        return self.tabs.tabData(idx)

    def set_current(self, instance_id: str):
        self._current_id = instance_id
        idx = self._find_index(instance_id)
        if idx >= 0:
            self.tabs.blockSignals(True)
            self.tabs.setCurrentIndex(idx)
            self.tabs.blockSignals(False)

    def _on_changed(self, index):
        if index < 0:
            return
        new_id = self.tabs.tabData(index)
        if new_id != self._current_id:
            self._current_id = new_id
            self.instance_changed.emit(new_id)

    def _on_close_clicked(self):
        iid = self.current_id()
        if iid:
            self.remove_requested.emit(iid)

    def _on_add(self):
        self.add_requested.emit()
