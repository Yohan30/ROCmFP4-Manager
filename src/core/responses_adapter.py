"""Adaptateur OpenAI Responses API → Chat Completions API.

Traduit les requêtes du format Responses API vers le format Chat Completions
compris par llama-server (ROCmFPX), et inversement pour les réponses.

Endpoints exposés :
    POST /v1/responses          — Créer une réponse (streaming ou non)
    GET  /v1/responses/{id}     — Récupérer une réponse stockée
    DELETE /v1/responses/{id}   — Supprimer une réponse stockée
"""

import json
import re
import time
import uuid
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from socketserver import ThreadingMixIn
from typing import Optional
from urllib.parse import urlparse

import base64
import io
import os

import requests


# ---------------------------------------------------------------------------
# Serveur HTTP multi-thread
# ---------------------------------------------------------------------------

class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
    """HTTPServer avec un thread par requête (évite le blocage)."""
    daemon_threads = True


# ---------------------------------------------------------------------------
# Génération d'IDs
# ---------------------------------------------------------------------------

def _gen_response_id() -> str:
    return "resp_" + uuid.uuid4().hex + uuid.uuid4().hex[:8]


def _gen_item_id(prefix: str = "msg") -> str:
    return f"{prefix}_" + uuid.uuid4().hex + uuid.uuid4().hex[:8]


# ---------------------------------------------------------------------------
# Compression des images (vision)
# ---------------------------------------------------------------------------

# Paramètres de compression, configurés par l'adapter (config du serveur).
# max_side <= 0 ou quality >= 100 → compression désactivée.
_image_max_side = 1024
_image_quality = 85


def _set_image_compression(max_side: int, quality: int):
    """Fixe les paramètres de compression des images (appelé par l'adapter)."""
    global _image_max_side, _image_quality
    _image_max_side = int(max_side)
    _image_quality = int(quality)


def _compress_image_url(url: str) -> str | None:
    """Redimensionne + re-encode (JPEG) une image en data URI pour réduire
    le nombre de tokens vision envoyés au modèle.

    Renvoie la nouvelle data URI (JPEG) si l'image a été traitée,
    ``None`` sinon (compression désactivée, URL non gérée, échec, ou
    aucune réduction utile).
    """
    if _image_max_side <= 0 or _image_quality >= 100:
        return None
    if not url.startswith("data:image"):
        return None  # URL distante / autre format : on ne touche pas
    try:
        from PIL import Image
        b64 = url.split(",", 1)[1] if "," in url else ""
        img = Image.open(io.BytesIO(base64.b64decode(b64)))
        w, h = img.size
        if max(w, h) <= _image_max_side and _image_quality >= 95:
            return None  # rien à gagner
        if max(w, h) > _image_max_side:
            img.thumbnail((_image_max_side, _image_max_side), Image.LANCZOS)
        if img.mode in ("RGBA", "P", "LA"):
            img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=_image_quality)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Ré-extraction des images inlinées en base64 dans du texte
# ---------------------------------------------------------------------------

# data URI image : « data:image/png;base64,AAAA... »
_DATA_URI_RE = re.compile(r"data:image/[A-Za-z0-9.+-]+;base64,[A-Za-z0-9+/=]+")


def _split_text_on_data_uris(text: str) -> list:
    """Découpe un texte autour des images base64 qu'il contient.

    Renvoie une liste de parts Chat Completions (text / image_url alternés).
    """
    parts: list = []
    pos = 0
    for m in _DATA_URI_RE.finditer(text):
        if m.start() > pos:
            chunk = text[pos:m.start()]
            if chunk.strip():
                parts.append({"type": "text", "text": chunk})
        parts.append({"type": "image_url", "image_url": {"url": m.group(0)}})
        pos = m.end()
    if pos < len(text):
        chunk = text[pos:]
        if chunk.strip():
            parts.append({"type": "text", "text": chunk})
    return parts


# Certains clients (extension « oai-compatible-copilot » de VS Code) placent une
# image reçue dans un *résultat d'outil* en la sérialisant avec JSON.stringify() :
# le LanguageModelDataPart devient un tableau d'octets JSON, p. ex.
#   {"data":{"0":137,"1":80,"2":78,...},"mimeType":"image/png"}
# Le serveur tokenise alors ces octets comme du texte (≈100k tokens pour une
# capture) au lieu de les encoder en vision (≈1k). On les reconvertit ici en
# vraie data URI, transformée ensuite en partie « image_url ».
_DATA_JSON_KEY_RE = re.compile(r'"data"\s*:\s*\{\s*"0"\s*:')
_IMAGE_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
)
_STRINGIFIED_IMAGE_MAX_BYTES = 8 * 1024 * 1024

_UNPARSED_DUMP = os.path.join(
    os.path.expanduser("~"), ".cache", "rocmfp4-manager", "vision-unparsed.log"
)
_UNPARSED_MIN_CHARS = 100_000


def _bytes_json_to_data_uri(blob: str) -> str | None:
    """Reconstruit une data URI image depuis ``{"0":137,"1":80,...}``."""
    try:
        obj = json.loads(blob)
    except Exception:
        return None
    if not isinstance(obj, dict) or not obj:
        return None
    try:
        data = bytes(int(obj[str(i)]) for i in range(len(obj)))
    except Exception:
        return None
    for magic, mime in _IMAGE_MAGIC:
        if data.startswith(magic):
            return f"data:{mime};base64," + base64.b64encode(data).decode("ascii")
    return None


def _replace_stringified_images(text: str) -> tuple[str, int]:
    """Remplace les images sérialisées en JSON d'octets par des data URI.

    Renvoie ``(texte, nombre d'images reconstruites)``.
    """
    if _DATA_JSON_KEY_RE.search(text) is None:
        return text, 0

    out: list = []
    pos = 0
    rebuilt = 0
    while True:
        hit = _DATA_JSON_KEY_RE.search(text, pos)
        if hit is None:
            break
        obj_start = text.rfind("{", max(0, hit.start() - 16), hit.start())
        # Le tableau d'octets ne contient ni accolade imbriquée ni « } » dans une
        # valeur : la première « } » le ferme, la suivante ferme l'objet englobant.
        inner_start = text.find("{", hit.start())
        inner_end = text.find("}", inner_start) if inner_start >= 0 else -1
        obj_end = text.find("}", inner_end + 1) if inner_end >= 0 else -1
        if (
            obj_start < 0
            or inner_end < 0
            or obj_end < 0
            or obj_end - obj_start > _STRINGIFIED_IMAGE_MAX_BYTES
        ):
            pos = hit.end()
            continue
        uri = _bytes_json_to_data_uri(text[inner_start : inner_end + 1])
        if uri is None:
            pos = hit.end()
            continue
        out.append(text[pos:obj_start])
        out.append(uri)
        pos = obj_end + 1
        rebuilt += 1

    if not rebuilt:
        return text, 0
    out.append(text[pos:])
    return "".join(out), rebuilt


def _hoist_content(content):
    """Extrait les images inlinées d'un contenu (str ou liste de parts).

    Traite les data URI base64 et les images sérialisées en JSON d'octets.
    Renvoie ``(nouveau_contenu, nb_images_extraites)``.
    """
    if isinstance(content, str):
        text, rebuilt = _replace_stringified_images(content)
        if "data:image/" not in text:
            return (text, 0) if rebuilt else (content, 0)
        parts = _split_text_on_data_uris(text)
        return parts, sum(1 for p in parts if p["type"] == "image_url")

    if isinstance(content, list):
        out, n = [], 0
        for p in content:
            if not isinstance(p, dict):
                out.append(p)
                continue
            t = p.get("type")
            if t == "image_url":
                iu = p.get("image_url")
                if isinstance(iu, str):  # image_url donnée directement (URL brute)
                    out.append({"type": "image_url", "image_url": {"url": iu}})
                    n += 1
                else:
                    out.append(p)
            elif t in ("text", "input_text"):
                txt = p.get("text", "")
                rebuilt = 0
                if isinstance(txt, str):
                    txt, rebuilt = _replace_stringified_images(txt)
                if isinstance(txt, str) and "data:image/" in txt:
                    sub = _split_text_on_data_uris(txt)
                    out.extend(sub)
                    n += sum(1 for s in sub if s["type"] == "image_url")
                elif rebuilt:
                    new_part = dict(p)
                    new_part["text"] = txt
                    out.append(new_part)
                else:
                    out.append(p)
            else:
                out.append(p)
        return out, n

    return content, 0


def _message_texts(content) -> list:
    """Renvoie les textes d'un contenu de message Chat Completions."""
    if isinstance(content, str):
        return [content]
    if isinstance(content, list):
        return [
            p["text"]
            for p in content
            if isinstance(p, dict) and isinstance(p.get("text"), str)
        ]
    return []


def _dump_unparsed(index: int, role: str, content) -> None:
    """Journalise l'en-tête d'un texte très long qui n'a pas pu être converti.

    Diagnostic uniquement (format d'image inattendu chez un client) : le fichier
    est écrasé au-delà de 512 Kio et ne contient que les 1200 premiers
    caractères du message concerné.
    """
    for text in _message_texts(content):
        if len(text) < _UNPARSED_MIN_CHARS:
            continue
        try:
            os.makedirs(os.path.dirname(_UNPARSED_DUMP), exist_ok=True)
            if (
                os.path.exists(_UNPARSED_DUMP)
                and os.path.getsize(_UNPARSED_DUMP) > 512 * 1024
            ):
                os.remove(_UNPARSED_DUMP)
            with open(_UNPARSED_DUMP, "a", encoding="utf-8", errors="replace") as fh:
                fh.write(
                    f"\n--- msg#{index} ({role}) : {len(text)} caractères non convertis ---\n"
                    f"{text[:1200]}\n"
                )
        except Exception:
            pass
        return


