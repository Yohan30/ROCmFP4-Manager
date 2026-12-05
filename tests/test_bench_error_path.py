"""Régression : le chemin d'erreur du benchmark doit atteindre la boîte de dialogue.

``_notify_error`` est appelé depuis le thread du bench. Il utilisait
``QMetaObject.invokeMethod(self, "_show_error", …)`` : deux fautes cumulées —
``QMetaObject``/``Q_ARG`` n'étaient pas importés au niveau du module (NameError),
et ``_show_error`` n'étant pas un ``@Slot``, l'invocation renvoyait False même
après correction de l'import. Résultat : aucune boîte de dialogue, et l'onglet
restait bloqué sur « Benchmark running… » avec le bouton désactivé.
"""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402


@pytest.fixture(scope="module")
def app():
    instance = QApplication.instance() or QApplication([])
    yield instance


@pytest.fixture()
def bench(app, monkeypatch):
    from src.utils.config import Config
    from src.core.rocmfpx_manager import ROCmFPXManager
    from src.ui.bench_tab import BenchTab

    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: None)
    tab = BenchTab(Config(), ROCmFPXManager())
    tab._running = True
    tab.run_btn.setEnabled(False)
    yield tab
    tab.deleteLater()


def test_notify_error_atteint_show_error(bench, app):
    seen = []
    bench._show_error = lambda msg: seen.append(msg)
    # Rebranche comme le fait __init__ (le signal est connecté au vrai slot).
    bench._ui_error.disconnect()
    bench._ui_error.connect(bench._show_error)

    bench._notify_error("modèle absent")
    app.processEvents()
    assert seen == ["modèle absent"]


def test_notify_error_reactive_le_bouton(bench, app):
    """Le slot réel _show_error doit rendre l'onglet utilisable."""
    bench._notify_error("llama-bench introuvable")
    app.processEvents()
    assert bench._running is False
    assert bench.run_btn.isEnabled() is True


def test_append_output_via_signal(bench, app):
    bench._append_output("ligne de test")
    app.processEvents()
    assert "ligne de test" in bench.output_text.toPlainText()
