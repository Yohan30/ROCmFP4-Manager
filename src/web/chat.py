"""Assistant intégré : discuter avec le modèle chargé et agir sur la machine.

Le modèle reçoit une liste d'outils (état du serveur, fichiers, exécution de
commandes) et peut les appeler en boucle avant de répondre. Tout passe par le
backend : le navigateur ne voit que des événements SSE.

Garde-fous sur l'exécution de commandes, parce qu'un modèle qui se trompe ne
doit pas pouvoir casser la machine :

- répertoire de travail obligatoirement sous une racine autorisée ;
- motifs destructeurs refusés (formatage, arrêt de la machine, suppression
  récursive de la racine…) ;
- délai borné, sortie tronquée ;
- désactivable depuis les réglages (``chat_commands``).
"""

import json
import os
import re
import subprocess
from pathlib import Path

import requests

from . import engine

MAX_OUTPUT = 4000
MAX_ROUNDS = 6
DEFAULT_TIMEOUT = 120

# Commandes refusées : elles détruisent des données ou coupent la machine.
_FORBIDDEN = [
    (re.compile(r"\brm\s+(-[a-zA-Z]*\s+)*-(rf|fr)\s+/(\s|$)"), "suppression de la racine"),
    (re.compile(r"\bmkfs(\.\w+)?\b"), "formatage de système de fichiers"),
    (re.compile(r"\bdd\b[^|;]*\bof=/dev/(sd|nvme|hd|vd)"), "écriture brute sur un disque"),
    (re.compile(r":\(\)\s*\{.*\};\s*:"), "bombe fork"),
    (re.compile(r"\b(shutdown|reboot|poweroff|halt)\b"), "arrêt de la machine"),
    (re.compile(r"\b(useradd|userdel|passwd)\b"), "gestion des comptes"),
    (re.compile(r"\bchmod\s+-R\s+777\s+/\s*$"), "permissions globales"),
    (re.compile(r">\s*/dev/(sd|nvme)"), "écriture brute sur un disque"),
]


TOOL_SPECS = [
    {
        "type": "function",
        "function": {
            "name": "server_status",
            "description": "État des instances : port, modèle, moteur en cours, PID.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "server_action",
            "description": "Démarre, arrête ou redémarre le moteur d'une instance.",
            "parameters": {
                "type": "object",
                "properties": {
                    "instance": {"type": "string", "description": "Numéro d'instance, ex. '5'"},
                    "action": {"type": "string", "enum": ["start", "stop", "restart"]},
                },
                "required": ["instance", "action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "Liste un dossier du serveur (chemins autorisés seulement).",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Lit un fichier texte du serveur (tronqué).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "max_bytes": {"type": "integer", "description": "défaut 8000"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Écrit un fichier texte (racines autorisées uniquement).",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "Exécute une commande shell (compilation, git, tests…). "
                           "Répertoire de travail obligatoire, sortie renvoyée.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "cwd": {"type": "string", "description": "répertoire d'exécution"},
                    "timeout": {"type": "integer", "description": "secondes, défaut 120, max 600"},
                },
                "required": ["command", "cwd"],
            },
        },
    },
]


def allowed_roots(config) -> list:
    """Racines où l'assistant peut lire, écrire et exécuter."""
    project = Path(__file__).resolve().parent.parent.parent
    candidates = [
        config.get("models_path", ""),
        str(project),
        str(Path.home() / "Infernix"),
        str(Path.home() / "ROCmFPX-profiles"),
        str(Path.home() / "models"),
    ]
    roots = []
    for candidate in candidates:
        if not candidate:
            continue
        path = Path(candidate).expanduser()
        if path.is_dir():
            roots.append(path.resolve())
    return roots


def _within(path: Path, roots: list) -> bool:
    return any(path == root or root in path.parents for root in roots)


def _resolve(path: str, roots: list) -> Path:
    target = Path(path).expanduser()
    if not target.is_absolute():
        target = roots[0] / target
    resolved = target.resolve()
    if not _within(resolved, roots):
        raise ValueError(f"chemin hors des racines autorisées : {resolved}")
    return resolved


