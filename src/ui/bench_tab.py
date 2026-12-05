"""Onglet Bench : tests de performance avec llama-bench."""

import json
import re
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtWidgets import (
    QWidget, QDialog, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QGroupBox, QTableWidget, QTableWidgetItem, QHeaderView, QProgressBar,
    QSpinBox, QComboBox, QCheckBox, QPlainTextEdit, QMessageBox,
    QApplication, QGridLayout
)
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont

from src.utils.config import Config
from src.core.rocmfpx_manager import ROCmFPXManager


# --- Prompt par défaut du test agents : fonction Python contenant UNE
# erreur subtile (la parité est inversée : n % 2 == 0 devrait être n % 2 != 0).
# Chaque agent concurrent doit la trouver, l'expliquer et la corriger. ---
_AGENT_PROMPT = """Voici une fonction Python qui calcule la médiane d'une liste de nombres.
Elle contient UNE seule erreur subtile. Trouve-la, explique-la en une phrase,
puis donne la version corrigée.

def mediane(values):
    if not values:
        raise ValueError("liste vide")
    s = sorted(values)
    n = len(s)
    mid = n // 2
    if n % 2 == 0:
        return s[mid]
    return (s[mid] + s[mid - 1]) / 2"""

# Prompt de suivi (tours 2+) : force la croissance du contexte en résumant
# puis en étendant l'analyse — les réponses s'accumulent dans l'historique.
# Le paragraphe détaillé (~300+ mots) est volontairement long : c'est ce qui
# fait grimper le contexte KV tour après tour vers la cible (ex. 262144).
_AGENT_FOLLOWUP = (
    "Tour {turn} : continue l'analyse en profondeur. (1) Résume en 3-4 phrases "
    "ce qui a été établi jusqu'ici. (2) Écris ensuite UN PARAGRAHE DÉTAILLÉ "
    "(au moins 250 mots) qui étend la vérification : pose un nouvel exemple "
    "numérique complet, déroule le calcul étape par étape, donne le résultat "
    "attendu, puis commente longuement le résultat obtenu et les cas limites. "
    "Sois exhaustif, ne te répands pas sur du superflu mais développe vraiment."
)


