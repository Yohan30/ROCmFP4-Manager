"""Description des champs éditables dans l'interface web.

Une seule source de vérité : les pages rendent les champs depuis ce schéma et
la validation relit le même schéma. Ajouter un réglage = une ligne ici.
"""

FIELDS = [
    # (clé, libellé, type, section, options/None, aide)
    ("display_name", "Nom affiché", "text", "Modèle", None,
     "Nom court montré dans l'interface (vide = nom du fichier)"),
    ("context_size", "Contexte (tokens)", "int", "Modèle", None,
     "Fenêtre de contexte demandée au moteur"),
    ("ninfer_kv_dtype", "Type de KV", "select", "Mémoire", [
        ("int8", "int8 — 12,0 Kio/token"),
        ("k8v4", "k8v4 — 9,3 Kio/token (mix K8/V4)"),
        ("fp8", "fp8 — 11,8 Kio/token"),
        ("nvfp4", "nvfp4 — 6,9 Kio/token"),
        ("k4v2", "k4v2 — 4,9 Kio/token"),
        ("vq2", "vq2 — 3,5 Kio/token"),
        ("bf16p", "bf16p — 17,5 Kio/token"),
        ("bf16", "bf16 — 22,7 Kio/token"),
    ], "Format de stockage du cache KV : plus petit = contexte plus long"),
    ("ninfer_kv_capacity", "Capacité KV", "text", "Mémoire", None,
     "« auto » ou un nombre de tokens"),
    ("ninfer_max_concurrency", "Concurrence", "int", "Mémoire", None,
     "Requêtes servies simultanément (partagent le cache KV)"),
    ("ninfer_spec", "Spéculation", "select", "Performance", [
        ("off", "Désactivée"),
        ("mtp", "MTP"),
        ("dflash", "DFlash"),
        ("dflash2", "DFlash2"),
    ], "Décodage spéculatif : accélère la génération"),
    ("ninfer_draft_tokens", "Tokens brouillon", "text", "Performance", None,
     "« auto » ou un nombre de tokens proposés par passe"),
    ("ninfer_lm_head_draft", "Tête de sortie optimisée", "bool", "Performance",
     None, "Raccourci la projection finale pendant la spéculation"),
    ("ninfer_vision", "Vision / multimodal", "bool", "Performance", None,
     "Active l'entrée d'images"),
    ("ninfer_prefill_chunk", "Bloc de prefill", "int", "Performance", None,
     "Tokens traités par passe de pré-remplissage"),
    ("ninfer_default_max_tokens", "Tokens max par défaut", "int", "Limites",
     None, "Longueur de réponse quand la requête n'en fixe pas"),
    ("ninfer_pending_timeout_ms", "Timeout d'attente (ms)", "int", "Limites",
     None, "Délai maximal d'une requête en file"),
    ("ninfer_host_context_mib", "Contexte en RAM (Mio)", "int", "Mémoire", None,
     "Mémoire système réservée au contexte hors VRAM (0 = désactivé)"),
    ("ninfer_rope_scaling_factor", "Facteur YaRN", "float", "Contexte", None,
     "1 = natif ; au-delà étend le contexte au prix de la qualité"),
    ("ninfer_model_id", "Identifiant du modèle", "text", "Identification", None,
     "Nom exposé par l'API"),
]

GLOBAL_FIELDS = [
    ("models_path", "Dossier des modèles", "path", "Chemins", None,
     "Où sont rangés les modèles sur le serveur"),
    ("lmstudio_path", "Dossier LM Studio", "path", "Chemins", None,
     "Source d'import LM Studio"),
    ("rocmfpx_path", "Dossier ROCmFPX", "path", "Chemins", None,
     "Builds ROCmFPX (llama-server)"),
    ("port", "Port par défaut", "int", "Serveur", None,
     "Port des nouvelles instances"),
    ("host", "Adresse d'écoute des moteurs", "text", "Serveur", None,
     "127.0.0.1 pour rester local, 0.0.0.0 pour le réseau"),
    ("web_host", "Écoute de l'interface web", "text", "Interface web", None,
     "0.0.0.0 rend l'interface accessible sur le réseau"),
    ("web_port", "Port de l'interface web", "int", "Interface web", None,
     "Défaut 8760"),
    ("web_password", "Mot de passe web", "password", "Interface web", None,
     "Requis dès que l'écoute n'est pas 127.0.0.1"),
    ("theme", "Thème", "select", "Apparence", [
        ("dark", "Sombre"), ("light", "Clair"),
    ], "Palette de l'application Qt"),
    ("chat_commands", "Commandes depuis le chat", "bool", "Assistant", None,
     "Autorise l'onglet Chat à exécuter des commandes shell (compilation, git…)"),
    ("hf_token", "Jeton HuggingFace", "password", "Modèles", None,
     "Jeton en lecture seule : dépôts privés ou soumis à licence (facultatif)"),
]

# Valeurs affichées quand la clé est absente de la config (les mêmes que
# celles utilisées par `src/web/__main__.py`).
GLOBAL_DEFAULTS = {
    "web_host": "127.0.0.1",
    "web_port": 8760,
    "theme": "dark",
    "chat_commands": True,
    "host": "127.0.0.1",
    "port": 1412,
}

ALL_FIELDS = FIELDS + GLOBAL_FIELDS
_BY_KEY = {field[0]: field for field in ALL_FIELDS}


def coerce(key: str, raw):
    """Convertit une valeur de formulaire selon le type déclaré."""
    field = _BY_KEY.get(key)
    if field is None:
        return raw
    kind = field[2]
    if kind == "int":
        try:
            return int(str(raw).strip() or 0)
        except ValueError:
            raise ValueError(f"{field[1]} : nombre entier attendu")
    if kind == "float":
        try:
            return float(str(raw).replace(",", ".").strip() or 0)
        except ValueError:
            raise ValueError(f"{field[1]} : nombre attendu")
    if kind == "bool":
        return str(raw).lower() in ("1", "true", "on", "yes", "oui")
    if kind == "select":
        allowed = {value for value, _ in (field[4] or [])}
        value = str(raw)
        if allowed and value not in allowed:
            raise ValueError(f"{field[1]} : valeur inconnue")
        return value
    return str(raw)


def clean(payload: dict, fields=FIELDS) -> dict:
    """Ne garde que les clés connues et les convertit."""
    known = {field[0] for field in fields}
    out = {}
    for key, raw in (payload or {}).items():
        if key in known:
            out[key] = coerce(key, raw)
    return out


def grouped(fields) -> list:
    """Regroupe les champs par section, dans l'ordre de déclaration."""
    order, buckets = [], {}
    for field in fields:
        section = field[3]
        if section not in buckets:
            buckets[section] = []
            order.append(section)
        buckets[section].append(field)
    return [(section, buckets[section]) for section in order]
