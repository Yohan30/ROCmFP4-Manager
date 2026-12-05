"""Tests de contrat de l'adaptateur OpenAI Responses → Chat Completions.

L'adaptateur (2 100 lignes) traduit dans les deux sens entre l'API Responses
(Open WebUI, VS Code Copilot) et le Chat Completions des moteurs locaux. Ses
quatre briques pures sont testées ici sans réseau ni moteur : une régression y
casse silencieusement les clients (mauvais champ, événement SSE manquant,
contexte perdu entre deux tours).

On vérifie le **contrat** observable par un client, pas l'implémentation :
noms d'événements SSE, indices de contenu, structure des items, conversion des
tokens et reprise par ``previous_response_id``.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.core.responses_adapter import (
    RequestTranslator,
    ResponseStore,
    ResponseTranslator,
    StreamTranslator,
    _gen_item_id,
    _gen_response_id,
    _split_text_on_data_uris,
)


# --- traduction requête : Responses → Chat Completions ---------------------

def test_instructions_deviennent_message_systeme():
    body = RequestTranslator.translate({
        "model": "m", "instructions": "Tu es un assistant.", "input": "bonjour",
    })
    assert body["messages"][0] == {"role": "system", "content": "Tu es un assistant."}
    assert body["messages"][1] == {"role": "user", "content": "bonjour"}


def test_max_output_tokens_devient_max_tokens():
    body = RequestTranslator.translate({"input": "x", "max_output_tokens": 512})
    assert body["max_tokens"] == 512
    assert "max_output_tokens" not in body


def test_parametres_supplementaires_passes_tels_quels():
    """Infernix/llama-server exposent top_k, min_p… : ils doivent traverser."""
    source = {"input": "x", "top_k": 20, "min_p": 0.05,
              "frequency_penalty": 0.1, "presence_penalty": 0.2,
              "repetition_penalty": 1.05, "seed": 42, "stop": ["\n\n"]}
    body = RequestTranslator.translate(source)
    for key, expected in source.items():
        if key == "input":
            continue
        assert body[key] == expected, key


def test_json_schema_est_traduit_en_response_format():
    schema = {"type": "object", "properties": {"a": {"type": "string"}}}
    body = RequestTranslator.translate({
        "input": "x",
        "text": {"format": {"type": "json_schema", "name": "ville",
                            "strict": True, "schema": schema}},
    })
    assert body["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "ville", "strict": True, "schema": schema},
    }


def test_json_object_est_traduit():
    body = RequestTranslator.translate({
        "input": "x", "text": {"format": {"type": "json_object"}},
    })
    assert body["response_format"] == {"type": "json_object"}


def test_outils_fonction_traduits_et_outils_natifs_ignores():
    body = RequestTranslator.translate({
        "input": "x",
        "tools": [
            {"type": "function", "name": "list_dir", "description": "liste",
             "parameters": {"type": "object"}, "strict": True},
            {"type": "web_search"},  # non supporté par le moteur
        ],
    })
    assert body["tools"] == [{
        "type": "function",
        "function": {"name": "list_dir", "description": "liste",
                     "parameters": {"type": "object"}, "strict": True},
    }]


def test_tool_choice_inconnu_est_ignore():
    body = RequestTranslator.translate({"input": "x", "tool_choice": "obligatoire"})
    assert "tool_choice" not in body
    body = RequestTranslator.translate({"input": "x", "tool_choice": "required"})
    assert body["tool_choice"] == "required"


def test_historique_tool_calls_reconstruit_pour_le_modele():
    """Un tour d'outil doit revenir au moteur sous sa forme Chat Completions."""
    body = RequestTranslator.translate({
        "input": [
            {"type": "message", "role": "user", "content": "liste les fichiers"},
            {"type": "function_call", "call_id": "call_1", "name": "list_dir",
             "arguments": "{\"path\": \"/tmp\"}"},
            {"type": "function_call_output", "call_id": "call_1", "output": "a.txt"},
            {"type": "message", "role": "user", "content": "merci"},
        ],
    })
    roles = [m["role"] for m in body["messages"]]
    assert roles == ["user", "assistant", "tool", "user"]
    assistant = body["messages"][1]
    assert assistant["tool_calls"][0]["id"] == "call_1"
    assert assistant["tool_calls"][0]["function"]["name"] == "list_dir"
    assert body["messages"][2]["tool_call_id"] == "call_1"
    assert body["messages"][2]["content"] == "a.txt"


def test_sortie_d_outil_non_textuelle_est_serialisee():
    body = RequestTranslator.translate({
        "input": [{"type": "function_call_output", "call_id": "c",
                   "output": {"ok": True}}],
    })
    assert body["messages"][0]["content"] == str({"ok": True})