def hoist_inline_images(body: dict) -> list:
    """Transforme les images inlinées *dans du texte* en vraies parties
    ``image_url`` (in-place sur ``body``).

    Certains clients (agents VS Code, résultats d'outil renvoyant une capture)
    envoient l'image à l'intérieur d'un champ texte, soit en data URI base64,
    soit sérialisée en JSON d'octets : le serveur la tokenise alors comme des
    mots (≈100k tokens) au lieu de l'encoder en vision (≈1-13k). Cette
    conversion rétablit l'encodage vision.

    Renvoie la liste des conversions effectuées (pour le journal).
    """
    notes = []
    for i, msg in enumerate(body.get("messages", []) or []):
        if not isinstance(msg, dict) or "content" not in msg:
            continue
        new, n = _hoist_content(msg.get("content"))
        if n:
            msg["content"] = new
            notes.append(
                f"msg#{i} ({msg.get('role', '?')}) : "
                f"{n} image(s) extraite(s) du texte"
            )
        else:
            _dump_unparsed(i, msg.get("role", "?"), msg.get("content"))
    return notes


def _compress_images_in_body(body: dict) -> dict:
    """Compresse les images d'un body Chat Completions (messages) in-place.

    Parcours ``messages[*].content`` ; pour chaque part ``image_url``,
    applique ``_compress_image_url``. Ne modifie que les data URI.
    Renvoie ``True`` si au moins une image a été compressée.
    """
    if _image_max_side <= 0 or _image_quality >= 100:
        return False
    changed = False
    for msg in body.get("messages", []) or []:
        content = msg.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict) or part.get("type") != "image_url":
                continue
            iu = part.get("image_url")
            if not isinstance(iu, dict):
                continue
            url = iu.get("url", "")
            compressed = _compress_image_url(url)
            if compressed:
                iu["url"] = compressed
                changed = True
    return changed


# ---------------------------------------------------------------------------
# Traducteur de requêtes
# ---------------------------------------------------------------------------

class RequestTranslator:
    """Convertit une requête Responses API en requête Chat Completions."""

    @staticmethod
    def translate(responses_body: dict) -> dict:
        """Transforme le body Responses en body Chat Completions."""
        chat_body: dict = {}

        # --- model ---
        if "model" in responses_body:
            chat_body["model"] = responses_body["model"]

        # --- messages ---
        messages = RequestTranslator._build_messages(responses_body)
        chat_body["messages"] = messages

        # --- temperature ---
        if "temperature" in responses_body:
            chat_body["temperature"] = responses_body["temperature"]

        # --- max_output_tokens → max_tokens ---
        if "max_output_tokens" in responses_body:
            chat_body["max_tokens"] = responses_body["max_output_tokens"]

        # --- top_p ---
        if "top_p" in responses_body:
            chat_body["top_p"] = responses_body["top_p"]

        # --- Paramètres supplémentaires (pass-through) ---
        for key in ("top_k", "min_p", "frequency_penalty", "presence_penalty",
                     "repetition_penalty", "seed", "stop"):
            if key in responses_body:
                chat_body[key] = responses_body[key]

        # --- stream ---
        if "stream" in responses_body:
            chat_body["stream"] = responses_body["stream"]

        # --- text.format → response_format ---
        text_config = responses_body.get("text", {})
        text_format = text_config.get("format", {})
        if text_format:
            fmt_type = text_format.get("type", "")
            if fmt_type == "json_schema":
                chat_body["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {
                        "name": text_format.get("name", "response"),
                        "strict": text_format.get("strict", True),
                        "schema": text_format.get("schema", {}),
                    },
                }
            elif fmt_type == "json_object":
                chat_body["response_format"] = {"type": "json_object"}

        # --- tools ---
        tools = responses_body.get("tools", [])
        if tools:
            chat_tools = RequestTranslator._translate_tools(tools)
            if chat_tools:
                chat_body["tools"] = chat_tools

        # --- tool_choice ---
        if "tool_choice" in responses_body:
            tc = responses_body["tool_choice"]
            if isinstance(tc, str):
                if tc in ("none", "auto", "required"):
                    chat_body["tool_choice"] = tc
            elif isinstance(tc, dict):
                chat_body["tool_choice"] = tc

        # --- top_logprobs ---
        if "top_logprobs" in responses_body:
            chat_body["top_logprobs"] = responses_body["top_logprobs"]

        return chat_body

    @staticmethod
    def _build_messages(body: dict) -> list[dict]:
        """Construit le tableau 'messages' à partir du body Responses."""
        messages: list[dict] = []

        # 1. instructions → system message
        instructions = body.get("instructions", "")
        if instructions:
            messages.append({"role": "system", "content": instructions})

        # 2. input → user/assistant messages
        raw_input = body.get("input")

        if raw_input is None:
            return messages

        # Cas 1: string simple
        if isinstance(raw_input, str):
            messages.append({"role": "user", "content": raw_input})
            return messages

        # Cas 2: liste d'Items
        if isinstance(raw_input, list):
            for item in raw_input:
                item_type = item.get("type", "message")
                if item_type == "message":
                    role = item.get("role", "user")
                    content = RequestTranslator._extract_content(item)
                    messages.append({"role": role, "content": content})
                elif item_type == "function_call":
                    # Convertir en message assistant avec tool_calls pour le template Jinja
                    messages.append({
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [{
                            "id": item.get("call_id", ""),
                            "type": "function",
                            "function": {
                                "name": item.get("name", ""),
                                "arguments": item.get("arguments", "{}"),
                            }
                        }]
                    })
                elif item_type == "function_call_output":
                    call_id = item.get("call_id", "")
                    output = item.get("output", "")
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": str(output) if not isinstance(output, str) else output,
                    })

        return messages

    @staticmethod
    def _extract_content(item: dict) -> str | list[dict]:
        """Extrait le contenu d'un Item message (texte ou multimodal)."""
        content = item.get("content", "")

        # Cas: string simple
        if isinstance(content, str):
            text, rebuilt = _replace_stringified_images(content)
            if "data:image/" in text:
                return _split_text_on_data_uris(text)
            return text if rebuilt else content

        # Cas: liste de content parts
        if isinstance(content, list):
            parts = []
            for part in content:
                part_type = part.get("type", "")
                if part_type == "input_text" or part_type == "output_text":
                    txt = part.get("text", "")
                    # Images inlinées (base64 ou JSON d'octets) → parties image
                    if isinstance(txt, str):
                        txt, _ = _replace_stringified_images(txt)
                    if isinstance(txt, str) and "data:image/" in txt:
                        sub = _split_text_on_data_uris(txt)
                        if any(s["type"] == "image_url" for s in sub):
                            parts.extend(sub)
                            continue
                    parts.append({"type": "text", "text": txt})
                elif part_type == "input_image":
                    image_url = part.get("image_url", "")
                    # Compression locale : réduit les tokens vision envoyés au modèle
                    compressed = _compress_image_url(image_url)
                    if compressed:
                        image_url = compressed
                    parts.append({
                        "type": "image_url",
                        "image_url": {"url": image_url},
                    })
            return parts if parts else ""

        return str(content)

    @staticmethod
    def _translate_tools(tools: list) -> list[dict]:
        """Traduit les tools Responses vers le format Chat Completions."""
        chat_tools = []
        for tool in tools:
            tool_type = tool.get("type", "")
            if tool_type == "function":
                chat_tools.append({
                    "type": "function",
                    "function": {
                        "name": tool.get("name", ""),
                        "description": tool.get("description", ""),
                        "parameters": tool.get("parameters", {}),
                        "strict": tool.get("strict", True),
                    },
                })
            # Les outils natifs (web_search, file_search, etc.) sont ignorés
            # car llama-server ne les supporte pas nativement.
        return chat_tools


# ---------------------------------------------------------------------------
# Traducteur de réponses
# ---------------------------------------------------------------------------

