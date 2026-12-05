"""Onglet Chat — interface inspirée du client Hermès (design 2026)."""

import json
import time
import re as _re
import html as _html
from pathlib import Path

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QTextEdit, QScrollArea, QFrame, QSplitter, QListWidget,
    QListWidgetItem, QComboBox, QMessageBox, QApplication,
    QDoubleSpinBox, QSpinBox, QSizePolicy,
    QStyledItemDelegate, QProxyStyle, QStyle, QStyleOptionViewItem,
)
from PySide6.QtCore import Qt, QTimer, QThread, Signal, QSize, QObject, QEvent
from PySide6.QtGui import QIcon, QTextDocument, QAbstractTextDocumentLayout, QPalette

from src.utils.config import Config
from src.core.server_manager import ServerManager

# ── Design system Hermès (thème sombre) ────────────────────────────────
BG_PRIMARY   = "#08080c"
BG_SECONDARY = "#0f0f17"
BG_TERTIARY  = "#161625"
BG_INPUT     = "#12121f"
TEXT_PRIMARY   = "#f0f0f5"
TEXT_SECONDARY = "#9898b0"
TEXT_MUTED     = "#5e5e78"
BORDER       = "rgba(255,255,255,0.06)"
ACCENT       = "#7c5cf0"
ACCENT_HOVER = "#9477ff"
ACCENT_LIGHT = "rgba(124,92,240,0.12)"
BUBBLE_SENT  = "#1e1a3a"
SUCCESS      = "#34d399"
ERROR        = "#f87171"
WARN         = "#fbbf24"

CHAT_QSS = f"""
QWidget#chatRoot {{ background-color: {BG_SECONDARY}; }}
QFrame#sidebar {{ background-color: {BG_PRIMARY}; border-right: 1px solid {BORDER}; }}
QLabel {{ color: {TEXT_PRIMARY}; }}
QLabel#muted {{ color: {TEXT_MUTED}; }}
QListWidget {{ background-color: transparent; border: none; color: {TEXT_SECONDARY}; outline: none; }}
QListWidget::item {{ padding: 8px 10px; border-radius: 8px; }}
QListWidget::item:hover {{ background-color: {BG_TERTIARY}; }}
QListWidget::item:selected {{ background-color: {ACCENT_LIGHT}; color: {ACCENT}; }}
QPushButton {{ background-color: {BG_TERTIARY}; color: {TEXT_PRIMARY}; border: 1px solid {BORDER}; border-radius: 8px; padding: 6px 12px; }}
QPushButton:hover {{ background-color: #1e1e32; border-color: rgba(255,255,255,0.12); }}
QPushButton:disabled {{ color: {TEXT_MUTED}; }}
QPushButton#primaryBtn {{ background-color: {ACCENT}; border: none; color: #ffffff; font-weight: 600; }}
QPushButton#primaryBtn:hover {{ background-color: {ACCENT_HOVER}; }}
QPushButton#flatBtn {{ background-color: transparent; border: none; }}
QPushButton#flatBtn:hover {{ background-color: {BG_TERTIARY}; }}
QComboBox {{ background-color: {BG_TERTIARY}; color: {TEXT_PRIMARY}; border: 1px solid {BORDER}; border-radius: 8px; padding: 4px 8px; }}
QTextEdit, QLineEdit {{ background-color: {BG_INPUT}; color: {TEXT_PRIMARY}; border: 1px solid {BORDER}; border-radius: 8px; padding: 6px; }}
QScrollArea {{ border: none; }}
"""

# Fichier de persistance des conversations
CHAT_DATA_PATH = Path.home() / ".config" / "rocmfp4-manager" / "chat.json"
ASSETS_DIR = Path(__file__).parent.parent.parent / "assets"


