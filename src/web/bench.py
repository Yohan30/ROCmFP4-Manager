"""Benchmarks mesurés par HTTP contre le moteur de l'instance.

Deux modes, indépendants du moteur (NInfer, Infernix, Halogen, llama-server) :

* **latence/débit** — envoie un prompt de taille connue, mesure le TTFT
  (préremplissage) et le débit de décodage, répété sur plusieurs tailles et
  plusieurs passes ;
* **agents concurrents** — N clients qui discutent en parallèle, chaque tour
  ajoutant sa réponse à l'historique : le contexte KV grandit jusqu'à la cible
  et on mesure le débit agrégé, le TTFT et la réussite de la tâche.

Les mesures viennent de ``usage`` quand le moteur le publie (tokens réels),
sinon d'une estimation ~4 caractères/jeton.
"""

import asyncio
import json
import re
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import requests
from fastapi import HTTPException, Request
from fastapi.responses import StreamingResponse

from . import engine
from .jobs import JobRegistry

MAX_PROMPT_TOKENS = 262144
MAX_RUNS = 5

_FILLER = (
    "Le serveur d'inférence local expose une API compatible OpenAI sur le port "
    "du moteur. Chaque requête est découpée en préremplissage puis décodage : "
    "le préremplissage traite le prompt entier avant que le premier jeton ne "
    "soit émis, le décodage produit ensuite les jetons un par un. "
)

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

_AGENT_FOLLOWUP = (
    "Tour {turn} : continue l'analyse en profondeur. (1) Résume en 3-4 phrases "
    "ce qui a été établi jusqu'ici. (2) Écris ensuite UN PARAGRAPHE DÉTAILLÉ "
    "(au moins 250 mots) qui étend la vérification : pose un nouvel exemple "
    "numérique complet, déroule le calcul étape par étape, donne le résultat "
    "attendu, puis commente longuement le résultat obtenu et les cas limites. "
    "Sois exhaustif, sans remplissage inutile."
)

_AGENT_SYSTEM = (
    "Tu es un débogueur expert. Réponds en français, de façon concise. "
    "Si tu identifies une erreur, cite la ligne problématique."
)


