"""Onglet « API keys » : clés nommées, globales à tous les serveurs.

Le moteur n'accepte qu'une clé unique et anonyme ; cet onglet gère à la place
une liste de clés nommées, valables quel que soit le modèle chargé. La
validation est faite par l'adaptateur Responses (port du serveur + 1).
"""

import socket

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QAbstractItemView, QCheckBox, QDialog, QGroupBox,
    QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
    QScrollArea, QFrame
)

from src.core.api_keys import ApiKeyStore
from src.ui.theme import card_header
from src.utils.config import Config
from src.utils.i18n import _


def _local_ip() -> str:
    """IP locale visible depuis le réseau (quand le serveur écoute en 0.0.0.0)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def _copy(widget, value: str, button=None):
    """Copie dans le presse-papiers et confirme visuellement sur le bouton."""
    QApplication.clipboard().setText(value or "")
    if button is None:
        return
    original = button.text()
    button.setText(_("api_keys_copied"))
    QTimer.singleShot(1500, lambda: button.setText(original))


class KeyAccessDialog(QDialog):
    """Récapitulatif après création : la clé et l'URL, chacune copiable."""

    def __init__(self, parent, name: str, key: str, url: str):
        super().__init__(parent)
        self.setWindowTitle(_("api_keys_created_title"))
        self.setMinimumWidth(620)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        title = QLabel(_("api_keys_created_title"))
        title.setStyleSheet("font-weight: 700;")
        layout.addWidget(title)

        note = QLabel(_("api_keys_created_note").format(name=name))
        note.setWordWrap(True)
        note.setStyleSheet("color: #9698a3;")
        layout.addWidget(note)

        layout.addLayout(self._copy_row(_("api_keys_col_key"), key))
        layout.addLayout(self._copy_row(_("api_keys_url_label"), url))

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        close_btn = QPushButton(_("close"))
        close_btn.clicked.connect(self.accept)
        buttons.addWidget(close_btn)
        layout.addLayout(buttons)

    def _copy_row(self, label: str, value: str) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        caption = QLabel(label)
        caption.setMinimumWidth(190)
        row.addWidget(caption)
        field = QLineEdit(value)
        field.setReadOnly(True)
        field.setCursorPosition(0)
        row.addWidget(field, 1)
        copy_btn = QPushButton(_("api_keys_copy"))
        copy_btn.clicked.connect(lambda: _copy(self, value, copy_btn))
        row.addWidget(copy_btn)
        return row


def _mask(key: str) -> str:
    tail = key[-4:] if len(key) > 4 else ""
    return f"sk-{'•' * 10}{tail}"