class RichTextDelegate(QStyledItemDelegate):
    """Rend les items du combo en HTML (permet « Instance N » en gras)."""

    def paint(self, painter, option, index):
        text = index.data(Qt.DisplayRole)
        if not text:
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        widget = opt.widget
        style = widget.style() if widget else QApplication.style()
        style.drawControl(QStyle.CE_ItemViewItem, opt, painter, widget)

        doc = QTextDocument()
        doc.setDefaultFont(opt.font)
        doc.setHtml(str(text))
        painter.save()
        painter.translate(opt.rect.left(), opt.rect.top())
        painter.setClipRect(0, 0, opt.rect.width(), opt.rect.height())
        ctx = QAbstractTextDocumentLayout.PaintContext()
        color = (opt.palette.highlightedText().color()
                 if (opt.state & QStyle.State_Selected)
                 else opt.palette.text().color())
        ctx.palette.setColor(QPalette.Text, color)
        doc.documentLayout().draw(painter, ctx)
        painter.restore()

    def sizeHint(self, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        doc = QTextDocument()
        doc.setDefaultFont(opt.font)
        doc.setHtml(str(opt.text))
        return QSize(int(doc.idealWidth()) + 8, int(doc.size().height()) + 4)


class RichTextComboStyle(QProxyStyle):
    """Rend le libellé fermé du combo en HTML (Instance N en gras)."""

    def drawItemText(self, painter, rect, flags, palette, enabled, text, textRole):
        if isinstance(text, str) and "<b>" in text:
            doc = QTextDocument()
            doc.setHtml(text)
            painter.save()
            y = rect.top() + max(0, (rect.height() - int(doc.size().height())) // 2)
            painter.translate(rect.left(), y)
            painter.setClipRect(0, 0, rect.width(), rect.height())
            doc.drawContents(painter)
            painter.restore()
            return
        super().drawItemText(painter, rect, flags, palette, enabled, text, textRole)


class HoverMessage(QWidget):
    """Message assistant : footer (tk/s · heure · copier) visible en
    permanence sur le dernier message, sinon affiché au survol."""

    def __init__(self):
        super().__init__()
        self._footer_widget = None
        self._pinned = False

    def set_footer_widget(self, w):
        self._footer_widget = w

    def set_pinned(self, pinned: bool):
        self._pinned = pinned
        if self._footer_widget is not None:
            self._footer_widget.setVisible(pinned)

    def enterEvent(self, event):
        if self._footer_widget is not None and not self._pinned:
            self._footer_widget.setVisible(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self._footer_widget is not None and not self._pinned:
            self._footer_widget.setVisible(False)
        super().leaveEvent(event)


class HoverReveal(QObject):
    """Révèle un bouton au survol d'une cible et le masque quand la souris s'en va."""

    def __init__(self, button, target):
        super().__init__()
        self._button = button
        self._target = target
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._hide)

    def _show(self):
        self._timer.stop()
        self._button.setVisible(True)

    def _hide(self):
        if not self._target.underMouse() and not self._button.underMouse():
            self._button.setVisible(False)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Enter:
            self._show()
        elif event.type() == QEvent.Leave:
            self._timer.start()
        return False


class LLMRequestThread(QThread):
    """Thread streaming Chat Completions : sépare contenu / raisonnement."""
    token_received = Signal(str)
    thinking_received = Signal(str)
    finished = Signal(str, int, float)   # full_text, tokens, tokens/s
    error = Signal(str)

    def __init__(self, url: str, payload: dict, api_key: str = ""):
        super().__init__()
        self.url = url
        self.payload = payload
        self.api_key = api_key
        self._stop_flag = False

    def stop(self):
        self._stop_flag = True

    def run(self):
        import requests
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        full = ""
        start = time.time()
        usage = None
        try:
            response = requests.post(
                self.url, json=self.payload, headers=headers, stream=True, timeout=300
            )
            response.raise_for_status()

            for line in response.iter_lines(decode_unicode=True):
                if self._stop_flag:
                    response.close()
                    break
                if not line or not line.startswith("data: "):
                    continue
                data_str = line[6:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    data = json.loads(data_str)
                    if data.get("usage"):
                        usage = data["usage"]
                    choices = data.get("choices", [])
                    if choices:
                        delta = choices[0].get("delta", {})
                        content = delta.get("content") or ""
                        reasoning = ""
                        for k, v in delta.items():
                            if k == "content":
                                continue
                            if isinstance(v, str) and v and ("reason" in k.lower() or "think" in k.lower()):
                                reasoning += v
                        if reasoning:
                            self.thinking_received.emit(reasoning)
                        if content:
                            full += content
                            self.token_received.emit(content)
                except json.JSONDecodeError:
                    pass

            elapsed = time.time() - start
            completion = (usage or {}).get("completion_tokens", 0)
            tokens = completion or (max(1, int(len(full) / 4)) if full else 0)
            tps = tokens / elapsed if elapsed > 0 else 0.0
            self.finished.emit(full, tokens, tps)
        except Exception as e:
            self.error.emit(str(e))


class ResponsesRequestThread(QThread):
    """Thread streaming Responses API : contenu + raisonnement."""
    token_received = Signal(str)
    thinking_received = Signal(str)
    finished = Signal(str, int, float)
    error = Signal(str)
    response_id_received = Signal(str)

    def __init__(self, url: str, payload: dict, api_key: str = ""):
        super().__init__()
        self.url = url
        self.payload = payload
        self.api_key = api_key
        self._stop_flag = False

    def stop(self):
        self._stop_flag = True

    def run(self):
        import requests
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        full = ""
        start = time.time()
        usage = None
        try:
            response = requests.post(
                self.url, json=self.payload, headers=headers, stream=True, timeout=300
            )
            response.raise_for_status()

            current_event = None
            for line in response.iter_lines(decode_unicode=True):
                if self._stop_flag:
                    response.close()
                    break
                if not line:
                    continue
                if line.startswith("event: "):
                    current_event = line[7:].strip()
                    continue
                if line.startswith("data: "):
                    data_str = line[6:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        data = json.loads(data_str)
                    except json.JSONDecodeError:
                        current_event = None
                        continue

                    if current_event == "response.created":
                        resp_id = data.get("response", {}).get("id", "")
                        if resp_id:
                            self.response_id_received.emit(resp_id)
                    elif current_event in ("response.reasoning_text.delta", "response.reasoning_summary_text.delta"):
                        delta = data.get("delta", "")
                        if delta:
                            self.thinking_received.emit(delta)
                    elif current_event == "response.output_text.delta":
                        delta = data.get("delta", "")
                        if delta:
                            full += delta
                            self.token_received.emit(delta)
                    elif current_event == "response.completed":
                        u = data.get("response", {}).get("usage")
                        if u:
                            usage = u
                        break

                    current_event = None

            elapsed = time.time() - start
            completion = (usage or {}).get("completion_tokens", 0)
            tokens = completion or (max(1, int(len(full) / 4)) if full else 0)
            tps = tokens / elapsed if elapsed > 0 else 0.0
            self.finished.emit(full, tokens, tps)
        except Exception as e:
            self.error.emit(str(e))


class ChatTab(QWidget):
    """Interface de chat inspirée du client Hermès."""

    def __init__(self, config: Config, server_manager: ServerManager):
        super().__init__()
        self.config = config
        self.server_manager = server_manager
        self.current_id = "1"

        self._conversations = {}   # id -> {"title": str, "messages": list}
        self._conv_order = []
        self._current_conv = None
        self._current_thread = None
        self._response_buffer = ""
        self._thinking_buffer = ""
        self._last_assistant_widget = None
        self.thinking_enabled = True
        self._input_history = []       # messages envoyés (navigation ↑/↓)
        self._input_history_index = -1
        self._input_draft = ""         # brouillon en cours pendant la navigation
        self._pinned_widget = None     # dernier message au footer toujours visible

        self.setObjectName("chatRoot")
        self.setStyleSheet(CHAT_QSS)
        self._setup_ui()
        self._load_state()
        self._populate_providers()
        self._update_header()
        self._update_thinking_btn()

    @property
    def server(self):
        return self.server_manager.controller(self.current_id)

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        splitter = QSplitter(Qt.Horizontal)

        # ── Sidebar : conversations ──
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(230)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(8, 12, 8, 8)
        side_layout.setSpacing(8)

        title = QLabel("💬 Conversations")
        title.setStyleSheet(f"font-size: 13px; font-weight: 700; color: {TEXT_PRIMARY};")
        side_layout.addWidget(title)

        self.new_chat_btn = QPushButton("➕ Nouveau chat")
        self.new_chat_btn.setObjectName("primaryBtn")
        self.new_chat_btn.clicked.connect(self._new_conversation)
        side_layout.addWidget(self.new_chat_btn)

        self.history_list = QListWidget()
        self.history_list.itemClicked.connect(self._on_conversation_clicked)
        side_layout.addWidget(self.history_list, 1)

        splitter.addWidget(sidebar)

        # ── Zone de chat ──
        chat_widget = QWidget()
        chat_layout = QVBoxLayout(chat_widget)
        chat_layout.setContentsMargins(0, 0, 0, 0)
        chat_layout.setSpacing(0)

        # Header
        header = QFrame()
        header.setStyleSheet(f"background-color: {BG_SECONDARY}; border-bottom: 1px solid {BORDER};")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(12, 6, 12, 6)

        self.header_provider = QLabel("🤖 Instance 1")
        self.header_provider.setStyleSheet(f"color: {ACCENT}; font-size: 11px; font-weight: 700;")
        header_layout.addWidget(self.header_provider)

        header_layout.addStretch(1)

        self.chat_status = QLabel("🔴 Hors ligne")
        self.chat_status.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        header_layout.addWidget(self.chat_status)

        self.reset_btn = QPushButton("🔄 Reset")
        self.reset_btn.setObjectName("flatBtn")
        self.reset_btn.setToolTip("Réinitialiser la conversation")
        self.reset_btn.clicked.connect(self._reset_conversation)
        header_layout.addWidget(self.reset_btn)

        chat_layout.addWidget(header)

        # Messages
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.messages_container = QWidget()
        self.messages_layout = QVBoxLayout(self.messages_container)
        self.messages_layout.setAlignment(Qt.AlignTop)
        self.messages_layout.setSpacing(12)
        self.messages_layout.setContentsMargins(20, 16, 20, 16)
        self.scroll_area.setWidget(self.messages_container)
        chat_layout.addWidget(self.scroll_area, 1)

        # Prompt système (expandable)
        self.system_prompt_edit = QTextEdit()
        self.system_prompt_edit.setPlaceholderText("Prompt système (optionnel)...")
        self.system_prompt_edit.setMaximumHeight(80)
        self.system_prompt_edit.setVisible(False)
        chat_layout.addWidget(self.system_prompt_edit)

        # Barre de saisie
        input_frame = QFrame()
        input_frame.setStyleSheet(f"background-color: {BG_SECONDARY}; border-top: 1px solid {BORDER};")
        input_layout = QVBoxLayout(input_frame)
        input_layout.setContentsMargins(12, 8, 12, 10)
        input_layout.setSpacing(6)

        # Ligne 1 : instance / modèle (1/3 de la largeur, alignée à gauche) + cerveau
        model_row = QHBoxLayout()
        model_row.setSpacing(8)

        self.provider_combo = QComboBox()
        self.provider_combo.setMinimumHeight(30)
        self.provider_combo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.provider_combo.setItemDelegate(RichTextDelegate(self.provider_combo))
        self.provider_combo.setStyle(RichTextComboStyle())
        self.provider_combo.currentIndexChanged.connect(self._on_provider_changed)
        model_row.addWidget(self.provider_combo, 1)

        self.thinking_btn = QPushButton()
        self.thinking_btn.setCheckable(True)
        self.thinking_btn.setChecked(True)
        self.thinking_btn.setFixedSize(26, 26)
        self.thinking_btn.setToolTip("Activer/désactiver l'affichage du raisonnement (thinking)")
        self.thinking_btn.setStyleSheet(
            "QPushButton { background: transparent; border: none; }"
            "QPushButton:hover { background: transparent; border: none; }"
            "QPushButton:checked { background: transparent; border: none; }"
        )
        self.thinking_btn.toggled.connect(lambda _: self._update_thinking_btn())
        model_row.addWidget(self.thinking_btn, 0)
        model_row.addStretch(2)
        input_layout.addLayout(model_row)

        # Ligne 2 : paramètres + Système (à droite)
        params_row = QHBoxLayout()
        params_row.setSpacing(8)

        params_row.addWidget(QLabel("T:"))
        self.temp_spin = QDoubleSpinBox()
        self.temp_spin.setRange(0.0, 2.0)
        self.temp_spin.setSingleStep(0.05)
        self.temp_spin.setValue(0.7)
        self.temp_spin.setDecimals(2)
        self.temp_spin.setFixedWidth(76)
        params_row.addWidget(self.temp_spin)

        params_row.addWidget(QLabel("Max:"))
        self.max_tokens_spin = QSpinBox()
        self.max_tokens_spin.setRange(64, 32000)
        self.max_tokens_spin.setSingleStep(512)
        self.max_tokens_spin.setValue(4096)
        self.max_tokens_spin.setFixedWidth(80)
        params_row.addWidget(self.max_tokens_spin)

        params_row.addStretch(2)

        self.system_prompt_btn = QPushButton("📎 Système")
        self.system_prompt_btn.setObjectName("flatBtn")
        self.system_prompt_btn.setCheckable(True)
        self.system_prompt_btn.toggled.connect(lambda c: self.system_prompt_edit.setVisible(c))
        params_row.addWidget(self.system_prompt_btn, 0)

        input_layout.addLayout(params_row)

        input_row = QHBoxLayout()
        input_row.setSpacing(8)

        self.input_edit = QTextEdit()
        self.input_edit.setPlaceholderText("💬 Écrivez votre message...")
        self.input_edit.setFixedHeight(95)
        self.input_edit.setAcceptRichText(False)
        input_row.addWidget(self.input_edit, 1)

        self.send_btn = QPushButton("📤 Envoyer")
        self.send_btn.setObjectName("primaryBtn")
        self.send_btn.setProperty("accent", True)
        self.send_btn.clicked.connect(self._send_message)
        input_row.addWidget(self.send_btn)

        self.stop_btn = QPushButton("⏹")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self._stop_generation)
        input_row.addWidget(self.stop_btn)

        input_layout.addLayout(input_row)

        chat_layout.addWidget(input_frame)
        splitter.addWidget(chat_widget)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([230, 1050])

        layout.addWidget(splitter)

        self.input_edit.installEventFilter(self)

        self._status_timer = QTimer(self)
        self._status_timer.setInterval(2000)
        self._status_timer.timeout.connect(self._update_status)
        self._status_timer.start()

    def eventFilter(self, obj, event):
        if obj == self.input_edit and event.type() == event.Type.KeyPress:
            from PySide6.QtGui import QKeyEvent
            ke = QKeyEvent(event)
            if ke.key() == Qt.Key_Return and not ke.modifiers() & Qt.ShiftModifier:
                self._send_message()
                return True
            if ke.key() == Qt.Key_Up and not ke.modifiers():
                if self._input_history:
                    if self._input_history_index == len(self._input_history):
                        self._input_draft = self.input_edit.toPlainText()
                    if self._input_history_index > 0:
                        self._input_history_index -= 1
                        self.input_edit.setPlainText(self._input_history[self._input_history_index])
                    return True
            elif ke.key() == Qt.Key_Down and not ke.modifiers():
                if self._input_history_index < len(self._input_history) - 1:
                    self._input_history_index += 1
                    self.input_edit.setPlainText(self._input_history[self._input_history_index])
                elif self._input_history_index == len(self._input_history) - 1:
                    self._input_history_index = len(self._input_history)
                    self.input_edit.setPlainText(self._input_draft)
                return True
        return super().eventFilter(obj, event)

    # ── Providers / instances ─────────────────────────────────────────
    def _provider_label(self, iid):
        ctrl = self.server_manager.controller(iid)
        model = ctrl._model_name or self.config.display_model_name(
            self.config.instance_value(iid, "last_model", ""))
        if model.endswith(".gguf"):
            model = model[:-5]
        if len(model) > 44:
            model = model[:44] + "…"
        model = model or "aucun modèle"
        return f"<b>Instance {iid}</b> : {_html.escape(model)}"

    def _populate_providers(self):
        self.provider_combo.blockSignals(True)
        self.provider_combo.clear()
        for iid in self.server_manager.ids():
            self.provider_combo.addItem(self._provider_label(iid), iid)
        idx = self.provider_combo.findData(self.current_id)
        if idx >= 0:
            self.provider_combo.setCurrentIndex(idx)
        self.provider_combo.blockSignals(False)

    def _refresh_provider_labels(self):
        for i in range(self.provider_combo.count()):
            iid = self.provider_combo.itemData(i)
            if iid:
                self.provider_combo.setItemText(i, self._provider_label(iid))

    def _on_provider_changed(self, index):
        if index < 0:
            return
        self.current_id = self.provider_combo.itemData(index)
        self._update_status()
        self._update_header()

    def _update_header(self):
        ctrl = self.server_manager.controller(self.current_id)
        model = ctrl._model_name or self.config.display_model_name(
            self.config.instance_value(self.current_id, "last_model", ""))
        if model.endswith(".gguf"):
            model = model[:-5]
        if len(model) > 40:
            model = model[:40] + "…"
        model = model or "aucun modèle"
        self.header_provider.setText(f"🤖 <b>Instance {self.current_id}</b> — {_html.escape(model)}")

    def _update_status(self):
        self._refresh_provider_labels()
        if self.server.is_running:
            self.chat_status.setText("🟢 En ligne")
            self.chat_status.setStyleSheet(f"color: {SUCCESS}; font-size: 11px;")
        else:
            self.chat_status.setText("🔴 Hors ligne")
            self.chat_status.setStyleSheet(f"color: {ERROR}; font-size: 11px;")

    def _update_thinking_btn(self):
        on = self.thinking_btn.isChecked()
        self.thinking_enabled = on
        self.thinking_btn.setIcon(QIcon(str(ASSETS_DIR / ("brain.png" if on else "brain_off.png"))))
        self.thinking_btn.setIconSize(QSize(16, 16))

    # ── Conversations ─────────────────────────────────────────────────
    def _new_conversation(self):
        import uuid
        conv_id = uuid.uuid4().hex[:10]
        self._conversations[conv_id] = {"title": "Nouveau chat", "messages": []}
        self._conv_order.insert(0, conv_id)
        self._current_conv = conv_id
        self._rebuild_history()
        self._clear_messages_ui()
        self._response_buffer = ""
        self._thinking_buffer = ""
        self._last_assistant_widget = None
        self._save_state()

    def _load_state(self):
        """Charge les conversations depuis le fichier JSON (ou crée une nouvelle)."""
        try:
            if CHAT_DATA_PATH.exists():
                data = json.loads(CHAT_DATA_PATH.read_text(encoding="utf-8"))
                self._conversations = data.get("conversations", {})
                self._conv_order = data.get("order", [])
                self._current_conv = data.get("current")
        except Exception:
            self._conversations = {}
            self._conv_order = []
            self._current_conv = None
        if not self._conv_order or self._current_conv not in self._conversations:
            self._new_conversation()
            return
        self._rebuild_history()
        self._rebuild_messages()

    def _save_state(self):
        try:
            CHAT_DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "conversations": self._conversations,
                "order": self._conv_order,
                "current": self._current_conv,
            }
            CHAT_DATA_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    def _schedule_save(self):
        QTimer.singleShot(1000, self._save_state)

    def _on_conversation_clicked(self, item):
        conv_id = item.data(Qt.UserRole)
        if conv_id and conv_id != self._current_conv:
            self._current_conv = conv_id
            self._rebuild_messages()

    def _reset_conversation(self):
        if not self._current_conv:
            return
        self._conversations[self._current_conv]["messages"] = []
        self._clear_messages_ui()
        self._response_buffer = ""
        self._thinking_buffer = ""
        self._last_assistant_widget = None
        self._save_state()

    def _rebuild_history(self):
        self.history_list.clear()
        for conv_id in self._conv_order:
            conv = self._conversations.get(conv_id)
            if not conv:
                continue
            item = QListWidgetItem(conv.get("title", "Nouveau chat"))
            item.setData(Qt.UserRole, conv_id)
            self.history_list.addItem(item)
            if conv_id == self._current_conv:
                self.history_list.setCurrentItem(item)

    def _rebuild_messages(self):
        self._clear_messages_ui()
        conv = self._conversations.get(self._current_conv)
        if not conv:
            return
        last_assistant = None
        for msg in conv["messages"]:
            if msg["role"] == "user":
                self.messages_layout.addWidget(self._build_user_widget(msg))
            else:
                last_assistant = self._build_assistant_widget(msg)
                self.messages_layout.addWidget(last_assistant)
        if last_assistant is not None:
            self._pin_footer(last_assistant)
        self._scroll_to_bottom()

    def _clear_messages_ui(self):
        while self.messages_layout.count():
            item = self.messages_layout.takeAt(0)
            if item and item.widget():
                item.widget().deleteLater()
        self._pinned_widget = None

    # ── Rendu des messages ────────────────────────────────────────────
    def _build_user_widget(self, msg):
        wrapper = QWidget()
        h = QHBoxLayout(wrapper)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)

        copy_btn = QPushButton()
        copy_btn.setIcon(QIcon(str(ASSETS_DIR / "copy.png")))
        copy_btn.setIconSize(QSize(14, 14))
        copy_btn.setFixedSize(18, 18)
        copy_btn.setCursor(Qt.PointingHandCursor)
        copy_btn.setToolTip("Copier")
        copy_btn.setStyleSheet("QPushButton { background: transparent; border: none; }")
        copy_btn.clicked.connect(lambda _=False, b=copy_btn, m=msg: self._copy_message(b, m.get("content", "")))
        copy_btn.setVisible(False)

        bubble = QFrame()
        bubble.setStyleSheet(
            "QFrame { background: qlineargradient(x1:0, y1:0, x2:1, y2:1,"
            " stop:0 #1e1a3a, stop:1 #1a1535); border-radius: 16px; }"
        )
        bl = QVBoxLayout(bubble)
        bl.setContentsMargins(12, 10, 12, 10)
        label = QLabel()
        label.setWordWrap(True)
        label.setTextFormat(Qt.RichText)
        label.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 13px;")
        self._set_rich_text(label, msg.get("content", ""))
        bl.addWidget(label)

        inner = QWidget()
        inner_v = QVBoxLayout(inner)
        inner_v.setContentsMargins(0, 0, 0, 0)
        inner_v.setSpacing(2)
        inner_v.addWidget(bubble, 0, Qt.AlignRight)
        inner_v.addWidget(copy_btn, 0, Qt.AlignRight)

        h.addStretch(1)
        h.addWidget(inner, 0, Qt.AlignRight)

        hover = HoverReveal(copy_btn, bubble)
        hover.setParent(wrapper)
        bubble.installEventFilter(hover)
        copy_btn.installEventFilter(hover)
        wrapper._hover = hover
        return wrapper

    def _build_assistant_widget(self, msg):
        container = HoverMessage()
        lay = QVBoxLayout(container)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)

        name = QLabel("🤖 Assistant")
        name.setStyleSheet(f"color: {ACCENT}; font-size: 11px; font-weight: 600;")
        lay.addWidget(name)

        thinking_frame = QFrame()
        thinking_frame.setStyleSheet(
            f"QFrame {{ background-color: rgba(255,255,255,0.03);"
            f" border-left: 3px solid {ACCENT}; border-radius: 0 8px 8px 0; }}"
        )
        tlay = QVBoxLayout(thinking_frame)
        tlay.setContentsMargins(8, 2, 8, 6)
        tlay.setSpacing(2)
        thinking_header = QPushButton("Raisonnement · 0 tk · ▲")
        thinking_header.setObjectName("flatBtn")
        thinking_header.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; color: {ACCENT};"
            f" text-align: left; font-size: 11px; padding: 2px 0; }}"
        )
        thinking_body = QLabel("")
        thinking_body.setWordWrap(True)
        thinking_body.setTextFormat(Qt.PlainText)
        thinking_body.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 12px; font-weight: normal;")
        thinking_body.setVisible(True)

        def _toggle():
            thinking_body.setVisible(not thinking_body.isVisible())
            arrow = "▲" if thinking_body.isVisible() else "▼"
            base = thinking_header.text().rsplit("·", 1)[0].strip()
            thinking_header.setText(f"{base} · {arrow}")

        thinking_header.clicked.connect(_toggle)
        tlay.addWidget(thinking_header)
        tlay.addWidget(thinking_body)
        lay.addWidget(thinking_frame)

        content_label = QLabel("")
        content_label.setWordWrap(True)
        content_label.setTextFormat(Qt.RichText)
        content_label.setStyleSheet(f"color: {TEXT_PRIMARY}; font-size: 13px;")
        lay.addWidget(content_label)

        footer_widget = QWidget()
        footer_row = QHBoxLayout(footer_widget)
        footer_row.setContentsMargins(0, 0, 0, 0)
        footer_row.setSpacing(6)

        footer = QLabel("")
        footer.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 10px;")
        footer_row.addWidget(footer, 0)

        copy_btn = QPushButton()
        copy_btn.setIcon(QIcon(str(ASSETS_DIR / "copy.png")))
        copy_btn.setIconSize(QSize(14, 14))
        copy_btn.setFixedSize(18, 18)
        copy_btn.setCursor(Qt.PointingHandCursor)
        copy_btn.setToolTip("Copier")
        copy_btn.setStyleSheet("QPushButton { background: transparent; border: none; }")
        copy_btn.clicked.connect(lambda _=False, b=copy_btn, m=msg: self._copy_message(b, m.get("content", "")))
        footer_row.addWidget(copy_btn, 0)
        footer_row.addStretch(1)

        footer_widget.setVisible(False)
        lay.addWidget(footer_widget)

        thinking = msg.get("thinking", "")
        content = msg.get("content", "")
        if thinking:
            thinking_frame.setVisible(True)
            thinking_body.setText(thinking)
            thinking_header.setText(f"Raisonnement · ~{max(1, len(thinking) // 5)} tk · ▲")
            thinking_body.setVisible(True)
        else:
            thinking_frame.setVisible(False)
        if content:
            self._set_rich_text(content_label, content)
        if msg.get("tokens"):
            self._set_footer(footer, msg)

        container._thinking_frame = thinking_frame
        container._thinking_header = thinking_header
        container._thinking_body = thinking_body
        container._content_label = content_label
        container._footer = footer
        container.set_footer_widget(footer_widget)
        return container

    def _set_footer(self, footer_label, msg):
        parts = []
        if msg.get("tokens"):
            parts.append(f"{msg['tokens']} tk")
        if msg.get("tps") is not None:
            parts.append(f"{msg['tps']:.1f} tk/s")
        if msg.get("time"):
            parts.append(msg["time"])
        footer_label.setText(" · ".join(p for p in parts if p))

    def _pin_footer(self, widget):
        """Épingle le footer du dernier message (visible en permanence)."""
        prev = getattr(self, "_pinned_widget", None)
        if prev is not None and prev is not widget:
            try:
                prev.set_pinned(False)
            except RuntimeError:
                pass
        self._pinned_widget = widget
        if widget is not None:
            widget.set_pinned(True)

    def _copy_message(self, button, content):
        """Copie le texte et affiche temporairement l'état « copié »."""
        QApplication.clipboard().setText(content)
        try:
            button.setIcon(QIcon(str(ASSETS_DIR / "copy_done.png")))
        except RuntimeError:
            return

        def _revert():
            try:
                button.setIcon(QIcon(str(ASSETS_DIR / "copy.png")))
            except RuntimeError:
                pass

        QTimer.singleShot(1500, _revert)

    # ── Markdown → HTML ───────────────────────────────────────────────
    def _md_to_html(self, text, streaming=False):
        if streaming:
            return (f'<span style="font-family:Consolas,monospace; font-size:12px;">'
                    f'{_html.escape(text).replace(chr(10), "<br>")}</span>'), []
        blocks = []

        def _extract(m):
            blocks.append((m.group(1) or "", m.group(2)))
            return f"@@CODE{len(blocks) - 1}@@"

        t = _re.sub(r"```(\w*)\n(.*?)```", _extract, text, flags=_re.DOTALL)
        t = _html.escape(t)
        t = _re.sub(r"`([^`]+)`",
                    r'<code style="background-color:rgba(124,92,240,0.15); color:#9477ff;'
                    r' padding:1px 4px; border-radius:3px; font-family:monospace; font-size:12px;">\1</code>', t)
        t = _re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
        t = _re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<i>\1</i>", t)
        t = _re.sub(r"^### (.+)$", r"<b>\1</b>", t, flags=_re.MULTILINE)
        t = _re.sub(r"^## (.+)$", r'<span style="font-size:15px; font-weight:600;">\1</span>', t, flags=_re.MULTILINE)
        t = _re.sub(r"^# (.+)$", r'<span style="font-size:16px; font-weight:700;">\1</span>', t, flags=_re.MULTILINE)
        t = _re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2" style="color:#9477ff;">\1</a>', t)
        t = t.replace("\n", "<br>")
        codes = []
        for i, (lang, code) in enumerate(blocks):
            esc = _html.escape(code).replace("\n", "<br>")
            head_lang = (f'<span style="color:{TEXT_MUTED}; font-size:10px; text-transform:uppercase;">'
                         f'{_html.escape(lang)}</span>') if lang else ""
            head = (f'<div style="padding:3px 10px; color:{TEXT_MUTED}; font-size:10px;">'
                    f'{head_lang} &nbsp; <a href="chatcopy://{i}" style="color:{ACCENT}; text-decoration:none;">📋 Copier</a></div>')
            t = t.replace(
                f"@@CODE{i}@@",
                f'<div style="background-color:#1a1a2e; border:1px solid rgba(255,255,255,0.06);'
                f' border-radius:8px; margin:8px 0;">'
                f'{head}'
                f'<div style="padding:2px 10px 8px 10px; font-family:Consolas,monospace;'
                f' font-size:12px; color:#e6e6ef;">{esc}</div></div>',
            )
            codes.append(code)
        return t, codes

    def _set_rich_text(self, label, text, streaming=False):
        html, blocks = self._md_to_html(text, streaming=streaming)
        label.setText(html)
        label.setOpenExternalLinks(False)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse)
        label._code_blocks = blocks
        if not getattr(label, "_links_wired", False):
            label.linkActivated.connect(self._on_link_activated)
            label._links_wired = True

    def _on_link_activated(self, url):
        if url.startswith("chatcopy://"):
            try:
                idx = int(url[len("chatcopy://"):])
            except ValueError:
                return
            label = self.sender()
            blocks = getattr(label, "_code_blocks", [])
            if 0 <= idx < len(blocks):
                QApplication.clipboard().setText(blocks[idx])
        else:
            import webbrowser
            webbrowser.open(url)

    def _scroll_to_bottom(self):
        QTimer.singleShot(30, lambda: self.scroll_area.verticalScrollBar().setValue(
            self.scroll_area.verticalScrollBar().maximum()))

    # ── Envoi / streaming ─────────────────────────────────────────────
    def _send_message(self):
        text = self.input_edit.toPlainText().strip()
        if not text:
            return
        if not self.server.is_running:
            QMessageBox.warning(self, "Serveur arrêté",
                                "Le serveur de cette instance n'est pas démarré.\n"
                                "Démarrez-le depuis l'onglet Server.")
            return

        self.input_edit.clear()
        self._input_history.append(text)
        self._input_history_index = len(self._input_history)
        self._input_draft = ""
        now = time.strftime("%H:%M")

        user_msg = {"role": "user", "content": text, "thinking": "", "tokens": None, "tps": None, "time": now}
        self._append_message(user_msg)
        self.messages_layout.addWidget(self._build_user_widget(user_msg))

        asst_msg = {"role": "assistant", "content": "", "thinking": "", "tokens": None, "tps": None, "time": now}
        self._append_message(asst_msg)
        self._last_assistant_widget = self._build_assistant_widget(asst_msg)
        self.messages_layout.addWidget(self._last_assistant_widget)
        self._pin_footer(None)

        self._response_buffer = ""
        self._thinking_buffer = ""
        self.send_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self._scroll_to_bottom()

        iid = self.current_id
        api_key = self.config.instance_value(iid, "api_key", "") if self.config.instance_value(iid, "api_key_enabled", False) else ""
        api_mode = self.config.instance_value(iid, "api_mode", "chat_completions")

        if api_mode == "responses" and self.server.adapter_running:
            self._send_responses_request(text, api_key)
        else:
            self._send_chat_request(text, api_key)

    def _append_message(self, msg):
        conv = self._conversations.get(self._current_conv)
        if conv is None:
            return
        conv["messages"].append(msg)
        if msg["role"] == "user" and conv["title"] == "Nouveau chat":
            conv["title"] = msg["content"][:40]
            self._rebuild_history()
        self._schedule_save()

    def _send_chat_request(self, text, api_key):
        conv = self._conversations.get(self._current_conv, {})
        history = [m for m in conv.get("messages", [])[:-1] if m["content"]]
        messages = []
        if self.system_prompt_edit.toPlainText():
            messages.append({"role": "system", "content": self.system_prompt_edit.toPlainText()})
        messages += [{"role": m["role"], "content": m["content"]} for m in history]
        model = self.server.api_model_name or "default"
        payload = {
            "model": model,
            "messages": messages,
            "temperature": self.temp_spin.value(),
            "max_tokens": self.max_tokens_spin.value(),
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        self._current_thread = LLMRequestThread(self.server.api_chat_url, payload, api_key)
        self._wire_thread(self._current_thread)

    def _send_responses_request(self, text, api_key):
        conv = self._conversations.get(self._current_conv, {})
        history = [m for m in conv.get("messages", [])[:-1] if m["content"]]
        input_items = [{"type": "message", "role": m["role"], "content": m["content"]} for m in history]
        model = self.server.api_model_name or "default"
        payload = {
            "model": model,
            "input": input_items,
            "temperature": self.temp_spin.value(),
            "max_output_tokens": self.max_tokens_spin.value(),
            "stream": True,
        }
        if self.system_prompt_edit.toPlainText():
            payload["instructions"] = self.system_prompt_edit.toPlainText()
        self._current_thread = ResponsesRequestThread(self.server.api_responses_url, payload, api_key)
        self._wire_thread(self._current_thread)
        self._current_thread.response_id_received.connect(self._on_response_id)

    def _wire_thread(self, thread):
        thread.token_received.connect(self._on_token)
        thread.thinking_received.connect(self._on_thinking)
        thread.finished.connect(self._on_finished)
        thread.error.connect(self._on_error)
        thread.start()

    def _on_response_id(self, response_id):
        pass

    def _on_token(self, token):
        self._response_buffer += token
        w = self._last_assistant_widget
        if w:
            self._set_rich_text(w._content_label, self._response_buffer, streaming=True)
            self._scroll_to_bottom()

    def _on_thinking(self, tk):
        self._thinking_buffer += tk
        if not self.thinking_enabled:
            return
        w = self._last_assistant_widget
        if w:
            w._thinking_frame.setVisible(True)
            w._thinking_body.setVisible(True)
            w._thinking_body.setText(self._thinking_buffer)
            w._thinking_header.setText(f"Raisonnement · ~{max(1, len(self._thinking_buffer) // 5)} tk · ▲")
            self._scroll_to_bottom()

    def _messages_last(self):
        conv = self._conversations.get(self._current_conv)
        if conv and conv["messages"]:
            return conv["messages"][-1]
        return None

    def _on_finished(self, full_text, tokens, tps):
        now = time.strftime("%H:%M")
        last = self._messages_last()
        if last:
            last["content"] = full_text
            last["thinking"] = self._thinking_buffer
            last["tokens"] = tokens
            last["tps"] = tps
            last["time"] = now
        w = self._last_assistant_widget
        if w:
            self._set_rich_text(w._content_label, full_text)
            if self._thinking_buffer:
                w._thinking_body.setVisible(True)
                w._thinking_header.setText(f"Raisonnement · ~{max(1, len(self._thinking_buffer) // 5)} tk · ▲")
            self._set_footer(w._footer, last or {})
            self._pin_footer(w)
        self._finish_stream()

    def _on_error(self, error_msg):
        now = time.strftime("%H:%M")
        last = self._messages_last()
        if last:
            last["content"] = f"❌ Erreur : {error_msg}"
            last["thinking"] = self._thinking_buffer
            last["time"] = now
        w = self._last_assistant_widget
        if w:
            self._set_rich_text(w._content_label, f"❌ Erreur : {error_msg}")
            self._set_footer(w._footer, last or {})
            self._pin_footer(w)
        self._finish_stream()
        QMessageBox.critical(self, "Erreur API", error_msg)

    def _stop_generation(self):
        if self._current_thread and self._current_thread.isRunning():
            self._current_thread.stop()
            self._current_thread.wait(3000)
        last = self._messages_last()
        if last:
            last["content"] = self._response_buffer
            last["thinking"] = self._thinking_buffer
            last["time"] = time.strftime("%H:%M")
        w = self._last_assistant_widget
        if w:
            self._set_rich_text(w._content_label, self._response_buffer)
            self._set_footer(w._footer, last or {})
            self._pin_footer(w)
        self._finish_stream()

    def _finish_stream(self):
        self.send_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self._current_thread = None
        self._last_assistant_widget = None
        self._scroll_to_bottom()
        self._save_state()