def system_prompt(config, instances: list) -> str:
    """Instructions données au modèle, avec l'état réel de la machine."""
    lines = [
        "Tu es l'assistant d'administration de ROCmFP4 Manager, sur une machine "
        "Beelink (Strix Halo, 124 Go de RAM) avec une RTX 5090 en eGPU.",
        "Tu aides à piloter les moteurs d'inférence locaux, gérer les modèles et "
        "compiler des binaires.",
        "",
        "Règles :",
        "- Vérifie l'état (`server_status`) avant toute action sur un moteur.",
        "- N'exécute de commande que dans les répertoires du projet ou des modèles.",
        "- Explique en une phrase ce que tu vas faire avant un appel d'outil.",
        "- Après une compilation ou une action, rapporte le résultat réel (code de "
        "sortie, erreurs), sans supposer que ça a marché.",
        "- Réponds en français, de façon concise.",
        "",
        "Instances :",
    ]
    for inst in instances:
        state = "en marche" if inst["running"] else "arrêtée"
        lines.append(
            f"- {inst['id']} · {inst.get('name', '')} — port {inst['port']}, "
            f"{state}, modèle {inst.get('model') or 'aucun'}")
    lines.append("")
    lines.append(f"Dossier des modèles : {config.get('models_path', '')}")
    lines.append(f"Projet : {Path(__file__).resolve().parent.parent.parent}")
    for key, label in (("ninfer_binary", "binaire Infernix"),
                       ("rocmfpx_path", "dossier ROCmFPX")):
        value = config.get(key, "")
        if value:
            lines.append(f"{label.capitalize()} : {value}")
    return "\n".join(lines)


def _engine_base(config, manager, instance_id: str) -> tuple:
    """URL de base du moteur et en-tête d'authentification éventuel."""
    return engine.engine_endpoint(config, instance_id)


# --- outils ---------------------------------------------------------------

def execute_tool(name: str, args: dict, context: dict) -> str:
    """Exécute un outil et renvoie le texte rendu au modèle."""
    config = context["config"]
    manager = context["manager"]
    roots = context["roots"]
    args = args or {}

    if name == "server_status":
        rows = []
        for iid in manager.ids():
            ctrl = manager.controller(iid)
            rows.append({
                "instance": iid,
                "nom": config.instance_value(iid, "name", f"Instance {iid}"),
                "port": config.instance_value(iid, "port", 1412),
                "modele": config.instance_value(iid, "last_model", ""),
                "en_marche": ctrl.is_running,
                "pid": ctrl.pid,
            })
        return json.dumps(rows, ensure_ascii=False, indent=1)

    if name == "server_action":
        iid = str(args.get("instance", ""))
        action = args.get("action", "")
        if iid not in manager.ids():
            return f"Erreur : instance {iid} inconnue"
        ctrl = manager.controller(iid)
        if action == "stop":
            ctrl.stop()
            return f"Instance {iid} arrêtée"
        if action in ("start", "restart"):
            if action == "restart" and ctrl.is_running:
                ctrl.stop()
            model = config.instance_value(iid, "last_model", "")
            if not model:
                return f"Erreur : aucun modèle sélectionné pour l'instance {iid}"
            ok = ctrl.start(model,
                            config.instance_value(iid, "last_mtp_model", ""),
                            config.instance_value(iid, "last_mmproj_model", ""))
            return (f"Instance {iid} démarrée" if ok
                    else f"Échec du démarrage : {ctrl.last_error or 'refusé par le moteur'}")
        return "Erreur : action inconnue"

    if name == "list_dir":
        try:
            target = _resolve(args.get("path", ""), roots)
        except ValueError as exc:
            return f"Erreur : {exc}"
        if not target.is_dir():
            return f"Erreur : {target} n'est pas un dossier"
        entries = []
        for child in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            if child.name.startswith("."):
                continue
            suffix = "/" if child.is_dir() else ""
            size = "" if child.is_dir() else f"  {child.stat().st_size} o"
            entries.append(f"{child.name}{suffix}{size}")
        return "\n".join(entries[:300]) or "(dossier vide)"

    if name == "read_file":
        try:
            target = _resolve(args.get("path", ""), roots)
        except ValueError as exc:
            return f"Erreur : {exc}"
        limit = min(int(args.get("max_bytes") or 8000), 40000)
        try:
            data = target.read_bytes()[:limit]
        except OSError as exc:
            return f"Erreur de lecture : {exc}"
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return f"(binaire) {len(data)} octets lus, contenu non textuel"

    if name == "write_file":
        try:
            target = _resolve(args.get("path", ""), roots)
        except ValueError as exc:
            return f"Erreur : {exc}"
        content = str(args.get("content", ""))
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        except OSError as exc:
            return f"Erreur d'écriture : {exc}"
        return f"{target} écrit ({len(content)} caractères)"

    if name == "run_command":
        if not config.get("chat_commands", True):
            return ("Exécution de commandes désactivée dans les réglages "
                    "(chat_commands).")
        command = str(args.get("command", "")).strip()
        if not command:
            return "Erreur : commande vide"
        for pattern, reason in _FORBIDDEN:
            if pattern.search(command):
                return f"Refusé : {reason}"
        try:
            cwd = _resolve(args.get("cwd", ""), roots)
        except ValueError as exc:
            return f"Erreur : {exc}"
        timeout = max(5, min(int(args.get("timeout") or DEFAULT_TIMEOUT), 600))
        try:
            result = subprocess.run(
                command, shell=True, cwd=str(cwd), timeout=timeout,
                capture_output=True, text=True, env={**os.environ, "LC_ALL": "C.UTF-8"})
        except subprocess.TimeoutExpired:
            return f"Commande interrompue après {timeout} s"
        except OSError as exc:
            return f"Erreur d'exécution : {exc}"
        output = (result.stdout or "") + (result.stderr or "")
        if len(output) > MAX_OUTPUT:
            output = output[:MAX_OUTPUT] + f"\n… tronqué ({len(output)} caractères)"
        return f"cwd: {cwd}\ncode: {result.returncode}\n{output}".strip()

    return f"Outil inconnu : {name}"


