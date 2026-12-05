"""Backend FastAPI : API + front de ROCmFP4 Manager.

Le module ne contient aucune logique métier : il traduit des requêtes HTTP en
appels sur ``ServerManager`` / ``Config`` (les mêmes objets que l'app Qt), et
expose les événements internes en Server-Sent Events.
"""

import asyncio
import json
import re
import time
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import (
    HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from src.core.api_keys import ApiKeyStore
from src.core.applog import get as get_log
from src.core.model_manager import ModelManager
from src.core.server_manager import ServerManager
from src.utils.config import Config
from src.web import bench as bench_mod
from src.web import chat as chat_tools
from src.web import forms
from src.web import hf as hf_mod
from src.web.auth import COOKIE_NAME, PUBLIC_PATHS, AuthManager
from src.web.files import MODEL_EXTENSIONS, PathNotAllowed, list_dir, roots_for

WEB_DIR = Path(__file__).parent
TEMPLATES = Jinja2Templates(directory=str(WEB_DIR / "templates"))


def _now() -> str:
    return time.strftime("%H:%M:%S")


_INSTANCE_NAME_RE = re.compile(r"^Instance\s*\d+\s*\((.*)\)\s*$")

# Jetons sans intérêt pour identifier un modèle : quantification, format,
# moteur, suffixes de découpage.
_NOISE_TOKENS = {
    "nvfp4", "fp4", "fp8", "int8", "bf16", "fp16", "gguf", "infernix", "ninfer",
    "hgn", "dense8", "imatrix", "mtp", "dflash", "dflash2", "split", "ud",
    "q4_k_m", "q4_0", "q5_k_m", "q6_k", "q8_0", "iq3_xxs", "iq3_s", "q3",
    "rocmfp4", "rocmfpx", "coherent", "qualityplus", "of",
}

# Un nom saisi qui parle du modèle (« Qwen3.8 Flash Beelink Only ») est plus
# parlant qu'une reconstruction depuis le fichier.
_MODEL_HINT_RE = re.compile(
    r"(?i)qwen|llama|mistral|mixtral|gemma|phi|deepseek|step|ling|laguna|poolside|granite|gpt-oss")


def _engine_label(config, model_path: str) -> str:
    """Moteur associé à un modèle, pour le libellé d'instance."""
    name = Path(model_path).name.lower()
    if not name:
        return ""
    if config.is_halogen_model(model_path) or name.endswith(".hgn"):
        return "Halogen"
    if config.is_lucebox_model(model_path):
        return "Lucebox"
    if config.is_infernix_engine(model_path) or name.endswith(".infernix"):
        return "Infernix"
    if name.endswith(".ninfer"):
        return "NInfer"
    if name.endswith(".gguf"):
        return "GGUF"
    return ""


def _short_model_name(config, model_path: str) -> str:
    """Nom de modèle lisible : « Qwen3.8 Flash Next Uncensored ».

    On part du **nom de fichier** : ``display_model_name()`` privilégie le
    dossier (``qwen38-flash-next-dense8-uncensored``), moins parlant que
    ``Qwen3.8-Flash-Next-Uncensored-NVFP4-Infernix``.
    """
    if not model_path:
        return ""
    base = re.sub(r"-\d{5}-of-\d{5}", "", Path(model_path).stem)
    tokens = [t for t in re.split(r"[-_\s]+", base) if t]
    kept = [t for t in tokens
            if t.lower() not in _NOISE_TOKENS and not t.isdigit()]
    if not kept:
        kept = re.split(r"[-_\s]+", config.display_model_name(model_path) or base)
    # Les noms de fichiers sont souvent en minuscules : on remet une capitale.
    kept = [t[:1].upper() + t[1:] if t.islower() else t for t in kept]
    return " ".join(kept)[:52].strip()


def _instance_label(config, instance_id: str) -> str:
    """« 5 · Qwen4 35B OpenUncensored · Infernix ».

    Le numéro reste en tête (il identifie l'instance), puis le modèle, puis le
    moteur quand il n'apparaît pas déjà.
    """
    model = config.instance_value(instance_id, "last_model", "")
    raw = str(config.instance_value(instance_id, "name", "") or "")
    given = _INSTANCE_NAME_RE.match(raw)
    short = (given.group(1) if given else raw).strip()

    if not short or not _MODEL_HINT_RE.search(short):
        derived = _short_model_name(config, model)
        if derived:
            short = derived

    engine = _engine_label(config, model)
    if engine and short and engine.lower() not in short.lower():
        short = f"{short} · {engine}"
    return f"{instance_id} · {short}" if short else f"{instance_id}"


def create_app(config: Optional[Config] = None,
               server_manager: Optional[ServerManager] = None,
               bind_host: str = "127.0.0.1") -> FastAPI:
    """Construit l'application ; les dépendances sont injectables pour les tests."""
    cfg = config or Config()
    manager = server_manager or ServerManager(cfg)
    auth = AuthManager(cfg, bind_host=bind_host)

    app = FastAPI(title="ROCmFP4 Manager", docs_url=None, redoc_url=None)
    app.state.config = cfg
    app.state.manager = manager
    app.state.auth = auth
    app.mount("/static", StaticFiles(directory=str(WEB_DIR / "static")), name="static")

    log = get_log()

    # -- authentification -------------------------------------------------
    @app.middleware("http")
    async def _guard(request: Request, call_next):
        path = request.url.path
        if (not auth.required or path in PUBLIC_PATHS
                or path.startswith("/static/") or path == "/login"):
            return await call_next(request)
        token = auth.token_from_headers(request.headers.get("cookie", ""))
        if auth.valid(token):
            return await call_next(request)
        if path.startswith("/api/"):
            return JSONResponse({"error": "authentification requise"}, status_code=401)
        return RedirectResponse("/login", status_code=303)

    # -- HuggingFace (recherche + téléchargements) et benchmarks -----------
    # Les deux registres vivent dans l'application : les téléchargements et les
    # benchmarks survivent à la requête HTTP qui les a lancés, et leur avancement
    # est relu par polling SSE.
    app.state.downloads = hf_mod.DownloadHub(cfg)
    hf_mod.register(app, cfg, app.state.downloads)
    bench_mod.register(app, cfg, manager)
    app.state.bench_jobs = getattr(app.state, "bench_jobs", None)

    # -- pages ------------------------------------------------------------
    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        return RedirectResponse("/server", status_code=303)

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request, error: str = ""):
        return TEMPLATES.TemplateResponse(
            request, "login.html", {"error": error, "auth_needed": auth.required})

    @app.post("/login")
    def login_submit(request: Request, password: str = Form("")):
        token = auth.login(password)
        if not token:
            return RedirectResponse("/login?error=1", status_code=303)
        target = "/server"
        response = RedirectResponse(target, status_code=303)
        response.set_cookie(COOKIE_NAME, token, httponly=True, samesite="lax",
                            max_age=12 * 3600)
        return response

    @app.get("/logout")
    def logout(request: Request):
        auth.logout(auth.token_from_headers(request.headers.get("cookie", "")))
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie(COOKIE_NAME)
        return response

    # -- API --------------------------------------------------------------
    @app.get("/api/health")
    def health():
        return {"ok": True, "service": "rocmfp4-web", "time": _now()}

    @app.get("/api/status")
    def status():
        instances = []
        for iid in manager.ids():
            ctrl = manager.controller(iid)
            instances.append({
                "id": iid,
                "name": cfg.instance_value(iid, "name", f"Instance {iid}"),
                "label": _instance_label(cfg, iid),
                "port": cfg.instance_value(iid, "port", 1412),
                "adapter_port": int(cfg.instance_value(iid, "port", 1412)) + 1,
                "bind_host": cfg.instance_value(
                    iid, "host", cfg.get("host", "127.0.0.1")) or "127.0.0.1",
                "autostart": bool(cfg.instance_value(iid, "autostart", False)),
                "model": Path(cfg.instance_value(iid, "last_model", "")).name,
                "model_path": cfg.instance_value(iid, "last_model", ""),
                "running": ctrl.is_running,
                "pid": ctrl.pid,
                "model_name": getattr(ctrl, "_model_name", "") or "",
                # Le moteur n'exige une clé que si elle est activée sur
                # l'instance (--api-key) ; l'adaptateur, lui, dépend des clés
                # nommées globales.
                "requires_key": bool(cfg.instance_value(iid, "api_key_enabled", False)
                                     and cfg.instance_value(iid, "api_key", "")),
                "tokens_per_sec": round(ctrl.tokens_per_sec or 0, 1),
                "last_prefill_s": round(ctrl.last_prefill_s or 0, 2),
            })
        return {"instances": instances, "any_running": manager.any_running()}

    @app.get("/api/instances")
    def instances():
        return status()

    def _controller(instance_id: str):
        if instance_id not in manager.ids():
            raise HTTPException(404, f"instance {instance_id} inconnue")
        return manager.controller(instance_id)

    @app.post("/api/instances/{instance_id}/start")
    def start_instance(instance_id: str, payload: dict = None):
        ctrl = _controller(instance_id)
        inst = cfg.get_instance(instance_id)
        model = (payload or {}).get("model") or inst.get("last_model", "")
        if not model:
            raise HTTPException(409, "aucun modèle sélectionné pour cette instance")
        try:
            ok = ctrl.start(model, inst.get("last_mtp_model", ""),
                            inst.get("last_mmproj_model", ""))
        except Exception as exc:  # moteur absent, modèle illisible…
            raise HTTPException(500, f"{type(exc).__name__}: {exc}") from exc
        if not ok:
            raise HTTPException(409, ctrl.last_error or "le moteur a refusé de démarrer")
        log.info("web: instance %s démarrée", instance_id)
        return {"ok": True, "running": ctrl.is_running}

    @app.post("/api/instances/{instance_id}/stop")
    def stop_instance(instance_id: str):
        ctrl = _controller(instance_id)
        ctrl.stop()
        log.info("web: instance %s arrêtée", instance_id)
        return {"ok": True, "running": ctrl.is_running}

    @app.post("/api/instances/{instance_id}/restart")
    def restart_instance(instance_id: str):
        ctrl = _controller(instance_id)
        inst = cfg.get_instance(instance_id)
        ctrl.stop()
        time.sleep(0.5)
        ok = ctrl.start(inst.get("last_model", ""), inst.get("last_mtp_model", ""),
                        inst.get("last_mmproj_model", ""))
        return {"ok": bool(ok), "running": ctrl.is_running}

    @app.post("/api/instances/{instance_id}/model")
    def set_model(instance_id: str, payload: dict):
        ctrl = _controller(instance_id)
        path = (payload or {}).get("path", "")
        if not path:
            raise HTTPException(422, "chemin manquant")
        cfg.set_instance_value(instance_id, "last_model", path)
        cfg.save()
        return {"ok": True, "model": Path(path).name, "running": ctrl.is_running}

    @app.post("/api/instances/{instance_id}/port")
    def set_port(instance_id: str, payload: dict):
        """Change le port d'écoute d'une instance.

        Les doublons sont volontairement acceptés : plusieurs instances
        partagent souvent le même port dans cette installation (une seule
        écoute à la fois). Un moteur en cours garde son ancien port jusqu'au
        redémarrage.
        """
        ctrl = _controller(instance_id)
        try:
            port = int((payload or {}).get("port"))
        except (TypeError, ValueError):
            raise HTTPException(422, "port invalide")
        if not 1024 <= port <= 65535:
            raise HTTPException(422, "le port doit être entre 1024 et 65535")
        cfg.set_instance_value(instance_id, "port", port)
        cfg.save()
        log.info("web: instance %s sur le port %s", instance_id, port)
        return {"ok": True, "port": port, "running": ctrl.is_running,
                "restart_required": bool(ctrl.is_running)}

    @app.post("/api/instances")
    def add_instance():
        iid = manager.add_instance()
        log.info("web: instance %s ajoutée", iid)
        return {"ok": True, "id": iid}

    @app.delete("/api/instances/{instance_id}")
    def delete_instance(instance_id: str):
        ctrl = _controller(instance_id)
        if len(manager.ids()) <= 1:
            raise HTTPException(409, "impossible de supprimer la dernière instance")
        was_running = ctrl.is_running
        if was_running:
            ctrl.stop()
            time.sleep(1.0)
        manager.remove_instance(instance_id)
        log.info("web: instance %s supprimée", instance_id)
        return {"ok": True, "stopped": was_running}

    # -- fichiers (toujours côté serveur) ---------------------------------
    @app.get("/api/fs/list")
    def fs_list(path: str = "", show_all: bool = False):
        roots = roots_for(cfg.get("models_path", ""), [str(Path.home())])
        try:
            return list_dir(path, roots,
                            extensions=None if show_all else MODEL_EXTENSIONS,
                            show_files=True)
        except PathNotAllowed as exc:
            raise HTTPException(403, str(exc)) from exc

    # -- SSE ---------------------------------------------------------------
    def _sse(event: str, data) -> str:
        if not isinstance(data, str):
            data = json.dumps(data, ensure_ascii=False)
        return f"event: {event}\ndata: {data}\n\n"

    @app.get("/api/instances/{instance_id}/logs")
    async def logs_stream(instance_id: str, request: Request):
        """Flux de logs en Server-Sent Events.

        Générateur **asynchrone** : à l'arrêt du service, Starlette annule la
        tâche et la connexion se ferme aussitôt. Un générateur synchrone
        s'exécutait dans un thread du pool, impossible à interrompre — chaque
        redémarrage attendait le délai de systemd puis tuait le processus
        (SIGABRT, core dump).
        """
        ctrl = _controller(instance_id)
        backlog = ctrl.logs[-200:]
        loop = asyncio.get_running_loop()
        events: "asyncio.Queue[tuple[str, object]]" = asyncio.Queue(maxsize=2000)

        def put(item):
            try:
                events.put_nowait(item)
            except asyncio.QueueFull:
                pass

        def listener(iid, event, data):
            if iid == instance_id:
                loop.call_soon_threadsafe(put, (event, data))

        async def stream():
            for line in backlog:
                yield _sse("log", line)
            manager.add_listener(listener)
            try:
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        event, data = await asyncio.wait_for(events.get(), timeout=10)
                    except asyncio.TimeoutError:
                        yield ": ping\n\n"
                        continue
                    if event == "log":
                        yield _sse("log", data)
                    else:
                        yield _sse("state", {"event": event, "data": data})
            finally:
                manager.remove_listener(listener)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # -- pages applicatives -----------------------------------------------
    @app.get("/server", response_class=HTMLResponse)
    def server_page(request: Request, instance: str = ""):
        iid = instance or _default_instance()
        data = status()
        current = next((i for i in data["instances"] if i["id"] == iid),
                       data["instances"][0] if data["instances"] else None)
        return TEMPLATES.TemplateResponse(request, "server.html", {
            "instances": data["instances"],
            "current": current,
            "auth_required": auth.required,
            "named_keys": ApiKeyStore(cfg).enforcing,
        })


    # -- modèles ----------------------------------------------------------
    @app.get("/api/models")
    def models_list():
        scanner = ModelManager(Path(cfg.models_path))
        try:
            items = scanner.scan_models()
        except Exception as exc:
            raise HTTPException(500, f"lecture du dossier impossible : {exc}") from exc
        out = []
        for item in items:
            path = str(item.get("path", ""))
            out.append({
                "path": path,
                "name": item.get("name") or Path(path).name,
                "display": cfg.display_model_name(path),
                # scan_models() donne des Go, pas des octets
                "size": round(float(item.get("size_gb") or 0) * (1024 ** 3)),
                "group": item.get("group", ""),
                "parts": item.get("part_count", 1),
                "mtp": item.get("is_mtp", False),
            })
        return {"models": out, "root": str(cfg.models_path)}

    # -- réglages ---------------------------------------------------------
    def _public_settings() -> dict:
        out = {}
        for field in forms.GLOBAL_FIELDS:
            key = field[0]
            value = cfg.get(key, forms.GLOBAL_DEFAULTS.get(key, ""))
            if field[2] == "password":
                out[key] = "" if not value else "•" * 8
                out[key + "_set"] = bool(value)
            else:
                out[key] = value
        return out

    @app.get("/api/settings")
    def settings_get():
        return _public_settings()

    @app.put("/api/settings")
    def settings_put(payload: dict):
        try:
            values = forms.clean(payload, forms.GLOBAL_FIELDS)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        # Un champ secret laissé vide ne doit pas effacer la valeur existante
        # (le formulaire affiche des puces à la place du secret).
        for secret in ("web_password", "hf_token"):
            if values.get(secret, None) == "":
                values.pop(secret)
        for key, value in values.items():
            cfg.set(key, value)
        cfg.save()
        log.info("web: réglages globaux mis à jour (%s)", ", ".join(values) or "aucun")
        return _public_settings()

    def _model_record(path: str) -> dict:
        stored = cfg.get_model_settings(path)
        result = {}
        for field in forms.FIELDS:
            key = field[0]
            if key in stored:
                result[key] = stored[key]
            else:
                result[key] = cfg.get_model_setting(path, key, "" if field[2] != "bool" else False)
        return result

    @app.get("/api/model-settings")
    def model_settings_get(path: str = ""):
        if not path:
            raise HTTPException(422, "chemin manquant")
        return {"path": path, "settings": _model_record(path),
                "display": cfg.display_model_name(path)}

    @app.put("/api/model-settings")
    def model_settings_put(payload: dict):
        path = (payload or {}).get("path", "")
        if not path:
            raise HTTPException(422, "chemin manquant")
        try:
            values = forms.clean(payload.get("settings", {}))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        cfg.set_model_settings(path, values)
        cfg.save()
        log.info("web: profil de %s mis à jour", Path(path).name)
        return {"ok": True, "path": path, "settings": _model_record(path)}

    # -- clés API nommées -------------------------------------------------
    @app.get("/api/keys")
    def keys_list():
        store = ApiKeyStore(cfg)
        return {
            "enabled": store.enabled,
            "keys": [{k: v for k, v in entry.items() if k != "key"} |
                     {"masked": "sk-" + "•" * 8 + entry.get("key", "")[-4:]}
                     for entry in store.keys()],
        }

    @app.post("/api/keys")
    def keys_create(payload: dict):
        store = ApiKeyStore(cfg)
        name = (payload or {}).get("name", "").strip() or "clé"
        entry = store.add(name)
        return {"ok": True, "entry": entry}

    @app.post("/api/keys/enabled")
    def keys_enabled(payload: dict):
        store = ApiKeyStore(cfg)
        store.set_enabled(bool((payload or {}).get("enabled")))
        return {"ok": True, "enabled": store.enabled}

    @app.delete("/api/keys/{key_id}")
    def keys_delete(key_id: str):
        ApiKeyStore(cfg).remove(key_id)
        return {"ok": True}

    @app.post("/api/keys/{key_id}/toggle")
    def keys_toggle(key_id: str):
        store = ApiKeyStore(cfg)
        for entry in store.keys():
            if entry.get("id") == key_id:
                # La valeur est calculée AVANT store.update(), qui modifie
                # l'entrée en place : sinon on renvoie l'ancien état.
                new_state = not entry.get("enabled", True)
                store.update(key_id, enabled=new_state)
                return {"ok": True, "enabled": new_state}
        raise HTTPException(404, "clé inconnue")

    # -- assistant ---------------------------------------------------------
    @app.post("/api/chat")
    async def chat_endpoint(payload: dict):
        """Conversation avec le modèle chargé, avec appels d'outils.

        Le modèle peut interroger l'état du serveur, lire/écrire des fichiers
        et exécuter des commandes ; chaque étape est diffusée en SSE pour que
        l'interface montre ce qui se passe au lieu d'attendre en silence.
        """
        loop = asyncio.get_running_loop()
        events: "asyncio.Queue[tuple[str, object]]" = asyncio.Queue(maxsize=2000)

        def emit(kind: str, data=None):
            loop.call_soon_threadsafe(events.put_nowait, (kind, data))

        def worker():
            try:
                chat_tools.run_agent(cfg, manager, payload, emit)
            except Exception as exc:  # moteur absent, JSON invalide…
                log.error("chat: %s", exc)
                emit("error", str(exc))
            finally:
                emit("done", None)

        loop.run_in_executor(None, worker)

        async def stream():
            while True:
                kind, data = await events.get()
                # Tout est encodé en JSON : un jeton peut commencer par une
                # espace (perdue par le lecteur SSE) ou contenir un saut de ligne.
                yield f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                if kind == "done":
                    break

        return StreamingResponse(
            stream(), media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # -- pages -------------------------------------------------------------
    def _default_instance() -> str:
        """Instance affichée par défaut : celle qui tourne, sinon la première."""
        for iid in manager.ids():
            if manager.controller(iid).is_running:
                return iid
        return manager.ids()[0] if manager.ids() else "1"

    @app.get("/models", response_class=HTMLResponse)
    def models_page(request: Request, instance: str = ""):
        iid = instance or _default_instance()
        data = status()
        current = next((i for i in data["instances"] if i["id"] == iid), None)
        return TEMPLATES.TemplateResponse(request, "models.html", {
            "active": "models", "instances": data["instances"], "current": current,
            "auth_required": auth.required,
        })

    @app.get("/config", response_class=HTMLResponse)
    def config_page(request: Request, instance: str = "", path: str = ""):
        iid = instance or _default_instance()
        inst = cfg.get_instance(iid)
        model_path = path or inst.get("last_model", "")
        data = status()
        current = next((i for i in data["instances"] if i["id"] == iid), None)
        return TEMPLATES.TemplateResponse(request, "config.html", {
            "active": "config", "instances": data["instances"], "current": current,
            "model_path": model_path,
            "display": cfg.display_model_name(model_path) if model_path else "",
            "groups": forms.grouped(forms.FIELDS),
            "values": _model_record(model_path) if model_path else {},
            "auth_required": auth.required,
        })

    @app.get("/settings", response_class=HTMLResponse)
    def settings_page(request: Request):
        return TEMPLATES.TemplateResponse(request, "settings.html", {
            "active": "settings", "groups": forms.grouped(forms.GLOBAL_FIELDS),
            "values": _public_settings(), "auth_required": auth.required,
        })

    @app.get("/chat", response_class=HTMLResponse)
    def chat_page(request: Request, instance: str = ""):
        iid = instance or _default_instance()
        data = status()
        current = next((i for i in data["instances"] if i["id"] == iid), None)
        return TEMPLATES.TemplateResponse(request, "chat.html", {
            "active": "chat", "instances": data["instances"], "current": current,
            "auth_required": auth.required,
            "commands_allowed": bool(cfg.get("chat_commands", True)),
        })

    @app.get("/bench", response_class=HTMLResponse)
    def bench_page(request: Request, instance: str = ""):
        iid = instance or _default_instance()
        data = status()
        current = next((i for i in data["instances"] if i["id"] == iid), None)
        return TEMPLATES.TemplateResponse(request, "bench.html", {
            "active": "bench", "instances": data["instances"], "current": current,
            "auth_required": auth.required,
            "agent_prompt": bench_mod._AGENT_PROMPT,
        })

    @app.get("/keys", response_class=HTMLResponse)
    def keys_page(request: Request):
        return TEMPLATES.TemplateResponse(request, "keys.html", {
            "active": "keys", "auth_required": auth.required,
        })

    return app