class BenchTab(QWidget):
    """Benchmark intégré avec llama-bench + test KV cache multi-agents."""

    _ui_append = Signal(str)
    _ui_error = Signal(str)
    _ui_agent_done = Signal()
    _ui_agent_error = Signal(str)

    def __init__(self, config: Config, rocmfpx: ROCmFPXManager, server_manager=None):
        super().__init__()
        self.config = config
        self.rocmfpx = rocmfpx
        self.server_manager = server_manager
        self._results = []
        self._agent_results = []
        self._agent_summary = {}
        self._last_mode = "llama"
        self._running = False
        self._stop_event = threading.Event()
        # État live du test agents (fenêtre dédiée)
        self._agent_live = {}        # {agent_id: {state, tokens, tps}}
        self._agent_win = None       # QDialog live
        self._agent_timer = None     # QTimer
        self._agent_log_offset = 0   # offset de lecture du log serveur
        self._setup_ui()
        self._ui_append.connect(lambda t: self.output_text.appendPlainText(t))
        # Le test des agents et llama-bench tournent dans des threads : les
        # signaux ramènent ces appels dans le thread Qt (connexion en file).
        self._ui_error.connect(self._show_error)
        self._ui_agent_done.connect(self._agent_ui_done)
        self._ui_agent_error.connect(self._agent_ui_error)

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # === Configuration du bench ===
        config_group = QGroupBox("🏋️ Benchmark Configuration")
        config_grid = QGridLayout(config_group)
        config_grid.setSpacing(8)

        config_grid.addWidget(QLabel("Backend:"), 0, 0)
        self.backend_combo = QComboBox()
        self.backend_combo.addItems(["Vulkan0", "ROCm0", "CPU"])
        config_grid.addWidget(self.backend_combo, 0, 1)

        config_grid.addWidget(QLabel("Prefill (pp):"), 0, 2)
        self.pp_spin = QSpinBox()
        self.pp_spin.setRange(32, 8192)
        self.pp_spin.setSingleStep(32)
        self.pp_spin.setValue(512)
        config_grid.addWidget(self.pp_spin, 0, 3)

        config_grid.addWidget(QLabel("Generate (tg):"), 1, 0)
        self.tg_spin = QSpinBox()
        self.tg_spin.setRange(32, 4096)
        self.tg_spin.setSingleStep(32)
        self.tg_spin.setValue(256)
        config_grid.addWidget(self.tg_spin, 1, 1)

        config_grid.addWidget(QLabel("Number of runs:"), 1, 2)
        self.runs_spin = QSpinBox()
        self.runs_spin.setRange(1, 10)
        self.runs_spin.setValue(3)
        config_grid.addWidget(self.runs_spin, 1, 3)

        self.bench_comparison_check = QCheckBox("Comparative bench (Vulkan + ROCm)")
        config_grid.addWidget(self.bench_comparison_check, 2, 0, 1, 2)

        layout.addWidget(config_group)

        # === Test agents concurrents (KV cache) ===
        agent_group = QGroupBox("🤖 Agents concurrents — test KV cache")
        agent_grid = QGridLayout(agent_group)
        agent_grid.setSpacing(8)

        agent_grid.addWidget(QLabel("Instance:"), 0, 0)
        self.agent_instance_combo = QComboBox()
        if self.server_manager is not None:
            for iid in self.server_manager.ids():
                port = self.config.instance_value(iid, "port", 1412)
                self.agent_instance_combo.addItem(f"Instance {iid} · port {port}", iid)
            self.agent_instance_combo.currentIndexChanged.connect(self._update_agent_model_label)
        agent_grid.addWidget(self.agent_instance_combo, 0, 1)

        agent_grid.addWidget(QLabel("Agents:"), 0, 2)
        self.agent_count_spin = QSpinBox()
        self.agent_count_spin.setRange(1, 8)
        self.agent_count_spin.setValue(2)
        agent_grid.addWidget(self.agent_count_spin, 0, 3)

        agent_grid.addWidget(QLabel("Contexte/agent:"), 1, 0)
        self.agent_ctx_spin = QSpinBox()
        self.agent_ctx_spin.setRange(1024, 262144)
        self.agent_ctx_spin.setSingleStep(1024)
        self.agent_ctx_spin.setValue(32768)
        agent_grid.addWidget(self.agent_ctx_spin, 1, 1)

        agent_grid.addWidget(QLabel("Max tokens:"), 1, 2)
        self.agent_tokens_spin = QSpinBox()
        self.agent_tokens_spin.setRange(128, 8192)
        self.agent_tokens_spin.setSingleStep(128)
        self.agent_tokens_spin.setValue(1024)
        agent_grid.addWidget(self.agent_tokens_spin, 1, 3)

        self.agent_nothink_check = QCheckBox("Désactiver le thinking (test rapide/déterministe)")
        self.agent_nothink_check.setChecked(True)
        agent_grid.addWidget(self.agent_nothink_check, 2, 0, 1, 2)

        agent_grid.addWidget(QLabel("Tours/agent:"), 3, 0)
        self.agent_turns_spin = QSpinBox()
        self.agent_turns_spin.setRange(1, 4096)
        self.agent_turns_spin.setValue(16)
        self.agent_turns_spin.setToolTip(
            "Nombre de tours par agent (1 à 4096 — 16 = valeur par défaut, "
            "PAS une limite). Chaque tour ajoute sa réponse à l'historique → "
            "le contexte KV grandit tour après tour vers la cible. Pour "
            "atteindre 262144, il faut beaucoup de tours (le modèle répond "
            "~300-500 tk/tour) : vise ~600 tours."
        )
        agent_grid.addWidget(self.agent_turns_spin, 3, 1)

        self.agent_save_ctx_btn = QPushButton("💾 Set as model ctx")
        self.agent_save_ctx_btn.setToolTip(
            "Écrit cette valeur dans context_size du modèle de l'instance "
            "(appliquée au prochain Start du serveur)"
        )
        self.agent_save_ctx_btn.clicked.connect(self._save_agent_ctx)
        agent_grid.addWidget(self.agent_save_ctx_btn, 2, 2, 1, 2)

        agent_grid.addWidget(QLabel("Prompt (contient l'erreur à trouver):"), 4, 0, 1, 4)
        self.agent_prompt_edit = QPlainTextEdit()
        self.agent_prompt_edit.setPlainText(_AGENT_PROMPT)
        self.agent_prompt_edit.setFont(QFont("monospace", 9))
        self.agent_prompt_edit.setFixedHeight(110)
        agent_grid.addWidget(self.agent_prompt_edit, 5, 0, 1, 4)

        self.agent_model_label = QLabel("")
        agent_grid.addWidget(self.agent_model_label, 6, 0, 1, 4)
        if self.server_manager is not None:
            self._update_agent_model_label()

        agent_btns = QHBoxLayout()
        self.agent_run_btn = QPushButton("🤖 Run agent test")
        self.agent_run_btn.setMinimumHeight(38)
        self.agent_run_btn.clicked.connect(self._run_agent_test)
        agent_btns.addWidget(self.agent_run_btn)
        self.agent_stop_btn = QPushButton("⏹ Stop")
        self.agent_stop_btn.setMinimumHeight(38)
        self.agent_stop_btn.setEnabled(False)
        self.agent_stop_btn.clicked.connect(self._stop_event_set)
        agent_btns.addWidget(self.agent_stop_btn)
        agent_btns.addStretch()
        agent_grid.addLayout(agent_btns, 7, 0, 1, 4)

        layout.addWidget(agent_group)

        # === Boutons ===
        btn_layout = QHBoxLayout()
        self.run_btn = QPushButton("🏁 Run Benchmark")
        self.run_btn.setMinimumHeight(40)
        self.run_btn.clicked.connect(self._run_bench)
        btn_layout.addWidget(self.run_btn)

        self.copy_cmd_btn = QPushButton("📋 Copy command")
        self.copy_cmd_btn.clicked.connect(self._copy_command)
        btn_layout.addWidget(self.copy_cmd_btn)

        self.export_csv_btn = QPushButton("📤 Exporter CSV")
        self.export_csv_btn.setEnabled(False)
        self.export_csv_btn.clicked.connect(self._export_csv)
        btn_layout.addWidget(self.export_csv_btn)

        self.export_json_btn = QPushButton("📤 Exporter JSON")
        self.export_json_btn.setEnabled(False)
        self.export_json_btn.clicked.connect(self._export_json)
        btn_layout.addWidget(self.export_json_btn)

        btn_layout.addStretch()
        layout.addLayout(btn_layout)

        # === Résultats ===
        results_group = QGroupBox("Results")
        results_layout = QVBoxLayout(results_group)

        self.results_table = QTableWidget(0, 5)
        self.results_table.setHorizontalHeaderLabels([
            "Run", "Backend", "Prefill (t/s)", "Decode (t/s)", "Note"
        ])
        self.results_table.horizontalHeader().setStretchLastSection(True)
        self.results_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.results_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.results_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.results_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.results_table.verticalHeader().setVisible(False)
        results_layout.addWidget(self.results_table)

        # Stats
        stats_layout = QHBoxLayout()
        self.avg_label = QLabel("Average decode: —")
        stats_layout.addWidget(self.avg_label)
        self.median_label = QLabel("Median decode: —")
        stats_layout.addWidget(self.median_label)
        stats_layout.addStretch()
        results_layout.addLayout(stats_layout)

        layout.addWidget(results_group, 1)

        # === Sortie brute ===
        output_group = QGroupBox("llama-bench raw output")
        output_layout = QVBoxLayout(output_group)
        self.output_text = QPlainTextEdit()
        self.output_text.setReadOnly(True)
        self.output_text.setFont(QFont("monospace", 9))
        self.output_text.document().setMaximumBlockCount(200)
        self.output_text.setMaximumHeight(150)
        output_layout.addWidget(self.output_text)
        layout.addWidget(output_group)

    def _run_bench(self):
        if self._running:
            return
        self._running = True
        self.run_btn.setEnabled(False)
        self.run_btn.setText("⏳ Benchmark running...")
        self.output_text.clear()
        self._results = []

        threading.Thread(target=self._bench_thread, daemon=True).start()

    def _bench_thread(self):
        model_path = self.config.get("last_model", "")
        if not model_path:
            self._notify_error("No model selected in configuration.")
            return

        # Lucebox/DeepSeek V4 models are not supported by llama-bench
        if self.config.is_lucebox_model(model_path):
            self._notify_error(
                "llama-bench cannot benchmark DeepSeek V4 Flash models.\n"
                "These models use the dflash_server runtime (Lucebox), not llama.cpp.\n"
                "Benchmark via the dflash_server directly."
            )
            return

        backends = [self.backend_combo.currentText()]
        if self.bench_comparison_check.isChecked():
            alt = "ROCm0" if backends[0] == "Vulkan0" else "Vulkan0"
            backends.append(alt)

        bench_bin = self.rocmfpx.llama_bench_path
        if not bench_bin:
            self._notify_error("llama-bench not found. Compile ROCmFPX first.")
            return

        pp = self.pp_spin.value()
        tg = self.tg_spin.value()
        runs = self.runs_spin.value()

        all_results = []

        for backend in backends:
            for run_id in range(runs):
                args = [
                    str(bench_bin),
                    "-m", model_path,
                    "-dev", backend,
                    "-ngl", "999",
                    "-fa", "on",
                    "-p", str(pp),
                    "-n", str(tg),
                ]

                self._append_output(f"▶️ Run {run_id+1}/{runs} — Backend: {backend}\n")
                self._append_output(f"   {' '.join(args)}\n")

                try:
                    result = subprocess.run(
                        args, capture_output=True, text=True, timeout=120
                    )
                    output = result.stdout + result.stderr
                    self._append_output(output + "\n")

                    # Parser le résultat
                    pp_speed, tg_speed = self._parse_bench_output(output)
                    all_results.append({
                        "run": run_id + 1,
                        "backend": backend,
                        "pp_speed": pp_speed,
                        "tg_speed": tg_speed,
                    })
                except subprocess.TimeoutExpired:
                    self._append_output("⏰ Timeout\n")
                    all_results.append({
                        "run": run_id + 1,
                        "backend": backend,
                        "pp_speed": 0,
                        "tg_speed": 0,
                    })
                except subprocess.CalledProcessError as e:
                    self._append_output(f"❌ Erreur: {e}\n")

        self._results = all_results
        self._last_mode = "llama-bench"
        self._display_results()

        self._running = False
        self.run_btn.setEnabled(True)
        self.run_btn.setText("🏁 Lancer le bench")
        self.export_csv_btn.setEnabled(True)
        self.export_json_btn.setEnabled(True)

    def _parse_bench_output(self, output: str):
        """Extrait les vitesses prefill et decode de la sortie de llama-bench."""
        pp_speed = 0.0
        tg_speed = 0.0
        for line in output.split("\n"):
            if "pp" in line and "tg" in line and "|" in line:
                parts = [p.strip() for p in line.split("|")]
                for p in parts:
                    try:
                        val = float(p)
                        if val > 100:  # Prefill speed
                            pp_speed = val
                        elif 0 < val < 500:  # Decode speed
                            tg_speed = val
                    except ValueError:
                        pass
            # Fallback: cherche des motifs
            if "decoding" in line.lower() and "tok/s" in line.lower():
                import re
                matches = re.findall(r"([\d.]+)\s*tok/s", line)
                if matches:
                    tg_speed = float(matches[-1])
        return pp_speed, tg_speed

    def _display_results(self):
        self.results_table.setHorizontalHeaderLabels(
            ["Run", "Backend", "Prefill (t/s)", "Decode (t/s)", "Note"]
        )
        self.results_table.setRowCount(len(self._results))
        for i, r in enumerate(self._results):
            self.results_table.setItem(i, 0, QTableWidgetItem(str(r["run"])))
            self.results_table.setItem(i, 1, QTableWidgetItem(r["backend"]))
            self.results_table.setItem(i, 2,
                QTableWidgetItem(f"{r['pp_speed']:.1f}" if r['pp_speed'] else "—"))
            self.results_table.setItem(i, 3,
                QTableWidgetItem(f"{r['tg_speed']:.1f}" if r['tg_speed'] else "—"))

            if r["tg_speed"] > 0:
                note = "🏆" if r["tg_speed"] > 50 else "⚡" if r["tg_speed"] > 20 else "🐢"
                self.results_table.setItem(i, 4, QTableWidgetItem(note))
            else:
                self.results_table.setItem(i, 4, QTableWidgetItem("❌"))

        # Stats
        tg_speeds = [r["tg_speed"] for r in self._results if r["tg_speed"] > 0]
        if tg_speeds:
            avg = sum(tg_speeds) / len(tg_speeds)
            sorted_s = sorted(tg_speeds)
            median = sorted_s[len(sorted_s) // 2]
            self.avg_label.setText(f"📊 Moyenne decode: {avg:.1f} tok/s")
            self.median_label.setText(f"🎯 Médiane decode: {median:.1f} tok/s")
        else:
            self.avg_label.setText("📊 Moyenne decode: —")
            self.median_label.setText("🎯 Médiane decode: —")

    def _append_output(self, text: str):
        self._ui_append.emit(text)

    def _notify_error(self, msg: str):
        # Émis depuis le thread du bench : le signal est le seul mécanisme
        # fiable. QMetaObject.invokeMethod(self, "_show_error", …) échouait
        # (« No such method ») faute de @Slot, et il manquait même l'import de
        # QMetaObject/Q_ARG : le message d'erreur n'atteignait jamais l'écran
        # et l'onglet restait bloqué sur « Benchmark running… ».
        self._ui_error.emit(msg)

    def _show_error(self, msg: str):
        QMessageBox.critical(self, "Error", msg)
        self._running = False
        self.run_btn.setEnabled(True)
        self.run_btn.setText("🏁 Run Benchmark")

    def _copy_command(self):
        model_path = self.config.get("last_model", "")
        if not model_path:
            return
        args = [
            "llama-bench",
            "-m", model_path,
            "-dev", self.backend_combo.currentText(),
            "-ngl", "999",
            "-fa", "on",
            "-p", str(self.pp_spin.value()),
            "-n", str(self.tg_spin.value()),
        ]
        cmd = " ".join(args)
        QApplication.clipboard().setText(cmd)

    def _export_csv(self):
        if self._last_mode == "agents" and self._agent_results:
            lines = ["agent,turns,ttft_s,elapsed_s,decode_tps,tokens,ctx_est,found_error"]
            for r in self._agent_results:
                lines.append(
                    f"{r['agent']},{r.get('turns_done', 0)},{r['ttft']},{r['elapsed']},"
                    f"{r['tps']},{r['tokens']},{r.get('ctx_est', 0)},{int(r['found'])}"
                )
            default = "agents_kv_bench.csv"
        elif self._results:
            lines = ["run,backend,prefill_tps,decode_tps"]
            for r in self._results:
                lines.append(f"{r['run']},{r['backend']},{r['pp_speed']:.1f},{r['tg_speed']:.1f}")
            default = "bench.csv"
        else:
            return
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getSaveFileName(
            self, "Exporter CSV", str(Path.home() / default),
            "CSV (*.csv)"
        )
        if path:
            Path(path).write_text("\n".join(lines))

    def _export_json(self):
        if self._last_mode == "agents" and self._agent_results:
            data = {
                "mode": "agents",
                "summary": self._agent_summary,
                "results": [
                    {k: v for k, v in r.items() if k != "text"}
                    | {"answer_excerpt": r.get("text", "")[:2000]}
                    for r in self._agent_results
                ],
            }
            default = "agents_kv_bench.json"
        elif self._results:
            data = {
                "mode": "llama-bench",
                "config": {
                    "pp": self.pp_spin.value(),
                    "tg": self.tg_spin.value(),
                    "runs": self.runs_spin.value(),
                },
                "results": self._results,
            }
            default = "bench.json"
        else:
            return
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getSaveFileName(
            self, "Exporter JSON", str(Path.home() / default),
            "JSON (*.json)"
        )
        if path:
            Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False))

    # ------------------------------------------------------------------
    # Test agents concurrents (KV cache)
    # ------------------------------------------------------------------

    def _append_agent(self, text: str):
        self._ui_append.emit(text)

    def _stop_event_set(self):
        self._stop_event.set()
        self._append_agent("⏹ Stop demandé…\n")

    def _save_agent_ctx(self):
        """Écrit la valeur du spin contexte dans context_size du modèle de l'instance.

        La taille de contexte du serveur est figée au lancement : la valeur
        n'est effective qu'au prochain Start du serveur."""
        if self.server_manager is None:
            return
        iid = self.agent_instance_combo.currentData()
        if not iid:
            return
        model_path = self.config.instance_value(iid, "last_model", "")
        if not model_path:
            QMessageBox.information(
                self, "Contexte",
                "Aucun modèle enregistré pour cette instance\n"
                "(démarrer d'abord le serveur avec le modèle à tester).",
            )
            return
        ctx = self.agent_ctx_spin.value()
        self.config.set_model_settings(model_path, {"context_size": ctx})
        self.config.save()
        self._append_agent(
            f"💾 context_size = {ctx} enregistré pour {Path(model_path).name} "
            "— effective au prochain Start du serveur.\n"
        )

    def _update_agent_model_label(self, _idx=0):
        if self.server_manager is None:
            return
        iid = self.agent_instance_combo.currentData()
        if not iid:
            self.agent_model_label.setText("Modèle : —")
            return
        ctrl = self.server_manager.controller(iid)
        state = "🟢 en service" if ctrl.is_running else "🔴 arrêté"
        self.agent_model_label.setText(f"Modèle : {ctrl.api_model_name}  ·  {state}")

    def _server_context_length(self, ctrl):
        """Contexte réel du serveur (via /v1/models), si exposé."""
        try:
            import requests
            r = requests.get(f"{ctrl.api_url}/v1/models", timeout=5)
            for m in r.json().get("data", []):
                cl = m.get("context_length")
                if cl:
                    return int(cl)
        except Exception:
            pass
        return None

    def _kv_info(self, ctrl) -> str:
        """Taille KV totale déclarée par le serveur (dernière ligne du log)."""
        for line in reversed(ctrl.log_buffer()):
            m = re.search(r"kv self size \[(\d+) slots?\] = ([\d.]+) MiB", line, re.I)
            if m:
                return f"KV serveur : {m.group(2)} MiB ({m.group(1)} slots)"
        return ""

    @staticmethod
    def _found_bug(text: str) -> bool:
        """Heuristique : l'agent a-t-il identifié l'inversion de parité (n % 2) ?"""
        if not text:
            return False
        t = text.lower()
        parity = (
            re.search(r"%\s*2", text) is not None
            or "parité" in t
            or "parity" in t
            or re.search(r"\bpair\b", t) is not None
            or "even" in t
        )
        fix = (
            "!=" in text
            or "invers" in t
            or "inverted" in t
            or "contraire" in t
            or "should" in t
            or "doit" in t
            or "devrait" in t
            or "corrig" in t
            or "fix" in t
            or "erreur" in t
            or "bug" in t
            or "wrong" in t
            or "faux" in t
            or "incorrect" in t
        )
        return parity and fix

    def _run_agent_test(self):
        if self._running:
            return
        if self.server_manager is None:
            QMessageBox.warning(self, "Agents", "Aucune instance serveur disponible.")
            return
        iid = self.agent_instance_combo.currentData()
        if not iid:
            QMessageBox.warning(self, "Agents", "Sélectionne une instance cible.")
            return
        ctrl = self.server_manager.controller(iid)
        if not ctrl.is_running:
            QMessageBox.warning(
                self, "Agents",
                f"Le serveur de l'instance {iid} n'est pas démarré.\n"
                "Start-le d'abord (onglet Server), avec --parallel ≥ nombre d'agents.",
            )
            return

        n = self.agent_count_spin.value()
        ctx = self.agent_ctx_spin.value()
        max_tokens = self.agent_tokens_spin.value()
        n_turns = self.agent_turns_spin.value()
        prompt = self.agent_prompt_edit.toPlainText().strip()
        if not prompt:
            QMessageBox.warning(self, "Agents", "Le prompt est vide.")
            return

        model = ctrl.api_model_name
        api_key = (
            self.config.instance_value(iid, "api_key", "")
            if self.config.instance_value(iid, "api_key_enabled", False)
            else ""
        )
        payload = {
            "model": model,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Tu es un débogueur expert. Réponds en français, de façon concise. "
                        "Si tu identifies une erreur, cite la ligne problématique."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            "max_tokens": max_tokens,
            "temperature": 0.2,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if self.agent_nothink_check.isChecked():
            payload["chat_template_kwargs"] = {"enable_thinking": False}

        ctx_server = self._server_context_length(ctrl)
        if ctx_server and ctx > ctx_server:
            self._append_agent(
                f"⚠️ Contexte cible {ctx} > contexte serveur {ctx_server} : "
                "le prompt sera tronqué.\n"
            )

        self._running = True
        self.agent_run_btn.setEnabled(False)
        self.agent_stop_btn.setEnabled(True)
        self._stop_event.clear()
        self.output_text.clear()
        self._append_agent(
            f"▶️ {n} agent(s) × {n_turns} tour(s) · {model} · {ctrl.api_url} · "
            f"ctx cible {ctx}/agent · max_tokens {max_tokens}/tour · thinking "
            f"{'OFF' if self.agent_nothink_check.isChecked() else 'ON'}\n"
        )
        self._agent_live.clear()
        # Ne suivre que les NOUVELLES lignes du log (sinon on re-charge
        # tout l'historique d'un log volumineux, ex. ninfer-1.log).
        try:
            logf = self._agent_log_file(iid)
            self._agent_log_offset = logf.stat().st_size if logf.exists() else 0
        except OSError:
            self._agent_log_offset = 0
        self._open_agent_live(ctrl, iid, n, ctx, max_tokens)

        threading.Thread(
            target=self._agent_thread,
            args=(ctrl, ctrl.api_chat_url, payload, api_key, n, ctx, ctx_server,
                  n_turns),
            daemon=True,
        ).start()

    # --- Fenêtre live du test agents ---

    def _agent_log_file(self, iid) -> Path:
        """Fichier de log serveur de l'instance (sur disque, fiable même
        pour un serveur adopté hors manager)."""
        model = self.config.instance_value(iid, "last_model", "")
        log_dir = Path.home() / ".cache" / "rocmfp4-manager" / "logs"
        if self.config.is_ninfer_model(model):
            name = f"ninfer-{iid}.log"
        elif self.config.is_halogen_model(model):
            name = f"halogen-{iid}.log"
        else:
            name = f"llama-server-{iid}.log"
        return log_dir / name

    def _open_agent_live(self, ctrl, iid, n, ctx, max_tokens):
        win = QDialog(self)
        self._agent_win = win
        win.setWindowTitle(f"🤖 Agents — live ({n} agents · {ctx} ctx)")
        win.resize(920, 660)
        win.setWindowFlags(win.windowFlags() | Qt.WindowStaysOnTopHint)

        lay = QVBoxLayout(win)
        self._agent_status_label = QLabel("⏳ En cours…")
        self._agent_status_label.setWordWrap(True)
        self._agent_status_label.setTextFormat(Qt.RichText)
        lay.addWidget(self._agent_status_label)

        prog_group = QGroupBox("Progression par agent — remplissage du contexte KV")
        pl = QVBoxLayout(prog_group)
        self._agent_prog_box = QWidget()
        self._agent_prog_layout = QVBoxLayout(self._agent_prog_box)
        self._agent_prog_layout.setContentsMargins(0, 0, 0, 0)
        self._agent_prog_layout.setSpacing(6)
        pl.addWidget(self._agent_prog_box)
        lay.addWidget(prog_group, 1)
        self._agent_bars = {}           # aid -> (bar, val)
        self._agent_live_ctx_target = 1

        log_group = QGroupBox("Log serveur (live) — contextes / erreurs")
        ll = QVBoxLayout(log_group)
        self._agent_logview = QPlainTextEdit()
        self._agent_logview.setReadOnly(True)
        self._agent_logview.setFont(QFont("monospace", 9))
        self._agent_logview.document().setMaximumBlockCount(400)
        ll.addWidget(self._agent_logview)
        lay.addWidget(log_group, 2)

        # Une barre de progression par agent (remplissage du contexte)
        # (vider d'abord si relance : sinon les barres s'accumuleraient)
        while self._agent_prog_layout.count():
            item = self._agent_prog_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._agent_bars.clear()
        for aid in range(1, n + 1):
            row = QHBoxLayout()
            bar = QProgressBar()
            bar.setRange(0, 1000)
            bar.setValue(0)
            bar.setTextVisible(False)
            val = QLabel(f"0 / {ctx} tk")
            val.setFixedWidth(230)
            row.addWidget(bar, 1)
            row.addWidget(val)
            self._agent_prog_layout.addLayout(row)
            self._agent_bars[aid] = (bar, val)
        self._agent_live_ctx_target = ctx

        logf = self._agent_log_file(iid)
        self._agent_status_label.setText(
            f"⏳ {n} agent(s) · {ctrl.api_model_name} · {ctrl.api_url}<br>"
            f"ctx cible {ctx}/agent · max_tokens {max_tokens}/tour · log : {logf.name}"
        )

        self._agent_timer = QTimer(win)
        self._agent_timer.setInterval(500)
        self._agent_timer.timeout.connect(lambda: self._agent_live_tick(iid))
        self._agent_timer.start()
        win.finished.connect(self._agent_win_closed)
        win.show()
        win.raise_()
        win.activateWindow()

    def _agent_win_closed(self, _code):
        """Fenêtre live fermée : on arrête le timer de rafraîchissement.

        Le thread du test continue (le bouton se réactive via le `finally`
        de `_agent_thread`). On ne réactive pas ici pour ne pas masquer un
        test encore en cours."""
        self._stop_agent_timer()

    def _agent_live_tick(self, iid):
        win = self._agent_win
        if win is None or not win.isVisible():
            self._stop_agent_timer()
            return
        # Barres de progression par agent (remplissage du contexte)
        target = max(self._agent_live_ctx_target, 1)
        for aid in sorted(self._agent_live):
            p = self._agent_live[aid]
            row = self._agent_bars.get(aid)
            if row is None:
                continue
            bar, val = row
            bar.setValue(min(1000, int(p.get("ctx", 0) * 1000 / target)))
            val.setText(
                f"Agent {aid} · {p['state']} · {p.get('ctx', 0):,} / {target:,} tk · "
                f"{p['tps']:.0f} t/s"
            )
        # Tail du log serveur
        try:
            logf = self._agent_log_file(iid)
            if logf.exists():
                size = logf.stat().st_size
                offset = self._agent_log_offset
                if offset > size:
                    offset = 0
                if offset < size:
                    with open(logf, "r", errors="replace") as f:
                        f.seek(offset)
                        chunk = f.read()
                    self._agent_log_offset = size
                    if chunk:
                        self._agent_logview.appendPlainText(chunk.rstrip("\n"))
        except Exception:
            pass

    def _stop_agent_timer(self):
        if self._agent_timer is not None:
            self._agent_timer.stop()
            self._agent_timer = None

    def _agent_finish(self):
        """Réactive les boutons (idempotent) — appelé en `finally` du thread.

        Garantit que « Run agent test » redevient cliquable même si le thread
        a levé une exception ou si la fenêtre a été fermée en cours de route."""
        self._running = False
        if self.agent_run_btn is not None:
            self.agent_run_btn.setEnabled(True)
        if self.agent_stop_btn is not None:
            self.agent_stop_btn.setEnabled(False)
        # NB : on ne stoppe PAS le timer ici — la fenêtre live reste ouverte après
        # la fin du test et doit continuer à tailer le log. Le timer s'arrête
        # uniquement via _agent_win_closed (fermeture) ou la garde isVisible()
        # dans _agent_live_tick.

    def _agent_thread(self, ctrl, url, payload, api_key, n, ctx, ctx_server,
                      n_turns=1):
        t0 = time.time()
        try:
            with ThreadPoolExecutor(max_workers=n) as ex:
                futs = [
                    ex.submit(self._run_agent_request, url, payload, api_key, i + 1,
                              n_turns, ctx)
                    for i in range(n)
                ]
                results = [f.result() for f in futs]

            wall = time.time() - t0
            total_tokens = sum(r["tokens"] for r in results)
            found = sum(1 for r in results if r["found"])
            ctx_max = max((r["ctx_est"] for r in results), default=0)
            self._agent_results = results
            self._last_mode = "agents"
            self._agent_summary = {
                "agents": n,
                "turns": n_turns,
                "model": ctrl.api_model_name,
                "ctx_target": ctx,
                "ctx_server": ctx_server,
                "ctx_max_est": ctx_max,
                "wall_s": round(wall, 2),
                "total_tokens": total_tokens,
                "aggregate_tps": round(total_tokens / wall, 2) if wall > 0 else 0.0,
                "found": found,
                "kv": self._kv_info(ctrl),
            }
            self._append_agent(
                f"✅ Terminé : {found}/{n} agents ont trouvé l'erreur · "
                f"ctx max ≈ {ctx_max:,} / {ctx:,} tk · "
                f"wall {wall:.1f}s · agrégé {self._agent_summary['aggregate_tps']:.1f} t/s · "
                f"{self._agent_summary['kv']}\n"
            )
            for aid in self._agent_live:
                self._agent_live[aid]["state"] = "terminé ✅"
            self._ui_agent_done.emit()
        except Exception as e:
            self._ui_agent_error.emit(str(e))
        finally:
            # Réactive TOUJOURS les boutons, même en cas d'exception ou de
            # fermeture de la fenêtre en cours de route.
            self._agent_finish()

    @staticmethod
    def _estimate_tokens(text: str) -> int:
        return max(1, len(text) // 4)

    def _run_agent_request(self, url, payload, api_key, agent_id, n_turns=1,
                           ctx_target=0):
        """Un agent = N tours streaming (thread). Le contexte KV grandit d'un
        tour à l'autre (les réponses s'accumulent dans l'historique)."""
        import requests

        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        res = {
            "agent": agent_id, "ttft": 0.0, "elapsed": 0.0,
            "tps": 0.0, "tokens": 0, "found": False, "text": "",
            "error": "", "turns_done": 0, "ctx_est": 0,
        }
        live = {"state": "prefill…", "ctx": 0, "tokens": 0, "tps": 0.0}
        self._agent_live[agent_id] = live

        messages = [
            {"role": "system", "content": payload["messages"][0]["content"]},
            {"role": "user", "content": payload["messages"][1]["content"]},
        ]
        base_ctx = self._estimate_tokens(messages[1]["content"])
        total_out = 0
        full_text = ""
        start = time.time()
        ttft = None
        stop = False
        last_prompt_tokens = 0  # contexte réel vu par le serveur (usage)

        for turn in range(1, n_turns + 1):
            if self._stop_event.is_set():
                stop = True
                break
            # Contexte courant : valeur RÉELLE du serveur (usage.prompt_tokens
            # du tour précédent) si disponible, sinon estimation len//4.
            # → indicateur monotone, aligné sur le prompt du log serveur.
            if last_prompt_tokens:
                live["ctx"] = last_prompt_tokens
            else:
                live["ctx"] = sum(
                    self._estimate_tokens(m.get("content", "")) for m in messages
                )
            turn_payload = dict(payload)
            turn_payload["messages"] = messages

            turn_text = ""
            usage = None
            try:
                with requests.post(url, json=turn_payload, headers=headers,
                                   stream=True, timeout=900) as r:
                    r.raise_for_status()
                    for line in r.iter_lines(decode_unicode=True):
                        if self._stop_event.is_set():
                            break
                        if not line or not line.startswith("data: "):
                            continue
                        data_str = line[6:].strip()
                        if data_str == "[DONE]":
                            break
                        try:
                            data = json.loads(data_str)
                        except json.JSONDecodeError:
                            continue
                        if data.get("usage"):
                            usage = data["usage"]
                            last_prompt_tokens = usage.get("prompt_tokens") or 0
                        choices = data.get("choices") or []
                        if choices:
                            delta = choices[0].get("delta") or {}
                            content = delta.get("content") or ""
                            if content:
                                if ttft is None:
                                    ttft = time.time() - start
                                turn_text += content
                                # Live : contexte RÉEL (usage) + ce qui s'écrit
                                live["ctx"] = max(last_prompt_tokens, base_ctx) \
                                    + self._estimate_tokens(turn_text)
                                live["state"] = f"tour {turn}/{n_turns} decode"
                                live["tokens"] = total_out \
                                    + self._estimate_tokens(turn_text)
                                span = max(time.time() - start - (ttft or 0), 0.001)
                                live["tps"] = (total_out
                                               + self._estimate_tokens(turn_text)) / span
            except Exception as e:
                res["error"] = f"tour {turn}: {e}"
                stop = True
                break

            out_tok = (usage or {}).get("completion_tokens") \
                or self._estimate_tokens(turn_text)
            total_out += out_tok
            full_text += turn_text
            res["turns_done"] = turn
            # Ajouter la réponse à l'historique pour le tour suivant
            messages.append({"role": "assistant", "content": turn_text})
            if turn < n_turns:
                messages.append({
                    "role": "user",
                    "content": _AGENT_FOLLOWUP.format(turn=turn + 1),
                })

        elapsed = time.time() - start
        tokens = total_out
        decode_span = max(elapsed - (ttft if ttft is not None else elapsed), 0.001)
        res.update(
            ttft=round(ttft if ttft is not None else elapsed, 2),
            elapsed=round(elapsed, 2),
            tokens=tokens,
            tps=round(tokens / decode_span, 2) if tokens else 0.0,
            text=full_text,
            found=self._found_bug(full_text),
            # ctx final = contexte réel du dernier prompt (usage du serveur)
            ctx_est=last_prompt_tokens or live["ctx"],
        )
        if stop and not res["error"]:
            res["error"] = "stop"
        return res

    def _display_agent_results(self):
        self.results_table.setHorizontalHeaderLabels(
            ["Agent", "Tours", "TTFT (s)", "Durée (s)", "Decode (t/s)",
             "Tokens", "Ctx est.", "Erreur trouvée"]
        )
        self.results_table.setRowCount(len(self._agent_results))
        for i, r in enumerate(self._agent_results):
            self.results_table.setItem(i, 0, QTableWidgetItem(str(r["agent"])))
            self.results_table.setItem(i, 1, QTableWidgetItem(str(r.get("turns_done", 0))))
            self.results_table.setItem(i, 2, QTableWidgetItem(f"{r['ttft']:.2f}"))
            self.results_table.setItem(i, 3, QTableWidgetItem(f"{r['elapsed']:.2f}"))
            self.results_table.setItem(
                i, 4, QTableWidgetItem(f"{r['tps']:.1f}" if r["tps"] else "—"))
            self.results_table.setItem(i, 5, QTableWidgetItem(str(r["tokens"])))
            self.results_table.setItem(i, 6, QTableWidgetItem(f"{r.get('ctx_est', 0):,}"))
            if r["error"]:
                self.results_table.setItem(i, 7, QTableWidgetItem(f"❌ {r['error'][:40]}"))
            else:
                self.results_table.setItem(i, 7, QTableWidgetItem("✅" if r["found"] else "❌"))
            self._append_agent(
                f"--- Agent {r['agent']} : {r.get('turns_done', 0)} tours · TTFT {r['ttft']}s · "
                f"{r['tokens']} tk · {r['tps']} t/s · ctx ≈ {r.get('ctx_est', 0):,} · erreur "
                f"{'trouvée ✅' if r['found'] else 'PAS trouvée ❌'}\n"
            )
        s = self._agent_summary
        if s:
            self.avg_label.setText(
                f"🎯 {s.get('found', 0)}/{s.get('agents', 0)} agents ont trouvé l'erreur"
            )
            self.median_label.setText(
                f"⏱ {s.get('wall_s', 0):.1f}s · 📊 agrégé {s.get('aggregate_tps', 0):.1f} t/s · "
                f"ctx max ≈ {s.get('ctx_max_est', 0):,} / {s.get('ctx_target', 0):,} · {s.get('kv', '')}"
            )
        else:
            self.avg_label.setText("📊 —")
            self.median_label.setText("")

    def _agent_ui_done(self):
        self._display_agent_results()
        self._running = False
        self.agent_run_btn.setEnabled(True)
        self.agent_stop_btn.setEnabled(False)
        self.export_csv_btn.setEnabled(True)
        self.export_json_btn.setEnabled(True)
        # Récap dans la fenêtre live (si elle est encore ouverte — sinon les
        # widgets sont détruits et setText lèverait une RuntimeError).
        s = self._agent_summary
        win = self._agent_win
        if s and win is not None and self._agent_status_label is not None:
            try:
                self._agent_status_label.setText(
                    f"✅ Terminé — {s.get('found', 0)}/{s.get('agents', 0)} agents ont trouvé l'erreur<br>"
                    f"wall {s.get('wall_s', 0):.1f}s · agrégé {s.get('aggregate_tps', 0):.1f} t/s<br>"
                    f"{s.get('kv', '')}"
                )
            except RuntimeError:
                pass  # fenêtre déjà fermée / détruite

    def _agent_ui_error(self, msg: str):
        self._append_agent(f"❌ {msg}\n")
        self._running = False
        self.agent_run_btn.setEnabled(True)
        self.agent_stop_btn.setEnabled(False)