# --- boucle d'agent -------------------------------------------------------

def _stream_completion(base: str, headers: dict, messages: list, emit,
                       model: str = "local") -> tuple:
    """Appelle le moteur en streaming ; renvoie (texte, appels d'outils)."""
    payload = {
        "model": model,
        "messages": messages,
        "tools": TOOL_SPECS,
        "tool_choice": "auto",
        "stream": True,
        "temperature": 0.2,
        "max_tokens": 2048,
    }
    text_parts, calls = [], {}

    with requests.post(f"{base}/v1/chat/completions", json=payload, headers=headers,
                       stream=True, timeout=600) as response:
        if response.status_code != 200:
            detail = response.text[:400]
            raise RuntimeError(f"moteur {response.status_code} : {detail}")
        for chunk in engine.iter_events(response):
            choices = chunk.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or {}
            piece = delta.get("content")
            if piece:
                text_parts.append(piece)
                emit("token", piece)
            for fragment in delta.get("tool_calls") or []:
                index = fragment.get("index", 0)
                slot = calls.setdefault(index, {"id": "", "name": "", "arguments": ""})
                if fragment.get("id"):
                    slot["id"] = fragment["id"]
                function = fragment.get("function") or {}
                if function.get("name"):
                    slot["name"] += function["name"]
                if function.get("arguments"):
                    slot["arguments"] += function["arguments"]

    ordered = [calls[i] for i in sorted(calls)]
    return "".join(text_parts), ordered


def run_agent(config, manager, payload: dict, emit) -> None:
    """Boucle conversation + outils. Émet des événements SSE via ``emit``."""
    instance_id = str(payload.get("instance") or "")
    if not instance_id or instance_id not in manager.ids():
        raise RuntimeError("instance inconnue")

    history = payload.get("messages") or []
    if not isinstance(history, list):
        raise RuntimeError("messages invalides")

    instances = []
    for iid in manager.ids():
        ctrl = manager.controller(iid)
        instances.append({
            "id": iid,
            "name": config.instance_value(iid, "name", f"Instance {iid}"),
            "port": config.instance_value(iid, "port", 1412),
            "model": Path(config.instance_value(iid, "last_model", "")).name,
            "running": ctrl.is_running,
        })

    messages = [{"role": "system", "content": system_prompt(config, instances)}]
    messages += [{"role": m.get("role", "user"), "content": m.get("content", "")}
                 for m in history if m.get("content")]

    base, headers = engine.engine_endpoint(config, instance_id)
    model = engine.engine_model(base, headers, config, instance_id)
    context = {"config": config, "manager": manager, "roots": allowed_roots(config)}

    for _round in range(MAX_ROUNDS):
        text, calls = _stream_completion(base, headers, messages, emit, model)
        if not calls:
            return
        assistant = {"role": "assistant", "content": text or None, "tool_calls": []}
        for call in calls:
            assistant["tool_calls"].append({
                "id": call["id"] or f"call_{len(assistant['tool_calls'])}",
                "type": "function",
                "function": {"name": call["name"], "arguments": call["arguments"] or "{}"},
            })
        messages.append(assistant)

        for call in assistant["tool_calls"]:
            name = call["function"]["name"]
            try:
                args = json.loads(call["function"]["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {}
            emit("tool_call", {"name": name, "arguments": args})
            result = execute_tool(name, args, context)
            emit("tool_result", {"name": name, "result": result})
            messages.append({
                "role": "tool",
                "tool_call_id": call["id"],
                "content": result[:MAX_OUTPUT],
            })

    emit("notice", "Limite d'appels d'outils atteinte.")