class ApiKeysTab(QWidget):
    """Gestion des clés API nommées (globales)."""

    COL_NAME, COL_KEY, COL_CREATED, COL_STATE, COL_USED = range(5)

    def __init__(self, config: Config):
        super().__init__()
        self.config = config
        self.store = ApiKeyStore(config)
        self._reveal = False
        self._build()
        self.reload()

    # -- construction -----------------------------------------------------
    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        content = QWidget()
        scroll.setWidget(content)
        outer.addWidget(scroll)

        layout = QVBoxLayout(content)
        layout.setContentsMargins(16, 14, 20, 18)
        layout.setSpacing(16)

        # --- activation globale
        access = QGroupBox()
        access.setProperty("plain", True)
        access_layout = QVBoxLayout(access)
        access_layout.setSpacing(8)
        access_layout.addWidget(card_header(_("api_keys_access"), "🔑"))

        self.enable_check = QCheckBox(_("api_keys_enable"))
        self.enable_check.toggled.connect(self._on_enabled_toggled)
        access_layout.addWidget(self.enable_check)

        hint = QLabel(_("api_keys_hint"))
        hint.setWordWrap(True)
        hint.setProperty("hint", True)
        hint.setStyleSheet("color: #8b93a7;")
        access_layout.addWidget(hint)
        layout.addWidget(access)

        # --- URL à mettre dans le client (adaptateur = port du serveur + 1)
        url_group = QGroupBox()
        url_group.setProperty("plain", True)
        url_layout = QVBoxLayout(url_group)
        url_layout.setSpacing(8)
        url_layout.addWidget(card_header(_("api_keys_access_card"), "🌐"))
        url_row = QHBoxLayout()
        url_row.setSpacing(8)
        url_row.addWidget(QLabel(_("api_keys_url_label")))
        self.url_field = QLineEdit()
        self.url_field.setReadOnly(True)
        url_row.addWidget(self.url_field, 1)
        self.url_copy_btn = QPushButton(_("api_keys_copy"))
        self.url_copy_btn.clicked.connect(
            lambda: _copy(self, self.url_field.text(), self.url_copy_btn))
        url_row.addWidget(self.url_copy_btn)
        url_layout.addLayout(url_row)
        layout.addWidget(url_group)

        # --- liste des clés
        keys_group = QGroupBox()
        keys_group.setProperty("plain", True)
        keys_layout = QVBoxLayout(keys_group)
        keys_layout.setSpacing(10)
        keys_layout.addWidget(card_header(_("api_keys_list"), "🗝"))

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels([
            _("api_keys_col_name"), _("api_keys_col_key"), _("api_keys_col_created"),
            _("api_keys_col_state"), _("api_keys_col_used"),
        ])
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(self.COL_NAME, QHeaderView.Stretch)
        for column in (self.COL_KEY, self.COL_CREATED, self.COL_STATE, self.COL_USED):
            header.setSectionResizeMode(column, QHeaderView.ResizeToContents)
        self.table.setMinimumHeight(200)
        keys_layout.addWidget(self.table)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.new_btn = QPushButton(_("api_keys_new"))
        self.new_btn.setProperty("accent", True)
        self.new_btn.clicked.connect(self._on_new)
        buttons.addWidget(self.new_btn)

        self.reveal_btn = QPushButton(_("api_keys_reveal"))
        self.reveal_btn.setCheckable(True)
        self.reveal_btn.toggled.connect(self._on_reveal)
        buttons.addWidget(self.reveal_btn)

        self.copy_btn = QPushButton(_("api_keys_copy"))
        self.copy_btn.clicked.connect(self._on_copy)
        buttons.addWidget(self.copy_btn)

        self.rename_btn = QPushButton(_("api_keys_rename"))
        self.rename_btn.clicked.connect(self._on_rename)
        buttons.addWidget(self.rename_btn)

        self.toggle_btn = QPushButton(_("api_keys_disable"))
        self.toggle_btn.clicked.connect(self._on_toggle_state)
        buttons.addWidget(self.toggle_btn)

        self.delete_btn = QPushButton(_("api_keys_delete"))
        self.delete_btn.clicked.connect(self._on_delete)
        buttons.addWidget(self.delete_btn)

        buttons.addStretch(1)
        keys_layout.addLayout(buttons)
        layout.addWidget(keys_group)
        layout.addStretch(1)

    def access_url(self) -> str:
        """URL de base de l'adaptateur (instance active, sinon la première)."""
        ids = self.config.instance_ids()
        chosen = next((i for i in ids if self.config.instance_value(i, "active", False)),
                      ids[0] if ids else "1")
        port = int(self.config.instance_value(chosen, "port", 1412)) + 1
        host = self.config.instance_value(chosen, "host", "127.0.0.1") or "127.0.0.1"
        if host in ("0.0.0.0", "::", "*"):
            host = _local_ip()
        return f"http://{host}:{port}/v1"

    # -- données ----------------------------------------------------------
    def reload(self):
        self.enable_check.blockSignals(True)
        self.enable_check.setChecked(self.store.enabled)
        self.enable_check.blockSignals(False)

        keys = self.store.keys()
        self.table.setRowCount(len(keys))
        for row, entry in enumerate(keys):
            name_item = QTableWidgetItem(entry.get("name") or "—")
            name_item.setData(Qt.UserRole, entry.get("id", ""))
            self.table.setItem(row, self.COL_NAME, name_item)

            key_value = str(entry.get("key", ""))
            self.table.setItem(row, self.COL_KEY,
                               QTableWidgetItem(key_value if self._reveal else _mask(key_value)))
            self.table.setItem(row, self.COL_CREATED, QTableWidgetItem(entry.get("created", "")))
            enabled = entry.get("enabled", True)
            state_item = QTableWidgetItem(_("api_keys_state_on") if enabled
                                          else _("api_keys_state_off"))
            self.table.setItem(row, self.COL_STATE, state_item)
            used = self.store.last_used(entry.get("id", ""))
            self.table.setItem(row, self.COL_USED,
                               QTableWidgetItem(_("api_keys_never") if not used
                                                else _("api_keys_used_this_session")))

        self.url_field.setText(self.access_url())

        has_rows = bool(keys)
        for button in (self.reveal_btn, self.copy_btn, self.rename_btn,
                       self.toggle_btn, self.delete_btn):
            button.setEnabled(has_rows)
        self._update_hint_state()

    def _update_hint_state(self):
        active = len(self.store.active_keys())
        self.enable_check.setText(_("api_keys_enable"))
        self.enable_check.setToolTip(
            _("api_keys_active_count").format(count=active, total=len(self.store.keys())))

    def _selected_id(self) -> str:
        row = self.table.currentRow()
        if row < 0:
            return ""
        item = self.table.item(row, self.COL_NAME)
        return item.data(Qt.UserRole) if item else ""

    # -- actions ----------------------------------------------------------
    def _on_enabled_toggled(self, checked: bool):
        self.store.set_enabled(checked)
        self._update_hint_state()

    def _on_reveal(self, checked: bool):
        self._reveal = checked
        self.reload()

    def _on_new(self):
        name, ok = QInputDialog.getText(self, _("api_keys_new"),
                                        _("api_keys_name_prompt"))
        if not ok:
            return
        entry = self.store.add(name)
        self.reload()
        KeyAccessDialog(self, entry["name"], entry["key"], self.access_url()).exec()

    def _on_copy(self):
        key_id = self._selected_id()
        for entry in self.store.keys():
            if entry.get("id") == key_id:
                QApplication.clipboard().setText(entry.get("key", ""))
                break

    def _on_rename(self):
        key_id = self._selected_id()
        if not key_id:
            return
        current = next((e.get("name", "") for e in self.store.keys()
                        if e.get("id") == key_id), "")
        name, ok = QInputDialog.getText(self, _("api_keys_rename"),
                                        _("api_keys_name_prompt"), text=current)
        if ok and name.strip():
            self.store.update(key_id, name=name.strip()[:60])
            self.reload()

    def _on_toggle_state(self):
        key_id = self._selected_id()
        if not key_id:
            return
        for entry in self.store.keys():
            if entry.get("id") == key_id:
                self.store.update(key_id, enabled=not entry.get("enabled", True))
                break
        self.reload()

    def _on_delete(self):
        key_id = self._selected_id()
        if not key_id:
            return
        name = next((e.get("name", "") for e in self.store.keys()
                     if e.get("id") == key_id), "")
        answer = QMessageBox.question(
            self, _("api_keys_delete"),
            _("api_keys_delete_confirm").format(name=name))
        if answer == QMessageBox.Yes:
            self.store.remove(key_id)
            self.reload()