def build_prompt(target_tokens: int, salt: str = "") -> str:
    """Texte d'environ ``target_tokens`` jetons (4 caractères par jeton).

    Le préfixe porte un identifiant unique : sans lui, le cache de préfixe du
    moteur resservirait la passe précédente et le préremplissage mesuré
    (300 k t/s au lieu de ~15 k) ne voudrait plus rien dire.
    """
    target_chars = max(64, int(target_tokens) * 4)
    body = (_FILLER * (target_chars // len(_FILLER) + 1))[:target_chars]
    marker = salt or secrets.token_hex(8)
    return (f"Rapport technique n° {marker} — à analyser.\n\n" + body
            + "\n\nRésume ce rapport en une phrase, puis donne son nombre de paragraphes.")


def found_bug(text: str) -> bool:
    """Heuristique : l'agent a-t-il identifié la parité inversée (n % 2) ?"""
    if not text:
        return False
    low = text.lower()
    parity = (re.search(r"%\s*2", text) is not None or "parité" in low
              or "parity" in low or re.search(r"\bpair\b", low) is not None
              or "even" in low)
    fix = ("!=" in text or "invers" in low or "inverted" in low
           or "contraire" in low or "devrait" in low or "should" in low
           or "corrig" in low or "fix" in low or "erreur" in low
           or "bug" in low or "faux" in low or "incorrect" in low)
    return parity and fix


def kv_info(controller) -> str:
    """Taille KV déclarée par le serveur (dernière occurrence dans les logs)."""
    try:
        lines = list(getattr(controller, "logs", []) or [])
    except Exception:
        return ""
    for line in reversed(lines[-4000:]):
        match = re.search(r"kv self size \[(\d+) slots?\] = ([\d.]+) MiB", line, re.I)
        if match:
            return f"KV serveur : {match.group(2)} MiB ({match.group(1)} slots)"
    return ""


def _measure(base: str, headers: dict, payload: dict, job, agent: int | None = None):
    """Une passe streaming ; renvoie les mesures (ou lève une exception)."""
    body = dict(payload)
    body["stream"] = True
    started = time.time()
    ttft = None
    text_parts: list[str] = []
    usage = None
    last_emit = 0.0

    def request(with_usage: bool):
        call = dict(body)
        if with_usage:
            call["stream_options"] = {"include_usage": True}
        return requests.post(f"{base}/v1/chat/completions", json=call,
                             headers=headers, stream=True, timeout=900)

    response = request(True)
    if response.status_code == 400:  # moteur sans stream_options
        detail = response.text[:200]
        response.close()
        response = request(False)
        if response.status_code == 400:
            response.close()
            raise RuntimeError(f"moteur 400 : {detail}")
    try:
        if response.status_code != 200:
            raise RuntimeError(f"moteur {response.status_code} : {response.text[:300]}")
        for chunk in engine.iter_events(response):
            if job.stop.is_set():
                break
            if chunk.get("usage"):
                usage = chunk["usage"]
            choices = chunk.get("choices") or []
            if not choices:
                continue
            delta = choices[0].get("delta") or {}
            piece = delta.get("content")
            if not piece:
                continue
            if ttft is None:
                ttft = time.time() - started
            text_parts.append(piece)
            now = time.time()
            if agent is not None and now - last_emit > 0.4:
                last_emit = now
                job.emit("agent", {
                    "agent": agent,
                    "state": "décodage",
                    "tokens": (usage or {}).get("completion_tokens")
                    or engine.estimate_tokens("".join(text_parts)),
                    "elapsed": round(now - started, 2),
                })
    finally:
        response.close()

    elapsed = max(time.time() - started, 0.001)
    text = "".join(text_parts)
    usage = usage or {}
    prompt_tokens = usage.get("prompt_tokens") or engine.estimate_tokens(payload["messages"][-1]["content"])
    completion_tokens = usage.get("completion_tokens") or engine.estimate_tokens(text)
    prefill_s = ttft if ttft is not None else elapsed
    decode_s = max(elapsed - prefill_s, 0.001)
    return {
        "ttft": round(prefill_s, 3),
        "elapsed": round(elapsed, 2),
        "prompt_tokens": int(prompt_tokens),
        "completion_tokens": int(completion_tokens),
        "prefill_tps": round(prompt_tokens / prefill_s, 1) if prefill_s > 0 else 0.0,
        "decode_tps": round(completion_tokens / decode_s, 1) if completion_tokens else 0.0,
        "text": text,
        # Une passe interrompue ne doit pas entrer dans les résultats : la
        # mesure serait partielle et fausserait les médianes.
        "stopped": job.stop.is_set(),
    }


def _job_payload(config, instance_id: str, base: str, headers: dict) -> dict:
    model = engine.engine_model(base, headers, config, instance_id)
    return {"model": model, "temperature": 0.2}


# --- mode 1 : latence / débit ------------------------------------------------

def run_quick(job, config, instance_id: str, base: str, headers: dict,
              sizes: list[int], max_tokens: int, runs: int, nothink: bool) -> None:
    try:
        common = _job_payload(config, instance_id, base, headers)
        model = common["model"]
        job.emit("notice", f"{len(sizes)} taille(s) × {runs} passe(s) · modèle {model}")
        for size in sizes:
            for run in range(1, runs + 1):
                if job.stop.is_set():
                    job.emit("notice", "Arrêt demandé.")
                    return
                payload = dict(common, messages=[
                    {"role": "user", "content": build_prompt(size)}],
                    max_tokens=max_tokens)
                if nothink:
                    payload["chat_template_kwargs"] = {"enable_thinking": False}
                try:
                    result = _measure(base, headers, payload, job)
                except Exception as exc:
                    job.emit("error", f"taille {size} passe {run} : {exc}")
                    continue
                if result.pop("stopped", False):
                    job.emit("notice", f"Mesure {size} × passe {run} interrompue (ignorée).")
                    continue
                result.update(size=size, run=run)
                job.emit("run", result)
    finally:
        job.finish()
        job.emit("done", None)


# --- mode 2 : agents concurrents --------------------------------------------

def run_agents(job, config, instance_id: str, base: str, headers: dict,
               agents: int, ctx_target: int, max_tokens: int, turns: int,
               nothink: bool, prompt: str) -> None:
    started = time.time()
    results = []
    try:
        base_payload = _job_payload(config, instance_id, base, headers)
        server_ctx = engine.server_context(base, headers)
        job.emit("notice",
                 f"{agents} agent(s) × {turns} tour(s) · ctx cible {ctx_target} · "
                 f"max_tokens {max_tokens} · thinking {'OFF' if nothink else 'ON'}")
        if server_ctx and ctx_target > server_ctx:
            job.emit("notice",
                     f"⚠️ Contexte cible {ctx_target} > contexte serveur {server_ctx} : "
                     "les prompts seront tronqués.")
        if turns > 1:
            job.emit("notice", f"{turns} tours : le contexte grandit à chaque tour.")

        def one(agent_id: int) -> dict:
            messages = [{"role": "system", "content": _AGENT_SYSTEM},
                        {"role": "user", "content": prompt}]
            total_out = 0
            full_text = ""
            ttft = None
            turn_start = time.time()
            last_prompt_tokens = 0
            turns_done = 0
            error = ""
            for turn in range(1, turns + 1):
                if job.stop.is_set():
                    break
                body = dict(base_payload, messages=messages, max_tokens=max_tokens)
                if nothink:
                    body["chat_template_kwargs"] = {"enable_thinking": False}
                job.emit("agent", {
                    "agent": agent_id, "state": f"tour {turn}/{turns}",
                    "tokens": total_out, "ctx": last_prompt_tokens,
                    "ctx_target": ctx_target,
                })
                try:
                    measure = _measure(base, headers, body, job, agent=agent_id)
                except Exception as exc:
                    error = f"tour {turn} : {exc}"
                    break
                if ttft is None:
                    ttft = measure["ttft"]
                total_out += measure["completion_tokens"]
                full_text += measure["text"]
                last_prompt_tokens = measure["prompt_tokens"]
                turns_done = turn
                job.emit("agent", {
                    "agent": agent_id, "state": f"tour {turn}/{turns} fini",
                    "tokens": total_out, "ctx": last_prompt_tokens,
                    "ctx_target": ctx_target,
                })
                messages.append({"role": "assistant", "content": measure["text"]})
                if turn < turns:
                    messages.append({"role": "user",
                                     "content": _AGENT_FOLLOWUP.format(turn=turn + 1)})
            elapsed = max(time.time() - turn_start, 0.001)
            decode_span = max(elapsed - (ttft or 0), 0.001)
            done = {
                "agent": agent_id, "turns_done": turns_done,
                "ttft": round(ttft or elapsed, 2), "elapsed": round(elapsed, 2),
                "tokens": total_out,
                "tps": round(total_out / decode_span, 1) if total_out else 0.0,
                "ctx_est": last_prompt_tokens,
                "found": found_bug(full_text), "error": error,
                "text": full_text[:2000],
            }
            job.emit("agent_done", done)
            return done

        with ThreadPoolExecutor(max_workers=max(1, agents)) as pool:
            futures = [pool.submit(one, i + 1) for i in range(agents)]
            results = [f.result() for f in futures]

        wall = max(time.time() - started, 0.001)
        total_tokens = sum(r["tokens"] for r in results)
        job.emit("summary", {
            "agents": agents, "turns": turns,
            "model": base_payload["model"], "ctx_target": ctx_target,
            "ctx_server": server_ctx,
            "ctx_max_est": max((r["ctx_est"] for r in results), default=0),
            "wall_s": round(wall, 1),
            "total_tokens": total_tokens,
            "aggregate_tps": round(total_tokens / wall, 1),
            "found": sum(1 for r in results if r["found"]),
        })
    except Exception as exc:
        job.emit("error", str(exc))
    finally:
        job.finish()
        job.emit("done", None)


def register(app, config, manager, registry: JobRegistry | None = None) -> None:
    """Ajoute les routes de benchmark à l'application."""
    jobs = registry or JobRegistry()

    def _instance(instance_id: str):
        if instance_id not in manager.ids():
            raise HTTPException(404, f"instance {instance_id} inconnue")
        controller = manager.controller(instance_id)
        if not getattr(controller, "is_running", False):
            raise HTTPException(409, f"le moteur de l'instance {instance_id} n'est pas démarré")
        return controller

    def _launch(kind: str, instance_id: str, target, *args) -> dict:
        controller = _instance(instance_id)
        base, headers = engine.engine_endpoint(config, instance_id)
        job_id, job = jobs.create()
        job.emit("kv", kv_info(controller))
        threading.Thread(target=target, args=(job, config, instance_id, base, headers, *args),
                         daemon=True).start()
        return {"ok": True, "job": job_id, "kind": kind}

    @app.post("/api/bench/quick")
    def bench_quick(payload: dict):
        instance_id = str(payload.get("instance") or "")
        sizes = [int(s) for s in (payload.get("sizes") or [2048])
                 if 64 <= int(s) <= MAX_PROMPT_TOKENS]
        if not sizes:
            raise HTTPException(422, "aucune taille de prompt valide")
        runs = max(1, min(int(payload.get("runs") or 1), MAX_RUNS))
        max_tokens = max(16, min(int(payload.get("max_tokens") or 128), 8192))
        return _launch("quick", instance_id, run_quick, sizes[:4], max_tokens, runs,
                       bool(payload.get("nothink", True)))

    @app.post("/api/bench/agents")
    def bench_agents(payload: dict):
        instance_id = str(payload.get("instance") or "")
        agents = max(1, min(int(payload.get("agents") or 2), 8))
        ctx_target = max(1024, min(int(payload.get("ctx") or 32768), MAX_PROMPT_TOKENS))
        max_tokens = max(32, min(int(payload.get("max_tokens") or 1024), 8192))
        turns = max(1, min(int(payload.get("turns") or 1), 4096))
        prompt = str(payload.get("prompt") or "").strip() or _AGENT_PROMPT
        return _launch("agents", instance_id, run_agents, agents, ctx_target,
                       max_tokens, turns, bool(payload.get("nothink", True)), prompt)

    @app.post("/api/bench/{job_id}/stop")
    def bench_stop(job_id: str):
        if not jobs.stop(job_id):
            raise HTTPException(404, "tâche terminée ou inconnue")
        return {"ok": True}

    @app.get("/api/bench/{job_id}/stream")
    async def bench_stream(job_id: str, request: Request):
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(404, "tâche inconnue")

        async def stream():
            seq = 0
            idle = 0.0
            while True:
                if await request.is_disconnected():
                    break
                fresh = job.since(seq)
                for event_seq, kind, data in fresh:
                    seq = event_seq
                    yield f"event: {kind}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                if job.finished.is_set() and not fresh:
                    break
                if not fresh:
                    idle += 0.25
                    if idle >= 10:
                        idle = 0.0
                        yield ": ping\n\n"
                await asyncio.sleep(0.25)

        return StreamingResponse(
            stream(), media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    app.state.bench_jobs = jobs
