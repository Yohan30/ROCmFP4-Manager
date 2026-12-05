"""Recherche HuggingFace et téléchargements, exécutés **sur le serveur**.

Le navigateur ne voit que des métadonnées : la requête Hub, les HEAD de taille
et l'écriture des fichiers se font sur le Beelink, dans ``models_path``. Un
poste client n'a donc jamais à télécharger ni à uploader un modèle.
"""

import asyncio
import re
import threading
import time
from pathlib import Path

from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse

from src.core.model_manager import ModelManager

REPO_RE = re.compile(r"^[\w.-]+/[\w.-]+$")
SEARCH_TTL = 300.0
DEFAULT_LIMIT = 100
MAX_LIMIT = 500

_cache: dict[tuple[str, int], tuple[float, list]] = {}
_cache_lock = threading.Lock()


def _hf():
    """Import tardif : le backend web démarre même sans huggingface_hub."""
    from src.utils.huggingface_api import HuggingFaceAPI
    return HuggingFaceAPI()


def search(query: str, limit: int = DEFAULT_LIMIT) -> list:
    """Recherche (mise en cache 5 min : les HEAD de taille sont coûteux)."""
    query = (query or "").strip()
    limit = max(1, min(int(limit or DEFAULT_LIMIT), MAX_LIMIT))
    key = (query.lower(), limit)
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < SEARCH_TTL:
            return hit[1]
    results = _hf().search_models(query, limit=limit)
    with _cache_lock:
        _cache[key] = (now, results)
    return results


def files(repo_id: str) -> dict:
    if not REPO_RE.match(repo_id or ""):
        raise HTTPException(400, "dépôt invalide (attendu : auteur/modele)")
    info = _hf().get_model_info(repo_id)
    if info.get("error"):
        raise HTTPException(502, f"Hub : {info['error']}")
    return info


def _check_filename(filename: str) -> str:
    """Chemin relatif d'un fichier du dépôt (``v2/modele.gguf`` accepté).

    Les dépôts rangent parfois leurs GGUF dans des sous-dossiers : on garde la
    structure relative, mais chaque segment doit être un nom de fichier sain
    (pas de ``..``, pas de chemin absolu, pas de segment caché).
    """
    raw = (filename or "").strip().replace("\\", "/")
    segments = [part for part in raw.split("/")]
    if not raw or raw.startswith("/") or any(
            not part or part in (".", "..") or part.startswith(".")
            for part in segments):
        raise HTTPException(400, f"chemin de fichier invalide : {filename!r}")
    return "/".join(segments)


def models_root(config) -> Path:
    """Dossier des modèles du serveur (propriété `Config` ou clé de config)."""
    root = getattr(config, "models_path", None)
    if not root:
        root = config.get("models_path", "") if hasattr(config, "get") else ""
    return Path(root or (Path.home() / "models"))