class ResponseTranslator:
    """Convertit une réponse Chat Completions en réponse Responses API."""

    @staticmethod
    def translate(chat_response: dict, request_body: dict) -> dict:
        """Transforme une réponse Chat Completions en réponse Responses."""
        response_id = _gen_response_id()
        model = chat_response.get("model", request_body.get("model", "unknown"))
        created_at = chat_response.get("created", int(time.time()))

        output_items = ResponseTranslator._build_output_items(chat_response)

        resp: dict = {
            "id": response_id,
            "object": "response",
            "created_at": created_at,
            "model": model,
            "status": "completed",
            "output": output_items,
            "output_text": ResponseTranslator._extract_text(output_items),
            "usage": ResponseTranslator._translate_usage(chat_response.get("usage")),
            "temperature": request_body.get("temperature"),
            "top_p": request_body.get("top_p"),
            "max_output_tokens": request_body.get("max_output_tokens"),
            "tools": request_body.get("tools", []),
        }

        # Report des champs optionnels
        for key in ("instructions", "text", "tool_choice", "parallel_tool_calls"):
            if key in request_body:
                resp[key] = request_body[key]

        return resp

    @staticmethod
    def _build_output_items(chat_response: dict) -> list[dict]:
        """Construit le tableau 'output' à partir d'une réponse Chat Completions."""
        items: list[dict] = []
        choices = chat_response.get("choices", [])

        for choice in choices:
            msg = choice.get("message", {})
            finish_reason = choice.get("finish_reason", "stop")

            # Reasoning/thinking (DeepSeek, Laguna, etc.)
            reasoning = msg.get("reasoning_content", "")
            if reasoning:
                items.append({
                    "id": _gen_item_id("rs"),
                    "type": "reasoning",
                    "status": "completed",
                    "content": [
                        {"type": "reasoning_text", "text": reasoning, "annotations": []}
                    ],
                })

            # Message texte - toujours présent, utilise le reasoning comme fallback si content vide
            content = msg.get("content", "")
            display_text = content if content else reasoning
            item_id = _gen_item_id("msg")
            output_item: dict = {
                "id": item_id,
                "type": "message",
                "role": "assistant",
                "status": "completed" if finish_reason == "stop" else "in_progress",
                "content": [
                    {
                        "type": "output_text",
                        "text": display_text,
                        "annotations": [],
                        "logprobs": [],
                    }
                ],
            }
            items.append(output_item)

            # Tool calls
            tool_calls = msg.get("tool_calls", [])
            for tc in tool_calls:
                fc_item = {
                    "id": _gen_item_id("fc"),
                    "type": "function_call",
                    "call_id": tc.get("id", ""),
                    "name": tc.get("function", {}).get("name", ""),
                    "arguments": tc.get("function", {}).get("arguments", "{}"),
                    "status": "completed",
                }
                items.append(fc_item)

        return items

    @staticmethod
    def _extract_text(output_items: list[dict]) -> str:
        """Extrait le texte concaténé des output_items (reasoning + message)."""
        texts = []
        for item in output_items:
            if item.get("type") == "reasoning":
                for content_part in item.get("content", []):
                    if content_part.get("type") == "reasoning_text":
                        texts.append(content_part.get("text", ""))
            elif item.get("type") == "message":
                for content_part in item.get("content", []):
                    if content_part.get("type") == "output_text":
                        t = content_part.get("text", "")
                        if t:
                            texts.append(t)
        return "\n".join(texts) if texts else (output_items[-1].get("content", [{}])[-1].get("text", "") if output_items else "")

    @staticmethod
    def _translate_usage(usage: dict | None) -> dict:
        """Traduit le usage Chat Completions vers le format Responses."""
        if not usage:
            return {
                "input_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "input_tokens_details": {"cached_tokens": 0, "cache_write_tokens": 0},
                "output_tokens_details": {"reasoning_tokens": 0},
            }
        return {
            "input_tokens": usage.get("prompt_tokens", 0),
            "output_tokens": usage.get("completion_tokens", 0),
            "total_tokens": usage.get("total_tokens", 0),
            "input_tokens_details": {
                "cached_tokens": usage.get("prompt_tokens_details", {}).get("cached_tokens", 0),
                "cache_write_tokens": 0,
            },
            "output_tokens_details": {
                "reasoning_tokens": usage.get("completion_tokens_details", {}).get("reasoning_tokens", 0),
            },
        }


# ---------------------------------------------------------------------------
# Gestionnaire de streaming
# ---------------------------------------------------------------------------

class StreamTranslator:
    """Convertit un flux SSE Chat Completions en flux SSE Responses."""

    @staticmethod
    def translate_events(chat_sse_line: str, item_id: str,
                          message_item_id: str) -> list[str]:
        """Traduit une ligne SSE Chat Completions en événements Responses.
        item_id et message_item_id sont fusionnés (plus d'item reasoning séparé).
        """
        if not chat_sse_line.startswith("data: "):
            return []

        data_str = chat_sse_line[6:]
        if data_str.strip() == "[DONE]":
            # La fin est gérée par _handle_stream après la boucle
            return []

        try:
            data = json.loads(data_str)
        except json.JSONDecodeError:
            return []

        events: list[str] = []
        choices = data.get("choices", [])
        if not choices:
            return events

        choice = choices[0]
        delta = choice.get("delta", {})
        finish_reason = choice.get("finish_reason")

        # Token de reasoning (DeepSeek, Laguna...) → content_index 0
        reasoning = delta.get("reasoning_content", "")
        
        # Token de texte → content_index 1
        content = delta.get("content", "")
        
        # Fallback: si le contenu a des balises <think> mais pas de reasoning_content,
        # rediriger vers le flux reasoning
        if not reasoning and content and "<think>" in content:
            # Split at <think> boundaries for this chunk
            if "</think>" in content:
                parts = content.split("</think>", 1)
                reasoning = parts[0].replace("<think>", "").replace("</think>", "")
                content = parts[1] if len(parts) > 1 else ""
            elif content.startswith("<think>"):
                reasoning = content.replace("<think>", "")
                content = ""
        
        if reasoning:
            events.append(
                f"event: response.reasoning_text.delta\n"
                f"data: {json.dumps({'type': 'response.reasoning_text.delta', 'item_id': message_item_id, 'output_index': 0, 'content_index': 0, 'delta': reasoning}, ensure_ascii=False)}\n\n"
            )

        if content:
            events.append(
                f"event: response.output_text.delta\n"
                f"data: {json.dumps({'type': 'response.output_text.delta', 'item_id': message_item_id, 'output_index': 0, 'content_index': 1, 'delta': content}, ensure_ascii=False)}\n\n"
            )

        # Fin du contenu + fin de l'output item
        # NOTE: ces événements sont émis depuis _handle_stream après la boucle,
        # avec le texte complet accumulé. On ne les émet pas ici car on n'a pas
        # le texte complet à ce stade.
        if finish_reason:
            pass  # _handle_stream s'en charge

        # Tool calls en streaming (JSON natif via GBNF grammar)
        tool_calls = delta.get("tool_calls", [])
        for tc in tool_calls:
            func = tc.get("function", {})
            name = func.get("name")
            args = func.get("arguments", "")
            tc_id = tc.get("id", "")
            if name:
                # Émettre output_item.added pour le function_call
                fc_item_added = {
                    "id": tc_id, "object": "realtime.item",
                    "type": "function_call", "status": "in_progress",
                    "call_id": tc_id, "name": name, "arguments": "",
                }
                fc_item_done = {
                    "id": tc_id, "object": "realtime.item",
                    "type": "function_call", "status": "completed",
                    "call_id": tc_id, "name": name, "arguments": args,
                }
                events.append(
                    f"event: response.output_item.added\n"
                    f"data: {json.dumps({'type': 'response.output_item.added', 'output_index': 1, 'item': fc_item_added}, ensure_ascii=False)}\n\n"
                )
                events.append(
                    f"event: response.function_call_arguments.done\n"
                    f"data: {json.dumps({'type': 'response.function_call_arguments.done', 'item_id': tc_id, 'output_index': 1, 'call_id': tc_id, 'name': name, 'arguments': args}, ensure_ascii=False)}\n\n"
                )
                events.append(
                    f"event: response.output_item.done\n"
                    f"data: {json.dumps({'type': 'response.output_item.done', 'output_index': 1, 'item': fc_item_done}, ensure_ascii=False)}\n\n"
                )
            elif args:
                events.append(
                    f"event: response.function_call_arguments.delta\n"
                    f"data: {json.dumps({'type': 'response.function_call_arguments.delta', 'item_id': tc_id, 'output_index': 1, 'delta': args}, ensure_ascii=False)}\n\n"
                )

        return events


# ---------------------------------------------------------------------------
# Stockage des réponses (pour previous_response_id)
# ---------------------------------------------------------------------------

class ResponseStore:
    """Stocke en mémoire les réponses pour le state management."""

    def __init__(self, max_stored: int = 100):
        self._store: dict[str, dict] = {}
        self._max = max_stored
        self._lock = threading.Lock()

    def put(self, response_id: str, response: dict, input_items: list[dict]):
        with self._lock:
            if len(self._store) >= self._max:
                # Supprimer le plus ancien
                oldest = next(iter(self._store))
                del self._store[oldest]
            self._store[response_id] = {
                "response": response,
                "input_items": input_items,
            }

    def get(self, response_id: str) -> dict | None:
        with self._lock:
            return self._store.get(response_id)

    def delete(self, response_id: str) -> bool:
        with self._lock:
            if response_id in self._store:
                del self._store[response_id]
                return True
            return False

    def get_input_items(self, response_id: str) -> list[dict]:
        """Récupère les input_items + output_items pour reconstruire le contexte."""
        entry = self.get(response_id)
        if not entry:
            return []
        items = list(entry.get("input_items", []))
        # Ajouter les output items de la réponse précédente
        output = entry.get("response", {}).get("output", [])
        items.extend(output)
        return items


# ---------------------------------------------------------------------------
# Serveur HTTP
# ---------------------------------------------------------------------------

