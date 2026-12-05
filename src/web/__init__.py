"""Interface web de ROCmFP4 Manager (backend FastAPI).

Le paquet réutilise ``src/core`` sans y toucher : aucun import PySide6 n'est
nécessaire côté serveur, seule la fenêtre native (``desktop.py``) en dépend.
"""