class DownloadHub:
    """État des téléchargements en cours, alimenté par les événements du manager."""

    def __init__(self, config, manager: ModelManager | None = None):
        self._config = config
        self._manager = manager or ModelManager(models_root(config))
        self._manager.add_listener(self._on_event)
        self._state: dict[int, dict] = {}
        self._lock = threading.Lock()
        self._last: dict[int, tuple[int, float]] = {}

    # -- événements du ModelManager ---------------------------------------
    def _on_event(self, event: str, data) -> None:
        data = data or {}
        task = data.get("task")
        if task is None:
            return
        now = time.time()
        with self._lock:
            entry = self._state.setdefault(int(task), {
                "id": int(task), "name": data.get("name", ""),
                "repo": data.get("repo", ""), "state": "running",
                "downloaded": 0, "total": 0, "percent": 0.0,
                "speed": 0.0, "error": "", "started": now,
            })
            if event == "download_start":
                entry.update(state="running", started=now, error="")
            elif event == "download_progress":
                downloaded = int(data.get("downloaded") or 0)
                previous = self._last.get(int(task))
                if previous and now > previous[1]:
                    entry["speed"] = (downloaded - previous[0]) / (now - previous[1])
                self._last[int(task)] = (downloaded, now)
                # Un événement de progression peut arriver juste après une
                # demande de pause : on ne touche pas à l'état ici.
                entry.update(
                    downloaded=downloaded,
                    total=int(data.get("total") or 0),
                    percent=round(float(data.get("percent") or 0), 1),
                )
            elif event == "download_paused":
                entry.update(state="paused", speed=0.0)
            elif event == "download_resumed":
                entry.update(state="running")
            elif event == "download_done":
                entry.update(state="done", percent=100.0, speed=0.0,
                             downloaded=entry["total"] or entry["downloaded"])
            elif event == "download_cancelled":
                entry.update(state="cancelled", speed=0.0)
            elif event == "download_error":
                entry.update(state="error", speed=0.0,
                             error=str(data.get("error", ""))[:300])

    # -- pilotage ----------------------------------------------------------
    def start(self, repo_id: str, filename: str, subdir: str = "",
              token: str = "") -> int:
        if not REPO_RE.match(repo_id or ""):
            raise HTTPException(400, "dépôt invalide (attendu : auteur/modele)")
        name = _check_filename(filename)
        root = models_root(self._config)
        self._manager.models_path = root
        dest = (root / subdir) if subdir else root
        try:
            dest.resolve().relative_to(root.resolve())
        except (ValueError, OSError):
            raise HTTPException(400, "sous-dossier hors du dossier des modèles")
        task = self._manager.download_model(repo_id, name, token=token or None,
                                            subdir=subdir)
        with self._lock:
            self._state.setdefault(int(task), {
                "id": int(task), "name": name, "repo": repo_id,
                "state": "running", "downloaded": 0, "total": 0,
                "percent": 0.0, "speed": 0.0, "error": "",
                "started": time.time(),
            })
        return task

    def action(self, task_id: int, action: str) -> None:
        with self._lock:
            entry = self._state.get(int(task_id))
        if entry is None:
            raise HTTPException(404, "téléchargement inconnu")
        if action == "pause":
            self._manager.pause_download(int(task_id))
        elif action == "resume":
            self._manager.resume_download(int(task_id))
        elif action == "cancel":
            self._manager.cancel_download(int(task_id))
        else:
            raise HTTPException(400, f"action inconnue : {action}")

    def snapshot(self) -> list:
        with self._lock:
            return [dict(v) for v in sorted(self._state.values(),
                                            key=lambda e: e["started"])]


def register(app, config, hub: DownloadHub) -> None:
    """Ajoute les routes HuggingFace et téléchargements à l'application."""
    import json

    @app.get("/api/hf/search")
    async def hf_search(q: str = "", limit: int = DEFAULT_LIMIT):
        loop = asyncio.get_running_loop()
        try:
            results = await loop.run_in_executor(None, search, q, limit)
        except Exception as exc:  # réseau, Hub indisponible…
            raise HTTPException(502, f"recherche impossible : {exc}") from exc
        return {"query": q, "count": len(results), "results": results}

    @app.get("/api/hf/files")
    async def hf_files(repo: str):
        loop = asyncio.get_running_loop()
        try:
            info = await loop.run_in_executor(None, files, repo)
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(502, f"lecture du dépôt impossible : {exc}") from exc
        return {
            "repo": repo,
            "gguf_files": info.get("gguf_files", []),
            "downloads": info.get("downloads", 0),
            "likes": info.get("likes", 0),
            "tags": info.get("tags", [])[:12],
        }

    @app.get("/api/downloads")
    def downloads():
        return {"downloads": hub.snapshot(), "root": str(models_root(config))}

    @app.post("/api/downloads")
    def download_start(payload: dict):
        repo = str(payload.get("repo") or "")
        names = payload.get("files") or ([payload.get("filename")] if payload.get("filename") else [])
        if not names:
            raise HTTPException(400, "aucun fichier demandé")
        subdir = str(payload.get("subdir") or "")
        if subdir and (".." in subdir or subdir.startswith("/")):
            raise HTTPException(400, "sous-dossier invalide")
        token = str(config.get("hf_token", "") or "")
        tasks = [hub.start(repo, name, subdir=subdir, token=token)
                 for name in names]
        return {"ok": True, "tasks": tasks}

    @app.post("/api/downloads/{task_id}/{action}")
    def download_action(task_id: int, action: str):
        hub.action(task_id, action)
        return {"ok": True}

    @app.get("/api/downloads/stream")
    async def download_stream(request: Request):
        """Suit l'état des téléchargements (instantané complet à chaque changement)."""

        async def stream():
            previous = ""
            idle = 0.0
            while True:
                if await request.is_disconnected():
                    break
                snapshot = hub.snapshot()
                payload = json.dumps(snapshot, ensure_ascii=False)
                if payload != previous:
                    previous = payload
                    idle = 0.0
                    yield f"event: downloads\ndata: {payload}\n\n"
                else:
                    idle += 0.5
                    if idle >= 15:
                        idle = 0.0
                        yield ": ping\n\n"
                await asyncio.sleep(0.5)

        return StreamingResponse(
            stream(), media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