class ResponsesHandler(BaseHTTPRequestHandler):
    """Handler HTTP pour le proxy Responses API."""

    protocol_version = "HTTP/1.1"

    # Référence vers l'adaptateur (set par le serveur)
    adapter: "ResponsesAdapter" = None

    def log_message(self, format, *args):
        """Override pour logger dans l'adapter plutôt que stderr."""
        if self.adapter:
            self.adapter._log(f"[ResponsesProxy] {args[0]}", *args[1:])

    def _send_json(self, status: int, data: dict):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, status: int, code: str, message: str):
        self._send_json(status, {
            "error": {"code": code, "message": message, "type": code},
        })

    # --- Helpers pour émettre des événements SSE ---

    def _emit_output_item_added(self, item_id: str, item_type: str, output_index: int, role: str = ""):
        """Émet response.output_item.added."""
        item: dict = {
            "id": item_id, "object": "realtime.item",
            "type": item_type, "status": "in_progress", "content": [],
        }
        if role:
            item["role"] = role
        event = json.dumps({
            "type": "response.output_item.added",
            "output_index": output_index,
            "item": item,
        }, ensure_ascii=False)
        self.wfile.write(f"event: response.output_item.added\ndata: {event}\n\n".encode("utf-8"))

    def _emit_content_part_added(self, item_id: str, output_index: int, content_index: int, part_type: str):
        """Émet response.content_part.added."""
        event = json.dumps({
            "type": "response.content_part.added",
            "item_id": item_id,
            "output_index": output_index,
            "content_index": content_index,
            "part": {"type": part_type, "text": "", "annotations": []},
        }, ensure_ascii=False)
        self.wfile.write(f"event: response.content_part.added\ndata: {event}\n\n".encode("utf-8"))

    def _emit_content_part_done(self, item_id: str, output_index: int, content_index: int, part_type: str, text: str):
        """Émet response.content_part.done."""
        event = json.dumps({
            "type": "response.content_part.done",
            "item_id": item_id,
            "output_index": output_index,
            "content_index": content_index,
            "part": {"type": part_type, "text": text, "annotations": []},
        }, ensure_ascii=False)
        self.wfile.write(f"event: response.content_part.done\ndata: {event}\n\n".encode("utf-8"))

    def _emit_output_item_done(self, item_id: str, output_index: int, item_type: str, text: str, role: str = ""):
        """Émet response.output_item.done."""
        item: dict = {
            "id": item_id, "object": "realtime.item",
            "type": item_type, "status": "completed",
            "content": [{"type": f"{item_type}_text" if item_type == "reasoning" else "output_text", "text": text, "annotations": []}],
        }
        if role:
            item["role"] = role
        event = json.dumps({
            "type": "response.output_item.done",
            "output_index": output_index,
            "item": item,
        }, ensure_ascii=False)
        self.wfile.write(f"event: response.output_item.done\ndata: {event}\n\n".encode("utf-8"))

    def _format_bailing_tools(self, tools: list) -> str:
        """Formate les définitions d'outils au format Bailing V3 (<tools> XML).
        
        Format exact du template Ling 3.0 / Step 3.7 :
        <tools>
        {tool_json}
        </tools>
        <tool_call>function_name
        <arg_key>param</arg_key>
        <arg_value>
        value
        </arg_value>
        </tool_call>
        """
        xml_parts = ["\n# Tools\n\nYou may call one or more functions to assist with the user query.\n\n"]
        xml_parts.append("You are provided with function signatures within <tools></tools> XML tags:\n<tools>")
        for tool in tools:
            func = tool.get("function", tool)
            xml_parts.append("\n" + json.dumps({
                "name": func.get("name", ""),
                "description": func.get("description", ""),
                "parameters": func.get("parameters", {}),
            }, ensure_ascii=False))
        xml_parts.append("\n</tools>\n\n")
        xml_parts.append("If none of the functions can be used, point it out. If the given question lacks ")
        xml_parts.append("the parameters required by the function, also point it out.\n")
        xml_parts.append("If you need to use a function, for each function call, output the function name ")
        xml_parts.append("and arguments within the following XML format:\n")
        xml_parts.append("<tool_call>{function-name}\n<arg_key>{arg-key-1}</arg_key><arg_value>{arg-value-1}</arg_value>\n")
        xml_parts.append("<arg_key>{arg-key-2}</arg_key><arg_value>{arg-value-2}</arg_value>\n...\n</tool_call>\n\n")
        xml_parts.append("Chain MULTIPLE <tool_call> blocks back to back.\n")
        xml_parts.append("Start directly with <tool_call> — no text before.\n")
        return "".join(xml_parts)

    def _format_step_tools(self, tools: list) -> str:
        """Formate les définitions d'outils au format Step 3.7 (<available_tools>)."""
        parts = ["### Tools\n\n"]
        parts.append("You may call functions to assist with the user query.\n")
        parts.append("All available function signatures are listed below:\n")
        parts.append("<available_tools>\n")
        for tool in tools:
            func = tool.get("function", tool)
            parts.append(json.dumps({
                "type": "function",
                "function": {
                    "name": func.get("name", ""),
                    "description": func.get("description", ""),
                    "parameters": func.get("parameters", {}),
                },
            }, ensure_ascii=False) + "\n")
        parts.append("</available_tools>\n\n")
        parts.append("If you need to call functions, output them in the following XML format.\n")
        parts.append("You may call ONE or MULTIPLE functions in a single response — chain them\n")
        parts.append("one after another without text in between, like this:\n\n")
        parts.append("<tool_call>\n")
        parts.append("<function=first_function>\n")
        parts.append("<parameter=param1>\n")
        parts.append("value1\n")
        parts.append("</parameter>\n")
        parts.append("</function>\n")
        parts.append("</tool_call>\n")
        parts.append("<tool_call>\n")
        parts.append("<function=second_function>\n")
        parts.append("<parameter=param2>\n")
        parts.append("value2\n")
        parts.append("</parameter>\n")
        parts.append("</function>\n")
        parts.append("</tool_call>\n\n")
        parts.append("Output the tool call XML blocks FIRST, then you may optionally add\n")
        parts.append("a brief text explanation AFTER the last </tool_call>. Never put text\n")
        parts.append("before the first <tool_call> — always start directly with the XML.\n")
        parts.append("The XML blocks must be consecutive — no text between them.\n\n")
        parts.append("<IMPORTANT>\n")
        parts.append("- Each function call must be wrapped in its own <tool_call>...</tool_call> block\n")
        parts.append("- Inner <function=NAME>...</function> with <parameter=KEY>VALUE</parameter>\n")
        parts.append("- Multiple tool calls = multiple <tool_call> blocks, back to back\n")
        parts.append("- Required parameters MUST be specified\n")
        parts.append("- START with <tool_call>. Optional text goes AFTER the last </tool_call>.\n")
        parts.append("</IMPORTANT>\n")
        return "".join(parts)

    @staticmethod
    def _parse_bailing_tool_calls(text: str) -> list[dict]:
        """Parse les <tool_call> XML non-standard de la réponse.
        
        Supporte deux formats :
        1. Bailing V3 (Ling 3.0) : <tool_call>name\n<arg_key>k</arg_key>\n<arg_value>v</arg_value>\n</tool_call>
        2. Step 3.7 Native : <tool_call>\n<function=name>\n<parameter=p>\nv\n</parameter>\n</function>\n</tool_call>
        """
        import re
        tool_calls = []
        
        # Format 1: Bailing V3 (arg_key/arg_value) with newline after name
        pattern1 = r'<tool_call>([^\n<]+)\n(.*?)\s*</tool_call>'
        for match in re.finditer(pattern1, text, re.DOTALL):
            name = match.group(1).strip()
            args_block = match.group(2)
            if '<arg_key>' in args_block:
                arguments = {}
                arg_pattern = r'<arg_key>(.*?)</arg_key>\s*\n\s*<arg_value>(.*?)</arg_value>'
                for am in re.finditer(arg_pattern, args_block, re.DOTALL):
                    key = am.group(1).strip()
                    value = am.group(2).strip()
                    try:
                        value = json.loads(value)
                    except (json.JSONDecodeError, TypeError):
                        pass
                    arguments[key] = value
                if name:  # skip empty names
                    tool_calls.append({
                        "id": _gen_item_id("fc"),
                        "type": "function",
                        "function": {
                            "name": name,
                            "arguments": json.dumps(arguments, ensure_ascii=False),
                        },
                    })

        # Format 1b: Bailing inline — name directly after <tool_call>, no newline
        # <tool_call>name <arg_key>k</arg_key> <arg_value>v</arg_value></tool_call>
        # Tolère les espaces entre name et <arg_key>
        pattern1b = r'<tool_call>([^<\n]+)\s*((?:\s*<arg_key>[^<]*</arg_key>\s*<arg_value>.*?</arg_value>\s*)+)\s*</tool_call>'
        for match in re.finditer(pattern1b, text, re.DOTALL):
            name = match.group(1).strip().rstrip('>')  # nettoie le > parasite
            args_block = match.group(2)
            if '<arg_key>' in args_block:
                arguments = {}
                arg_pattern = r'<arg_key>\s*([^<]*?)\s*</arg_key>\s*<arg_value>\s*(.*?)\s*</arg_value>'
                for am in re.finditer(arg_pattern, args_block, re.DOTALL):
                    key = am.group(1).strip()
                    value = am.group(2).strip()
                    try:
                        value = json.loads(value)
                    except (json.JSONDecodeError, TypeError):
                        pass
                    arguments[key] = value
                if name and arguments:
                    tool_calls.append({
                        "id": _gen_item_id("fc"),
                        "type": "function",
                        "function": {
                            "name": name,
                            "arguments": json.dumps(arguments, ensure_ascii=False),
                        },
                    })

        # Format 1c: Hybrid — <function>NAME (as content, not attribute) + <arg_key>/<arg_value>
        # <tool_call>\n<function>name<arg_key>k</arg_key><arg_value>v</arg_value></function>\n</tool_call>
        pattern1c = r'<tool_call>\s*<function>([^<]+)((?:<arg_key>[^<]*</arg_key>\s*<arg_value>.*?</arg_value>\s*)+)</function>\s*</tool_call>'
        for match in re.finditer(pattern1c, text, re.DOTALL):
            name = match.group(1).strip()
            args_block = match.group(2)
            if '<arg_key>' in args_block:
                arguments = {}
                arg_pattern = r'<arg_key>([^<]*)</arg_key>\s*<arg_value>(.*?)</arg_value>'
                for am in re.finditer(arg_pattern, args_block, re.DOTALL):
                    key = am.group(1).strip()
                    value = am.group(2).strip()
                    try:
                        value = json.loads(value)
                    except (json.JSONDecodeError, TypeError):
                        pass
                    arguments[key] = value
                if name and arguments:
                    tool_calls.append({
                        "id": _gen_item_id("fc"),
                        "type": "function",
                        "function": {
                            "name": name,
                            "arguments": json.dumps(arguments, ensure_ascii=False),
                        },
                    })
        
        # Format 2: Step 3.7 Native (function=/parameter=)
        pattern2 = r'<tool_call>\s*\n\s*<function=([^>]+)>\s*\n(.*?)</function>\s*\n\s*</tool_call>'
        for match in re.finditer(pattern2, text, re.DOTALL):
            name = match.group(1).strip()
            params_block = match.group(2)
            arguments = {}
            param_pattern = r'<parameter=([^>]+)>\s*\n(.*?)</parameter>'
            for pm in re.finditer(param_pattern, params_block, re.DOTALL):
                key = pm.group(1).strip()
                value = pm.group(2).strip()
                try:
                    value = json.loads(value)
                except (json.JSONDecodeError, TypeError):
                    pass
                arguments[key] = value
            if name:
                tool_calls.append({
                    "id": _gen_item_id("fc"),
                    "type": "function",
                    "function": {
                        "name": name,
                        "arguments": json.dumps(arguments, ensure_ascii=False),
                    },
                })
        
        # Format 3: Step 3.7 réel (<tool_call><name>...</name></tool_call>)
        pattern3 = r'<tool_call><(\w+)>(.*?)</\1>\s*</tool_call>'
        for match in re.finditer(pattern3, text, re.DOTALL):
            name = match.group(1).strip()
            params_block = match.group(2)
            arguments = {}
            param_pattern = r'<(\w+)>(.*?)</\1>'
            for pm in re.finditer(param_pattern, params_block, re.DOTALL):
                key = pm.group(1).strip()
                value = pm.group(2).strip()
                try:
                    value = json.loads(value)
                except (json.JSONDecodeError, TypeError):
                    pass
                arguments[key] = value
            if name:
                tool_calls.append({
                    "id": _gen_item_id("fc"),
                    "type": "function",
                    "function": {
                        "name": name,
                        "arguments": json.dumps(arguments, ensure_ascii=False),
                    },
                })

        # Format 4: Step 3.7 réel v2 (<tool_call><function-name>...</function-name></tool_call>)
        pattern4 = r'<tool_call><function-(\w+)>(.*?)</function-\1>\s*</tool_call>'
        for match in re.finditer(pattern4, text, re.DOTALL):
            name = match.group(1).strip()
            params_block = match.group(2)
            arguments = {}
            param_pattern = r'<arg-(\w+)>(.*?)</arg-\1>'
            for pm in re.finditer(param_pattern, params_block, re.DOTALL):
                key = pm.group(1).strip()
                value = pm.group(2).strip()
                try:
                    value = json.loads(value)
                except (json.JSONDecodeError, TypeError):
                    pass
                arguments[key] = value
            if name:
                tool_calls.append({
                    "id": _gen_item_id("fc"),
                    "type": "function",
                    "function": {
                        "name": name,
                        "arguments": json.dumps(arguments, ensure_ascii=False),
                    },
                })

        # Format 5: Step 3.7 direct (<tool_name><param>v</param></tool_name>)
        pattern5 = r'<(create_file|read_file|run_in_terminal|search|write_file|edit_file|delete_file|list_dir|manage_todo_list)([\s>])'
        if re.search(pattern5, text):
            # Chercher les blocs <tool_name>...</tool_name> pour les outils connus
            known_tools = ['create_file', 'read_file', 'run_in_terminal', 'write_file',
                          'edit_file', 'delete_file', 'list_dir', 'search',
                          'manage_todo_list', 'create_files', 'execute_command',
                          'run_command', 'web_search', 'web_fetch']
            for tool_name in known_tools:
                pattern = rf'<{tool_name}[\s>](.*?)</{tool_name}>'
                for m in re.finditer(pattern, text, re.DOTALL):
                    params_block = m.group(1).strip()
                    arguments = {}
                    # Extraire les paramètres: <param>value</param>
                    param_pat = r'<(\w+)>(.*?)</\1>'
                    for pm in re.finditer(param_pat, params_block, re.DOTALL):
                        key = pm.group(1).strip()
                        value = pm.group(2).strip()
                        try:
                            value = json.loads(value)
                        except (json.JSONDecodeError, TypeError):
                            pass
                        arguments[key] = value
                    if tool_name:
                        tool_calls.append({
                            "id": _gen_item_id("fc"),
                            "type": "function",
                            "function": {
                                "name": tool_name,
                                "arguments": json.dumps(arguments, ensure_ascii=False),
                            },
                        })

        return tool_calls

    def _multi_key_enforcing(self) -> bool:
        store = getattr(self.adapter, "api_keys", None)
        return bool(store is not None and store.enforcing)

    def _require_named_key(self) -> bool:
        """Valide le jeton quand la gestion multi-clés est active.

        Retourne True si la requête peut continuer ; sinon une réponse 401 a
        déjà été envoyée.
        """
        if not self._multi_key_enforcing():
            return True
        store = self.adapter.api_keys
        auth = self.headers.get("Authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        if not token:
            token = (self.headers.get("x-api-key", "") or "").strip()
        entry = store.authenticate(token) if token else None
        if entry is not None:
            store.touch(entry.get("id", ""))
            return True
        self.adapter._log("[auth] requête refusée : clé absente ou inconnue")
        self._send_error_json(401, "invalid_api_key",
                              "Missing or invalid API key. Use 'Authorization: Bearer <key>' "
                              "or 'x-api-key: <key>'. /health stays open.")
        return False

    def _proxy_get(self, path: str):
        """Proxy une requête GET vers le serveur llama-server principal."""
        try:
            headers = {}
            auth = self.headers.get("Authorization", "")
            if auth and not self._multi_key_enforcing():
                headers["Authorization"] = auth
            elif self.adapter.api_key:
                headers["Authorization"] = f"Bearer {self.adapter.api_key}"

            resp = requests.get(
                self.adapter.chat_url.rsplit("/v1/", 1)[0] + path,
                headers=headers,
                timeout=10,
            )
            body = resp.content
            status = resp.status_code

            # Traduire le format /models de llama-server → format OpenAI
            if status == 200 and path == "/v1/models":
                try:
                    llama_data = resp.json()
                    openai_models = []
                    for m in llama_data.get("models", llama_data.get("data", [])):
                        name = m.get("name", m.get("id", ""))
                        meta = m.get("meta", {})
                        openai_models.append({
                            "id": name,
                            "object": "model",
                            "created": m.get("created") or int(time.time()),
                            "owned_by": m.get("owned_by", "llamacpp"),
                            "context_length": meta.get("n_ctx", 128000),
                            "max_output_tokens": meta.get("n_ctx", 128000),
                        })
                    body = json.dumps({
                        "object": "list",
                        "data": openai_models,
                    }, ensure_ascii=False).encode("utf-8")
                except Exception:
                    pass

            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
        except requests.RequestException as e:
            self._send_error_json(502, "proxy_error", f"Failed to reach upstream server: {e}")

    def _proxy_post(self, path: str):
        """Proxy une requête POST vers llama-server (Chat Completions passthrough)."""
        try:
            content_length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(content_length) if content_length > 0 else b"{}"

            # Validation du modèle (Chat Completions passthrough)
            if self.adapter.loaded_model:
                try:
                    body_json = json.loads(body)
                    requested_model = body_json.get("model", "")
                    if requested_model and requested_model not in self.adapter._accepted_models():
                        self._send_error_json(400, "model_not_loaded",
                            f"Model '{requested_model}' is not loaded. Currently loaded: '{self.adapter.loaded_model}'")
                        return
                except json.JSONDecodeError:
                    pass  # Corps non-JSON, on laisse passer

            # Vision : (1) ré-extraire les images inlinées en base64 dans du
            # texte (agents VS Code / captures d'outil) vers de vraies parties
            # image_url — sinon le modèle les tokenise comme du texte (~100k
            # tokens au lieu de ~1k) ; (2) redimensionner/compresser les images.
            try:
                body_dict = json.loads(body)
                hoist_notes = hoist_inline_images(body_dict)
                compressed = _compress_images_in_body(body_dict)
                if hoist_notes or compressed:
                    body = json.dumps(body_dict).encode("utf-8")
                for note in hoist_notes:
                    self.adapter._log(f"[vision] {note}")
            except Exception:
                pass  # corps non-JSON : rien à transformer

            headers = {"Content-Type": "application/json"}
            auth = self.headers.get("Authorization", "")
            if auth and not self._multi_key_enforcing():
                headers["Authorization"] = auth
            elif self.adapter.api_key:
                headers["Authorization"] = f"Bearer {self.adapter.api_key}"

            resp = requests.post(
                self.adapter.chat_url.rsplit("/v1/", 1)[0] + path,
                data=body,
                headers=headers,
                stream=True,
                timeout=300,
            )

            if resp.status_code != 200:
                self.send_response(resp.status_code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp.content)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(resp.content)
                return

            # Vérifier si le client veut du streaming
            try:
                body_json = json.loads(body)
                is_stream = body_json.get("stream", False)
            except Exception:
                is_stream = False

            if is_stream:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                for line in resp.iter_lines(decode_unicode=False):
                    if line:
                        try:
                            self.wfile.write(line + b"\n")
                            self.wfile.flush()
                        except (BrokenPipeError, ConnectionResetError):
                            break
            else:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(resp.content)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(resp.content)
        except requests.RequestException as e:
            self._send_error_json(502, "proxy_error", f"Failed: {e}")
        except (BrokenPipeError, ConnectionResetError):
            pass  # client disconnected during streaming

    def do_OPTIONS(self):
        """CORS preflight."""
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        self.adapter._log(f"[REQ] GET {parsed.path} from {self.client_address[0]}")

        # GET / → info service
        if parsed.path == "/" or parsed.path == "":
            self._send_json(200, {
                "object": "list",
                "data": [
                    {"id": "responses", "object": "endpoint", "url": "/v1/responses"},
                    {"id": "models", "object": "endpoint", "url": "/v1/models"},
                ],
            })
            return

        # GET /health
        if parsed.path == "/health":
            self._send_json(200, {"status": "ok", "proxy": "ResponsesAdapter"})
            return

        # GET /logs → debug
        if parsed.path == "/logs":
            self._send_json(200, {"logs": self.adapter.logs})
            return

        # GET /v1 → endpoints disponibles
        if parsed.path == "/v1" or parsed.path == "/v1/":
            self._send_json(200, {
                "object": "list",
                "data": [
                    {"object": "endpoint", "url": "/v1/responses", "methods": ["POST"]},
                    {"object": "endpoint", "url": "/v1/responses/{id}", "methods": ["GET", "DELETE"]},
                    {"object": "endpoint", "url": "/v1/models", "methods": ["GET"]},
                ],
            })
            return

        # GET /v1/responses → info (navigateur)
        if parsed.path == "/v1/responses" or parsed.path == "/v1/responses/" or parsed.path == "/responses" or parsed.path == "/responses/":
            self._send_json(200, {
                "service": "ROCmFP4 Manager — OpenAI Responses API Adapter",
                "version": "0.3.0",
                "endpoint": "/v1/responses",
                "method": "POST",
                "docs": "https://platform.openai.com/docs/api-reference/responses",
                "example": 'curl -X POST http://HOST:1413/v1/responses -H "Content-Type: application/json" -d \'{"model":"MODEL","input":"Hello"}\'',
                "note": "This endpoint only accepts POST requests. Use a proper API client, not a browser."
            })
            return

        # GET /v1/models → proxy vers le serveur principal
        if parsed.path in ("/v1/models", "/models") and not self._require_named_key():
            return
        if parsed.path == "/v1/models":
            self._proxy_get("/v1/models")
            return

        # Alias: GET /models → proxy (compatibilité clients qui n'utilisent pas /v1)
        if parsed.path == "/models":
            self._proxy_get("/v1/models")
            return

        # GET /v1/responses/{id}
        if parsed.path.startswith("/v1/responses/") and not self._require_named_key():
            return
        match = re.match(r"^/v1/responses/(resp_[a-f0-9]+)$", parsed.path)
        if match:
            response_id = match.group(1)
            entry = self.adapter.store.get(response_id)
            if entry:
                self._send_json(200, entry["response"])
            else:
                self._send_error_json(404, "not_found", f"Response '{response_id}' not found")
            return

        self._send_error_json(404, "not_found", f"Unknown endpoint: {parsed.path}")

    def do_DELETE(self):
        parsed = urlparse(self.path)
        match = re.match(r"^/v1/responses/(resp_[a-f0-9]+)$", parsed.path)
        if match:
            response_id = match.group(1)
            deleted = self.adapter.store.delete(response_id)
            if deleted:
                self._send_json(200, {"id": response_id, "object": "response.deleted", "deleted": True})
            else:
                self._send_error_json(404, "not_found", f"Response '{response_id}' not found")
            return

        self._send_error_json(404, "not_found", f"Unknown endpoint: {parsed.path}")

    def do_POST(self):
        parsed = urlparse(self.path)
        self.adapter._log(f"[REQ] POST {parsed.path} from {self.client_address[0]}")

        try:
            self._do_post_inner(parsed)
        except Exception as e:
            import traceback
            self.adapter._log(f"[ERROR] do_POST crashed: {e}\n{traceback.format_exc()}")
            try:
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode())
            except Exception:
                pass

    def _do_post_inner(self, parsed):
        # Passthrough Chat Completions → proxy direct vers llama-server
        if parsed.path in ("/v1/chat/completions", "/chat/completions"):
            if not self._require_named_key():
                return
            self._proxy_post(parsed.path)
            return

        # Accepter /v1/responses et /responses (alias)
        if parsed.path not in ("/v1/responses", "/responses"):
            self._send_error_json(404, "not_found", f"Unknown endpoint: {parsed.path}")
            return

        if not self._require_named_key():
            return

        # Lire le body
        content_length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(content_length)) if content_length > 0 else {}
        
        # Validation du modèle
        requested_model = body.get("model", "")
        if requested_model and self.adapter.loaded_model and requested_model not in self.adapter._accepted_models():
            self._send_error_json(400, "model_not_loaded",
                f"Model '{requested_model}' is not loaded. Currently loaded: '{self.adapter.loaded_model}'")
            return

        # Injecter le previous_response_id
        previous_id = body.get("previous_response_id")
        if previous_id:
            prev_items = self.adapter.store.get_input_items(previous_id)
            if prev_items:
                current_input = body.get("input", [])
                if isinstance(current_input, str):
                    current_input = [{"type": "message", "role": "user", "content": current_input}]
                elif not isinstance(current_input, list):
                    current_input = []
                body["input"] = prev_items + current_input

        # Traduire Responses → Chat Completions
        try:
            chat_body = RequestTranslator.translate(body)
        except Exception as e:
            self._send_error_json(400, "invalid_request", f"Failed to translate request: {e}")
            return

        # Stripper les outils et les injecter en Bailing XML dans le system prompt
        if "tools" in chat_body:
            xml_tools = chat_body.pop("tools", [])
            chat_body.pop("tool_choice", None)
            if xml_tools:
                tools_xml = self._format_bailing_tools(xml_tools)
                sys_msg = chat_body.get("messages", [{}])[0]
                if sys_msg.get("role") == "system":
                    existing = sys_msg.get("content", "")
                    if isinstance(existing, list):
                        existing = " ".join(p.get("text", p.get("value", "")) for p in existing if isinstance(p, dict))
                    sys_msg["content"] = tools_xml + "\n\n" + (existing or "")
                else:
                    chat_body["messages"].insert(0, {"role": "system", "content": tools_xml})

        # Auth header
        auth_header = self.headers.get("Authorization", "")
        headers = {"Content-Type": "application/json"}
        if auth_header:
            headers["Authorization"] = auth_header
        elif self.adapter.api_key:
            headers["Authorization"] = f"Bearer {self.adapter.api_key}"

        stream = body.get("stream", False)

        if stream:
            self._handle_stream(chat_body, headers, body, use_xml=True)
        else:
            self._handle_sync(chat_body, headers, body, use_xml=True)

    def _handle_sync(self, chat_body: dict, headers: dict, original_body: dict, use_xml: bool = False):
        """Gère une requête non-streaming."""
        try:
            resp = requests.post(
                self.adapter.chat_url,
                json=chat_body,
                headers=headers,
                timeout=300,
            )
        except requests.RequestException as e:
            self._send_error_json(502, "upstream_error", f"Chat API unavailable: {e}")
            return

        if resp.status_code != 200:
            self._send_error_json(
                502, "upstream_error",
                f"Chat API returned {resp.status_code}: {resp.text[:500]}",
            )
            return

        try:
            chat_response = resp.json()
        except json.JSONDecodeError:
            self._send_error_json(502, "invalid_upstream", "Chat API returned invalid JSON")
            return

        # Traduire la réponse
        try:
            responses_resp = ResponseTranslator.translate(chat_response, original_body)
        except Exception as e:
            self._send_error_json(500, "translation_error", f"Failed to translate response: {e}")
            return

        # Parser les <tool_call> XML dans la réponse (tous modes — le template
        # Step 3.7 demande au modèle de répondre en XML même en mode natif,
        # donc on parse TOUJOURS, pas seulement en mode Bailing/Step)
        import re
        raw_text = ResponseTranslator._extract_text(responses_resp.get("output", []))
        bailing_calls = self._parse_bailing_tool_calls(raw_text)
        if bailing_calls:
            # Ajouter les function_call au tableau output
            for fc in bailing_calls:
                responses_resp["output"].append({
                    "id": fc["id"],
                    "type": "function_call",
                    "call_id": fc.get("call_id", fc["id"]),
                    "name": fc["function"]["name"],
                    "arguments": fc["function"]["arguments"],
                    "status": "completed",
                })
            # Nettoyer le XML du texte affiché
            clean = re.sub(r'<tool_call>.*?</tool_call>', '', raw_text, flags=re.DOTALL)
            clean = re.sub(r'<think[\s>].*?</think>', '', clean, flags=re.DOTALL)
            clean = re.sub(r'<thinking[\s>].*?</thinking>', '', clean, flags=re.DOTALL)
            clean = re.sub(r'\n{3,}', '\n\n', clean).strip()
            responses_resp["output_text"] = clean
            for item in responses_resp.get("output", []):
                if item.get("type") == "message":
                    for c in item.get("content", []):
                        if c.get("type") == "output_text":
                            c["text"] = re.sub(r'<tool_call>.*?</tool_call>', '', c.get("text", ""), flags=re.DOTALL).strip()
                            c["text"] = re.sub(r'<think[\s>].*?</think>', '', c.get("text", ""), flags=re.DOTALL).strip()
                            c["text"] = re.sub(r'<thinking[\s>].*?</thinking>', '', c.get("text", ""), flags=re.DOTALL).strip()

        # Toujours nettoyer les <think>/<thinking> (Laguna, DeepSeek, etc.)
        for item in responses_resp.get("output", []):
            if item.get("type") == "message":
                for c in item.get("content", []):
                    if c.get("type") == "output_text":
                        txt = c.get("text", "")
                        txt = re.sub(r'<think[\s>].*?</think>', '', txt, flags=re.DOTALL)
                        txt = re.sub(r'<thinking[\s>].*?</thinking>', '', txt, flags=re.DOTALL)
                        c["text"] = txt.strip()
        # Nettoyer aussi output_text au top level
        ot = responses_resp.get("output_text", "")
        if ot:
            ot = re.sub(r'<think[\s>].*?</think>', '', ot, flags=re.DOTALL)
            ot = re.sub(r'<thinking[\s>].*?</thinking>', '', ot, flags=re.DOTALL)
            responses_resp["output_text"] = ot.strip()

        # Stocker pour previous_response_id
        store = original_body.get("store", True)
        if store:
            input_items = self._extract_input_items(original_body)
            self.adapter.store.put(responses_resp["id"], responses_resp, input_items)

        self._send_json(200, responses_resp)

    def _handle_stream(self, chat_body: dict, headers: dict, original_body: dict, use_xml: bool = False):
        """Gère une requête streaming avec traduction SSE."""
        response_id = _gen_response_id()

        try:
            resp = requests.post(
                self.adapter.chat_url,
                json=chat_body,
                headers=headers,
                stream=True,
                timeout=300,
            )
        except requests.RequestException as e:
            self._send_error_json(502, "upstream_error", f"Chat API unavailable: {e}")
            return

        if resp.status_code != 200:
            self._send_error_json(
                502, "upstream_error",
                f"Chat API returned {resp.status_code}: {resp.text[:500]}",
            )
            return

        # Forcer UTF-8 : llama-server ne met pas toujours charset=utf-8 dans
        # le header SSE, et requests décode alors en Latin-1 → double encodage.
        resp.encoding = "utf-8"

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()

        # ID unique pour le message (reasoning émis inline comme output_text)
        item_id = _gen_item_id("msg")

        # Événement initial: response.created
        created_event = json.dumps({
            "type": "response.created",
            "response": {
                "id": response_id,
                "object": "response",
                "status": "in_progress",
                "output": [],
            },
        }, ensure_ascii=False)
        self.wfile.write(f"event: response.created\ndata: {created_event}\n\n".encode("utf-8"))
        self.wfile.flush()

        # Événement: response.in_progress
        in_progress_event = json.dumps({
            "type": "response.in_progress",
            "response": {"id": response_id, "object": "response", "status": "in_progress"},
        }, ensure_ascii=False)
        self.wfile.write(f"event: response.in_progress\ndata: {in_progress_event}\n\n".encode("utf-8"))
        self.wfile.flush()

        # Output items: reasoning (content_index=0) + texte (content_index=1)
        self._emit_output_item_added(item_id, "message", 0, role="assistant")
        self._emit_content_part_added(item_id, 0, 0, "reasoning_text")
        self._emit_content_part_added(item_id, 0, 1, "output_text")
        self.wfile.flush()

        accumulated_text = ""
        json_tool_calls = []  # tool calls JSON émis pendant le stream (Ling natif)
        # use_xml est passé par _do_post_inner (inclut l'auto-détection Ling/Step)

        try:
            for line in resp.iter_lines(decode_unicode=True):
                if line:
                    sse_events = StreamTranslator.translate_events(
                        line, item_id, item_id
                    )
                    for event_str in sse_events:
                        # Accumuler TOUS les deltas texte/reasoning pour le parsing final
                        is_text_delta = "response.output_text.delta" in event_str
                        is_reasoning_delta = "response.reasoning_text.delta" in event_str
                        if use_xml and (is_text_delta or is_reasoning_delta):
                            try:
                                delta_data = json.loads(event_str.split("\n")[1].replace("data: ", ""))
                                chunk = delta_data.get("delta", "")
                                new_acc = accumulated_text + chunk
                                # Détecter si on est dans un bloc outil non fermé
                                # Formats: <tool_call>, <create_file>, <manage_todo_list>, etc.
                                in_tool = False
                                for tag in ("tool_call", "create_file", "read_file",
                                             "run_in_terminal", "write_file", "edit_file",
                                             "delete_file", "list_dir", "manage_todo_list",
                                             "execute_command", "web_search", "web_fetch",
                                             "think", "thinking"):
                                    tag_open = new_acc.rfind(f"<{tag}>") if f"<{tag}>" in new_acc else new_acc.rfind(f"<{tag} ")
                                    tag_close = new_acc.rfind(f"</{tag}>")
                                    if tag_open > tag_close:
                                        in_tool = True
                                        break
                                if not in_tool:
                                    # Nettoyer les fermetures résiduelles
                                    for tag in ("tool_call", "create_file", "read_file",
                                                 "run_in_terminal", "write_file", "edit_file",
                                                 "delete_file", "list_dir", "manage_todo_list",
                                                 "think", "thinking"):
                                        chunk = chunk.replace(f"</{tag}>", "")
                                    if chunk:
                                        clean_event = f"event: response.output_text.delta\ndata: {json.dumps({'type': 'response.output_text.delta', 'item_id': item_id, 'output_index': 0, 'content_index': 0, 'delta': chunk}, ensure_ascii=False)}\n\n"
                                        self.wfile.write(clean_event.encode("utf-8"))
                                        self.wfile.flush()
                                accumulated_text = new_acc
                            except Exception:
                                self.wfile.write(event_str.encode("utf-8"))
                                self.wfile.flush()
                                # Fallback: accumuler même en cas d'erreur de parsing
                                try:
                                    chunk = event_str.split('"delta":"', 1)[-1].split('"', 1)[0] if '"delta":"' in event_str else ""
                                    accumulated_text += chunk
                                except Exception:
                                    pass
                        else:
                            self.wfile.write(event_str.encode("utf-8"))
                            self.wfile.flush()
                            # Tracker les tool calls JSON (Ling natif) pour response.completed
                            if not use_xml and "response.function_call_arguments.done" in event_str:
                                try:
                                    data_part = event_str.split("data: ", 1)[1]
                                    fc_data = json.loads(data_part)
                                    json_tool_calls.append({
                                        "id": fc_data.get("item_id", _gen_item_id("fc")),
                                        "object": "realtime.item",
                                        "type": "function_call",
                                        "call_id": fc_data.get("call_id", ""),
                                        "name": fc_data.get("name", ""),
                                        "arguments": fc_data.get("arguments", "{}"),
                                        "status": "completed",
                                    })
                                except Exception:
                                    pass

                        if "response.output_text.delta" in event_str and not use_xml:
                            try:
                                delta_data = json.loads(event_str.split("\n")[1].replace("data: ", ""))
                                accumulated_text += delta_data.get("delta", "")
                            except Exception:
                                pass
                        elif "response.reasoning_text.delta" in event_str and not use_xml:
                            try:
                                delta_data = json.loads(event_str.split("\n")[1].replace("data: ", ""))
                                accumulated_text += delta_data.get("delta", "")
                            except Exception:
                                pass
        except Exception as e:
            self.adapter._log(f"[WARN] stream interrupted: {e} (accumulated={len(accumulated_text)} chars, last_100={accumulated_text[-100:] if accumulated_text else 'EMPTY'})")

        # --- Événements de fin de stream ---
        try:
            # Parser les <tool_call> XML avant de finaliser (tous modes)
            bailing_calls = []
            if accumulated_text:
                self.adapter._log(f"[DEBUG] stream_end: accumulated_text first 200 chars: {accumulated_text[:200]}")
                bailing_calls = self._parse_bailing_tool_calls(accumulated_text)
                if bailing_calls:
                    self.adapter._log(f"[DEBUG] stream_end: parsed {len(bailing_calls)} tool call(s): {[(fc['function']['name'], fc['function']['arguments'][:80]) for fc in bailing_calls]}")
                else:
                    self.adapter._log(f"[DEBUG] stream_end: NO tool calls parsed. accumulated_text last 300 chars: ...{accumulated_text[-300:]}")
            else:
                self.adapter._log("[DEBUG] stream_end: accumulated_text EMPTY (model output no text)")

            # Émettre les function_call en SSE (nécessaire pour VS Code)
            fc_items = []
            for fc in bailing_calls:
                fc_id = fc["id"]
                # output_item.added pour le function_call
                fc_added = json.dumps({
                    "type": "response.output_item.added",
                    "output_index": 1 + len(fc_items),
                    "item": {
                        "id": fc_id, "object": "realtime.item",
                        "type": "function_call", "status": "completed",
                        "call_id": fc.get("call_id", fc_id),
                        "name": fc["function"]["name"],
                        "arguments": fc["function"]["arguments"],
                    },
                }, ensure_ascii=False)
                self.wfile.write(f"event: response.output_item.added\ndata: {fc_added}\n\n".encode("utf-8"))
                # function_call_arguments.done
                fc_done = json.dumps({
                    "type": "response.function_call_arguments.done",
                    "item_id": fc_id, "output_index": 1 + len(fc_items),
                    "name": fc["function"]["name"],
                    "arguments": fc["function"]["arguments"],
                }, ensure_ascii=False)
                self.wfile.write(f"event: response.function_call_arguments.done\ndata: {fc_done}\n\n".encode("utf-8"))
                # output_item.done pour le function_call (VS Code Copilot l'attend)
                fc_item_done = json.dumps({
                    "type": "response.output_item.done",
                    "output_index": 1 + len(fc_items),
                    "item": {
                        "id": fc_id, "object": "realtime.item",
                        "type": "function_call", "status": "completed",
                        "call_id": fc.get("call_id", fc_id),
                        "name": fc["function"]["name"],
                        "arguments": fc["function"]["arguments"],
                    },
                }, ensure_ascii=False)
                self.wfile.write(f"event: response.output_item.done\ndata: {fc_item_done}\n\n".encode("utf-8"))
                fc_items.append({
                    "id": fc_id, "type": "function_call",
                    "call_id": fc.get("call_id", fc_id),
                    "name": fc["function"]["name"],
                    "arguments": fc["function"]["arguments"],
                    "status": "completed",
                })
                self.wfile.flush()

            # Nettoyer le texte des blocs <tool_call> XML et <think> (affichage propre)
            display_text = accumulated_text
            if bailing_calls:
                import re
                # Nettoyer tous les formats XML d'outils
                display_text = accumulated_text
                for tag in ("tool_call", "create_file", "read_file", "run_in_terminal",
                             "write_file", "edit_file", "delete_file", "list_dir",
                             "manage_todo_list", "execute_command", "web_search", "web_fetch"):
                    display_text = re.sub(rf'<{tag}[\s>].*?</{tag}>', '', display_text, flags=re.DOTALL)
                display_text = re.sub(r'\n{3,}', '\n\n', display_text).strip()
            # Toujours nettoyer les <think> / <thinking> (Laguna, DeepSeek, etc.)
            import re
            display_text = re.sub(r'<think[\s>].*?</think>', '', display_text, flags=re.DOTALL)
            display_text = re.sub(r'<thinking[\s>].*?</thinking>', '', display_text, flags=re.DOTALL)
            display_text = re.sub(r'\n{3,}', '\n\n', display_text).strip()

            # Finaliser les content parts: reasoning (0) + texte (1)
            self._emit_content_part_done(item_id, 0, 0, "reasoning_text", "")
            self._emit_content_part_done(item_id, 0, 1, "output_text", display_text)
            self._emit_output_item_done(item_id, 0, "message", display_text, role="assistant")
            self.wfile.flush()

            # Construire l'output pour response.completed
            msg_item = {
                "id": item_id,
                "object": "realtime.item",
                "type": "message",
                "status": "completed",
                "role": "assistant",
                "content": [
                    {"type": "reasoning_text", "text": "", "annotations": []},
                    {"type": "output_text", "text": display_text, "annotations": []},
                ],
            }
            output_items = [msg_item] + fc_items + json_tool_calls

            # Fallback: si pas de texte mais des tool calls JSON (Ling natif)
            if not display_text and json_tool_calls:
                names = [tc["name"] for tc in json_tool_calls]
                display_text = f"[Tool calls: {', '.join(names)}]"
                self.adapter._log(f"[DEBUG] stream_end: {len(json_tool_calls)} JSON tool call(s): {names}")

            # 3. response.completed
            response_completed = json.dumps({
                "type": "response.completed",
                "response": {
                    "id": response_id,
                    "object": "response",
                    "status": "completed",
                    "output": output_items,
                    "output_text": display_text,
                    "usage": {"input_tokens": 0, "output_tokens": len(display_text.split()), "total_tokens": 0},
                },
            }, ensure_ascii=False)
            self.wfile.write(f"event: response.completed\ndata: {response_completed}\n\n".encode("utf-8"))
            self.wfile.flush()

            # 4. [DONE]
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            self.close_connection = True
        except Exception as e:
            import traceback
            self.adapter._log(f"[ERROR] stream_end crashed: {e}\n{traceback.format_exc()}")
            # Fallback : envoyer un response.completed minimal pour ne pas laisser
            # le client en attente infinie
            try:
                display_text = accumulated_text if 'accumulated_text' in dir() else ""
                response_completed = json.dumps({
                    "type": "response.completed",
                    "response": {
                        "id": response_id,
                        "object": "response",
                        "status": "completed",
                        "output": [{
                            "id": item_id, "type": "message", "role": "assistant",
                            "status": "completed",
                            "content": [{"type": "output_text", "text": display_text, "annotations": []}],
                        }],
                        "output_text": display_text,
                        "usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
                    },
                }, ensure_ascii=False)
                self.wfile.write(f"event: response.completed\ndata: {response_completed}\n\n".encode("utf-8"))
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            except Exception:
                pass

        # Stocker la réponse complète si demandé
        store = original_body.get("store", True)
        if store:
            stored_output = [{
                "id": item_id,
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": display_text, "annotations": [], "logprobs": []}],
            }]
            stored_response = {
                "id": response_id,
                "object": "response",
                "status": "completed",
                "output": stored_output,
                "output_text": display_text,
                "usage": {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0},
            }
            input_items = self._extract_input_items(original_body)
            self.adapter.store.put(response_id, stored_response, input_items)

    def _extract_input_items(self, body: dict) -> list[dict]:
        """Extrait les input items normalisés depuis le body."""
        raw_input = body.get("input", [])
        if isinstance(raw_input, str):
            return [{"type": "message", "role": "user", "content": raw_input}]
        if isinstance(raw_input, list):
            return raw_input
        return []