def test_image_input_devient_image_url():
    body = RequestTranslator.translate({
        "input": [{
            "type": "message", "role": "user",
            "content": [
                {"type": "input_text", "text": "que vois-tu ?"},
                {"type": "input_image", "image_url": "data:image/png;base64,AAA"},
            ],
        }],
    })
    parts = body["messages"][0]["content"]
    assert parts[0] == {"type": "text", "text": "que vois-tu ?"}
    assert parts[1]["type"] == "image_url"
    assert parts[1]["image_url"]["url"].startswith("data:image/png")


def test_entree_vide_ne_produit_que_le_systeme():
    body = RequestTranslator.translate({"instructions": "sys"})
    assert body["messages"] == [{"role": "system", "content": "sys"}]


# --- découpage texte / images ---------------------------------------------

def test_split_texte_autour_des_data_uris():
    parts = _split_text_on_data_uris("avant data:image/png;base64,AAAA apres")
    assert [p["type"] for p in parts] == ["text", "image_url", "text"]
    assert parts[1]["image_url"]["url"] == "data:image/png;base64,AAAA"


def test_split_sans_image_renvoie_un_seul_texte():
    parts = _split_text_on_data_uris("juste du texte")
    assert parts == [{"type": "text", "text": "juste du texte"}]


# --- traduction réponse : Chat Completions → Responses ---------------------

def _chat_response(content="bonjour", **extra):
    message = {"role": "assistant", "content": content}
    message.update(extra)
    return {"id": "chatcmpl-1", "model": "m", "created": 1700000000,
            "choices": [{"index": 0, "message": message,
                         "finish_reason": "stop"}]}


def test_reponse_simple_produit_un_message():
    resp = ResponseTranslator.translate(_chat_response("bonjour"), {"model": "m"})
    assert resp["object"] == "response"
    assert resp["status"] == "completed"
    assert resp["id"].startswith("resp_")
    assert resp["output_text"] == "bonjour"
    message = resp["output"][0]
    assert message["type"] == "message" and message["role"] == "assistant"
    assert message["content"][0] == {"type": "output_text", "text": "bonjour",
                                     "annotations": [], "logprobs": []}


def test_reasoning_devient_un_item_separe():
    resp = ResponseTranslator.translate(
        _chat_response("réponse", reasoning_content="je réfléchis"), {"model": "m"})
    types = [item["type"] for item in resp["output"]]
    assert types == ["reasoning", "message"]
    assert resp["output"][0]["content"][0]["text"] == "je réfléchis"
    # Le texte complet expose raisonnement + réponse
    assert resp["output_text"] == "je réfléchis\nréponse"


def test_contenu_vide_utilise_le_reasoning_comme_repli():
    resp = ResponseTranslator.translate(
        _chat_response("", reasoning_content="seule trace"), {"model": "m"})
    message = next(i for i in resp["output"] if i["type"] == "message")
    assert message["content"][0]["text"] == "seule trace"


def test_tool_calls_devenent_des_function_call():
    resp = ResponseTranslator.translate(
        _chat_response(None, tool_calls=[{
            "id": "call_9", "type": "function",
            "function": {"name": "run", "arguments": "{\"cmd\": \"ls\"}"},
        }]), {"model": "m"})
    call = next(i for i in resp["output"] if i["type"] == "function_call")
    assert call["call_id"] == "call_9"
    assert call["name"] == "run"
    assert json.loads(call["arguments"]) == {"cmd": "ls"}
    assert call["id"].startswith("fc_")


def test_usage_traduit_avec_details_de_cache_et_reasoning():
    chat = _chat_response("x")
    chat["usage"] = {
        "prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120,
        "prompt_tokens_details": {"cached_tokens": 64},
        "completion_tokens_details": {"reasoning_tokens": 5},
    }
    usage = ResponseTranslator.translate(chat, {})["usage"]
    assert usage["input_tokens"] == 100
    assert usage["output_tokens"] == 20
    assert usage["input_tokens_details"]["cached_tokens"] == 64
    assert usage["output_tokens_details"]["reasoning_tokens"] == 5


def test_usage_absent_donne_des_zeros():
    usage = ResponseTranslator.translate(_chat_response("x"), {})["usage"]
    assert usage["total_tokens"] == 0
    assert usage["input_tokens_details"] == {"cached_tokens": 0,
                                             "cache_write_tokens": 0}


def test_champs_optionnels_de_la_requete_sont_reportes():
    resp = ResponseTranslator.translate(_chat_response("x"), {
        "model": "m", "instructions": "sys", "tool_choice": "auto",
        "parallel_tool_calls": False,
    })
    assert resp["instructions"] == "sys"
    assert resp["tool_choice"] == "auto"
    assert resp["parallel_tool_calls"] is False


# --- traduction du flux SSE -------------------------------------------------

def _events(line, item_id="msg_1"):
    return StreamTranslator.translate_events(line, item_id, item_id)