# ---------------------------------------------------------------------------
# Adaptateur principal
# ---------------------------------------------------------------------------

class ResponsesAdapter:
    """Proxy Responses API → Chat Completions API.

    Usage:
        adapter = ResponsesAdapter(chat_url="http://localhost:1412/v1/chat/completions")
        adapter.start(port=1413)  # écoute sur le port 1413
        # ... utiliser ...
        adapter.stop()
    """

    def __init__(self, chat_url: str = "http://127.0.0.1:1412/v1/chat/completions",
                  api_key: str = "", port: int = 1413, host: str = "127.0.0.1",
                  template_path: str = "", bailing_format: bool = False,
                  loaded_model: str = "", model_alias: str = "",
                  vision_image_max_side: int = 1024,
                  vision_image_quality: int = 85,
                  api_keys=None):
        self.chat_url = chat_url
        self.api_key = api_key
        # ApiKeyStore global : si la gestion multi-clés est active, le jeton
        # reçu doit correspondre à une clé nommée et la requête repart vers le
        # moteur avec sa clé interne (self.api_key).
        self.api_keys = api_keys
        self.port = port
        self.host = host
        self.template_path = template_path
        self.bailing_format = bailing_format
        self.loaded_model = loaded_model
        self.model_alias = model_alias
        self.store = ResponseStore()
        self._server: Optional[HTTPServer] = None
        self._thread: Optional[threading.Thread] = None
        self._running = False
        self._logs: list[str] = []

        # Compression des images vision (réduit la saturation du contexte)
        _set_image_compression(vision_image_max_side, vision_image_quality)

        if self.bailing_format:
            self._log("Bailing/XML tool format ENABLED (config)")

    def _accepted_models(self) -> set:
        """Modèles acceptés : le nom interne + l'ID public (alias)."""
        acc = set()
        if self.loaded_model:
            acc.add(self.loaded_model)
        if self.model_alias:
            acc.add(self.model_alias)
        return acc

    def _log(self, msg: str, *args):
        try:
            log_line = msg % args if args else msg
        except (TypeError, ValueError):
            log_line = msg + " " + " ".join(str(a) for a in args) if args else msg
        self._logs.append(log_line)
        if len(self._logs) > 200:
            self._logs = self._logs[-200:]

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def logs(self) -> list[str]:
        return list(self._logs)

    def start(self):
        """Démarre le serveur proxy dans un thread séparé."""
        if self._running:
            return

        ResponsesHandler.adapter = self

        try:
            self._server = ThreadingHTTPServer((self.host, self.port), ResponsesHandler)
            self._server.allow_reuse_address = True
        except OSError as e:
            self._log(f"ResponsesAdapter FAILED to bind {self.host}:{self.port}: {e}")
            self._running = False
            return

        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        self._running = True
        self._log(f"ResponsesAdapter started on http://{self.host}:{self.port}")

    def stop(self):
        """Arrête le serveur proxy (non-bloquant, force la fermeture)."""
        self._running = False
        server = self._server
        self._server = None
        if server:
            try:
                server.shutdown()
            except Exception:
                pass
            try:
                server.server_close()
            except Exception:
                pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2)
        self._log("ResponsesAdapter stopped")

    @property
    def responses_url(self) -> str:
        return f"http://{self.host}:{self.port}/v1/responses"