def _payloads(events):
    out = []
    for event in events:
        _, data = event.split("\ndata: ", 1)
        out.append(json.loads(data))
    return out


def test_lignes_non_sse_ignorees():
    assert _events("") == []
    assert _events(": ping") == []
    assert _events("data: [DONE]") == []
    assert _events("data: {invalide") == []


def test_delta_de_texte_produit_output_text_delta():
    line = "data: " + json.dumps({"choices": [{"delta": {"content": "bonjour"}}]})
    events = _events(line)
    assert len(events) == 1
    assert events[0].startswith("event: response.output_text.delta\n")
    payload = _payloads(events)[0]
    assert payload["delta"] == "bonjour"
    assert payload["content_index"] == 1
    assert payload["item_id"] == "msg_1"


def test_delta_de_reasoning_produit_reasoning_text_delta():
    line = "data: " + json.dumps(
        {"choices": [{"delta": {"reasoning_content": "hmm"}}]})
    payload = _payloads(_events(line))[0]
    assert payload["type"] == "response.reasoning_text.delta"
    assert payload["content_index"] == 0


def test_accents_preserves_dans_le_flux():
    """Le client reçoit de l'UTF-8 littéral, pas des séquences \\uXXXX."""
    line = "data: " + json.dumps({"choices": [{"delta": {"content": "déjà vu"}}]},
                                 ensure_ascii=True)
    events = _events(line)
    assert "déjà vu" in events[0]


def test_balise_think_redirigee_vers_le_reasoning():
    line = "data: " + json.dumps(
        {"choices": [{"delta": {"content": "<think>réflexion"}}]})
    payloads = _payloads(_events(line))
    assert [p["type"] for p in payloads] == ["response.reasoning_text.delta"]
    assert payloads[0]["delta"] == "réflexion"


def test_balise_think_fermee_separe_reasoning_et_texte():
    line = "data: " + json.dumps(
        {"choices": [{"delta": {"content": "<think>interne</think>visible"}}]})
    payloads = _payloads(_events(line))
    assert [p["type"] for p in payloads] == [
        "response.reasoning_text.delta", "response.output_text.delta"]
    assert payloads[0]["delta"] == "interne"
    assert payloads[1]["delta"] == "visible"


def test_appel_d_outil_produit_les_trois_evenements():
    line = "data: " + json.dumps({"choices": [{"delta": {"tool_calls": [{
        "id": "call_5", "function": {"name": "run", "arguments": "{\"cmd\":\"ls\"}"},
    }]}}]})
    payloads = _payloads(_events(line))
    assert [p["type"] for p in payloads] == [
        "response.output_item.added",
        "response.function_call_arguments.done",
        "response.output_item.done",
    ]
    assert payloads[0]["item"]["name"] == "run"
    assert payloads[1]["arguments"] == "{\"cmd\":\"ls\"}"
    assert payloads[2]["item"]["status"] == "completed"


def test_fragment_d_arguments_produit_un_delta():
    line = "data: " + json.dumps({"choices": [{"delta": {"tool_calls": [{
        "id": "call_5", "function": {"arguments": "{\"cm"},
    }]}}]})
    payloads = _payloads(_events(line))
    assert [p["type"] for p in payloads] == ["response.function_call_arguments.delta"]
    assert payloads[0]["delta"] == "{\"cm"


def test_chunk_sans_choices_ignore():
    line = "data: " + json.dumps({"usage": {"total_tokens": 3}})
    assert _events(line) == []


# --- stockage mémoire (previous_response_id) -------------------------------

def test_store_restitue_entree_plus_sortie():
    store = ResponseStore(max_stored=10)
    store.put("resp_1", {"output": [{"type": "message",
                                     "content": [{"type": "output_text",
                                                  "text": "réponse"}]}]},
              [{"role": "user", "content": "question"}])
    items = store.get_input_items("resp_1")
    assert items[0] == {"role": "user", "content": "question"}
    assert items[1]["type"] == "message"


def test_store_inconnu_renvoie_vide():
    assert ResponseStore().get_input_items("resp_absent") == []


def test_store_supprime_et_oublie_le_plus_ancien():
    store = ResponseStore(max_stored=2)
    store.put("resp_1", {}, [])
    store.put("resp_2", {}, [])
    store.put("resp_3", {}, [])
    assert store.get("resp_1") is None, "le plus ancien doit être évincé"
    assert store.get("resp_2") and store.get("resp_3")
    assert store.delete("resp_2") is True
    assert store.delete("resp_2") is False


# --- identifiants -----------------------------------------------------------

def test_formats_d_identifiants():
    assert _gen_response_id().startswith("resp_")
    assert _gen_item_id("msg").startswith("msg_")
    assert _gen_item_id() != _gen_item_id()
