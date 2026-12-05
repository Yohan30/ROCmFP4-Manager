"""Gestion de la configuration utilisateur."""

import copy
import json
import os
import re
import shlex
from pathlib import Path

_MISSING = object()


def _merge3(base, ours, theirs):
    """Fusion à trois voies : ``base`` = état chargé, ``ours`` = en mémoire,
    ``theirs`` = sur le disque.

    Règles, par clé :

    - présente dans ``base`` mais absente de ``ours`` → **supprimée par nous** :
      elle disparaît, même si le disque la contient encore (c'est ce qui
      faisait réapparaître une instance supprimée) ;
    - absente de ``base`` et présente des deux côtés → ajoutée par nous et par
      le disque : la nôtre gagne ;
    - modifiée chez nous (``ours != base``) → la nôtre gagne ;
    - sinon → la valeur du disque, y compris son absence (suppression
      externe).
    """
    if isinstance(ours, dict) and isinstance(theirs, dict):
        ref = base if isinstance(base, dict) else _MISSING
        keys = set(ours) | set(theirs) | (set(ref) if isinstance(ref, dict) else set())
        out = {}
        for key in keys:
            in_base = isinstance(ref, dict) and key in ref
            in_ours = key in ours
            in_theirs = key in theirs
            if in_base and not in_ours:
                continue
            base_value = ref[key] if in_base else _MISSING
            if in_ours and in_theirs:
                out[key] = _merge3(base_value, ours[key], theirs[key])
            elif in_ours:
                if in_base and ours[key] == base_value:
                    continue          # supprimée sur le disque, pas touchée ici
                out[key] = ours[key]
            elif in_theirs:
                out[key] = theirs[key]  # ajoutée sur le disque
        return out
    if base is _MISSING:
        return ours
    return theirs if ours == base else ours


def _sync_in_place(target: dict, source: dict):
    """Aligne ``target`` sur ``source`` sans remplacer les sous-dictionnaires.

    Les vues rendues aux widgets (``get_instance``, ``get_model_settings``…)
    sont des références vers ``_data`` : les remplacer les laisserait pointer
    sur une copie morte.
    """
    for key in [k for k in target if k not in source]:
        del target[key]
    for key, value in source.items():
        current = target.get(key, _MISSING)
        if isinstance(current, dict) and isinstance(value, dict):
            _sync_in_place(current, value)
        else:
            target[key] = copy.deepcopy(value)


def _model_key(model_path: str) -> str:
    """Extrait une clé unique pour un modèle depuis son chemin."""
    return Path(model_path).name


# Token de la forme VAR=VALEUR (nom de variable POSIX pur) dans les args
# avancés : ce sont des variables d'ENvironnement, pas des arguments CLI.
# Les arguments llama.cpp commencent par "-" → aucune ambiguïté, même pour
# la forme --flag=value.
_ENV_TOKEN_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$")


def split_env_tokens(args_str: str):
    """Sépare les tokens VAR=VALEUR (variables d'environnement) des arguments
    CLI d'une chaîne d'args avancés.

    Sans cette séparation, un token comme ``ROCBLAS_USE_HIPBLASLT=1`` est passé
    en ligne de commande et llama-server le rejette (« invalid argument »).
    Le caller ``build_server_args`` retire ces tokens des args, et
    ``build_server_env`` les réinjecte dans l'environnement du serveur.

    Returns: (env: dict, cli_tokens: list[str])
    Raises:  ValueError si la chaîne est malformée (guillemet non fermé…).
    """
    tokens = shlex.split(args_str or "")
    env, cli = {}, []
    for tok in tokens:
        m = _ENV_TOKEN_RE.match(tok)
        if m:
            env[m.group(1)] = m.group(2)
        else:
            cli.append(tok)
    return env, cli


class Config:
    """Charge et sauvegarde la configuration depuis default_settings.json + user overrides."""

    DEFAULTS_PATH = Path(__file__).parent.parent.parent / "config" / "default_settings.json"
    CONFIG_DIR = Path.home() / ".config" / "rocmfp4-manager"
    CONFIG_PATH = CONFIG_DIR / "settings.json"

    def __init__(self):
        self._defaults = {}
        # Instances retirées volontairement : sans cette mémoire, la fusion ne
        # peut pas distinguer une suppression voulue d'une disparition
        # accidentelle de l'état en mémoire.
        self._removed_instances: set[str] = set()
        self._data = self._load()
        self._snapshot = copy.deepcopy(self._data)
        migrated = self._ensure_instances()
        if migrated:
            self.save()

    def _load(self) -> dict:
        """Charge la config: d'abord les défauts, puis les surcharges utilisateur."""
        defaults = {}
        if self.DEFAULTS_PATH.exists():
            with open(self.DEFAULTS_PATH) as f:
                defaults = json.load(f)
        self._defaults = defaults

        overrides = self._read_overrides()

        merged = {**defaults, **overrides}
        # Fusion profonde pour rocmfpx_profiles (les overrides complètent les defaults)
        if "rocmfpx_profiles" in defaults and "rocmfpx_profiles" in overrides:
            merged["rocmfpx_profiles"] = {**defaults["rocmfpx_profiles"], **overrides["rocmfpx_profiles"]}
        # Résoudre les chemins ~
        for key in ("models_path", "lmstudio_path", "rocmfpx_path"):
            if key in merged and isinstance(merged[key], str):
                merged[key] = str(Path(merged[key]).expanduser())
        return merged

    def _read_overrides(self) -> dict:
        """Relit le fichier utilisateur tel qu'il est sur le disque."""
        if not self.CONFIG_PATH.exists():
            return {}
        try:
            with open(self.CONFIG_PATH) as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def save(self):
        """Sauvegarde les seules surcharges, sans écraser une modification externe.

        Le fichier n'est plus un instantané complet de la config : seules les
        clés qui diffèrent des défauts sont écrites. Et avant d'écrire, les
        changements faits hors de l'application (édition à la main, autre
        outil) sont fusionnés : une clé que l'application n'a pas touchée depuis
        le chargement garde sa valeur du disque. Sans cette fusion, chaque
        enregistrement réécrivait tout avec l'état en mémoire et perdait les
        réglages modifiés entre-temps.
        """
        self.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        on_disk = self._read_overrides()
        merged = _merge3(self._snapshot, self._data, on_disk)
        self._restore_lost_instances(merged, on_disk)
        _sync_in_place(self._data, merged)
        self._snapshot = copy.deepcopy(merged)

        self._write_payload(merged)

    def force_save(self):
        """Écrit l'état en mémoire sans fusion.

        Réservé aux opérations structurelles demandées explicitement (retrait
        d'une instance) : une renumérotation rend les clés du disque
        obsolètes, la fusion les réintroduirait comme des ajouts externes.
        """
        self.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        self._write_payload(self._data)
        self._snapshot = copy.deepcopy(self._data)

    def _write_payload(self, data: dict):
        payload = {
            key: value for key, value in data.items()
            if self._defaults.get(key, _MISSING) != value
        }
        text = json.dumps(payload, indent=2, ensure_ascii=True) + "\n"
        try:
            if self.CONFIG_PATH.read_text(encoding="utf-8") == text:
                return
        except OSError:
            pass
        tmp = self.CONFIG_PATH.with_name(self.CONFIG_PATH.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.CONFIG_PATH)

    def _restore_lost_instances(self, merged: dict, on_disk: dict):
        """Remet une instance effacée par accident, et le signale.

        Une instance ne peut disparaître que par ``remove_instance()``. Si le
        fichier en contient une que l'état fusionné a perdue sans qu'on l'ait
        demandé, on la restaure : mieux vaut une instance fantôme qu'une
        configuration de modèle perdue.
        """
        disk_instances = (on_disk or {}).get("instances")
        if not isinstance(disk_instances, dict):
            return
        merged_instances = merged.setdefault("instances", {})
        for iid, value in disk_instances.items():
            if iid in merged_instances or iid in self._removed_instances:
                continue
            merged_instances[iid] = value
            try:
                from src.core import applog
                applog.get().warning(
                    "config: instance %s absente de l'état en mémoire, restaurée "
                    "depuis le fichier", iid)
            except Exception:
                pass

    def get(self, key: str, default=None):
        return self._data.get(key, default)

    def set(self, key: str, value):
        self._data[key] = value

    def get_model_args(self, model_path: str) -> str:
        """Retourne les arguments avancés spécifiques à un modèle.
        Si le modèle n'a pas d'args dédiés, utilise les args globaux.
        """
        key = _model_key(model_path)
        model_args = self._data.get("model_advanced_args", {})
        return model_args.get(key, self._data.get("advanced_args", ""))

    def set_model_args(self, model_path: str, args: str):
        """Sauvegarde les arguments avancés pour un modèle spécifique."""
        key = _model_key(model_path)
        if "model_advanced_args" not in self._data:
            self._data["model_advanced_args"] = {}
        self._data["model_advanced_args"][key] = args

    # ------------------------------------------------------------------
    # Paramètres par modèle (profils modèles)
    # ------------------------------------------------------------------

    # Liste des clés qui peuvent être sauvegardées par modèle
    MODEL_SETTING_KEYS = [
        "backend", "context_size", "batch_size", "ubatch_size",
        "gpu_layers", "flash_attn", "no_kv_unified", "parallel",
        "cache_type_k", "cache_type_v",
        "mtp_enabled", "mtp_n_max", "mtp_p_min", "mtp_p_split",
        "env_hsa_override_gfx", "env_unified_memory", "env_prepend_ld_library_path",
        "rocmfpx_active_profile", "port",
        "devices", "split_mode", "tensor_split", "main_gpu",
        "mtp_ngram", "mmproj_device",
        "ninfer_kv_capacity", "ninfer_kv_dtype", "ninfer_max_concurrency",
        "ninfer_draft_tokens", "ninfer_spec", "ninfer_lm_head_draft", "ninfer_vision",
        "ninfer_model_id", "ninfer_variant",
        "ninfer_binary", "ninfer_rope_scaling_factor", "ninfer_rope_original_context",
        "ninfer_host_kv_mib", "ninfer_tolerant_tool_calls", "ninfer_default_max_tokens",
        "ninfer_preserve_thinking",
        "ninfer_media_cache_mib", "ninfer_media_live_mib",
        "ninfer_device_state_slots", "ninfer_host_state_slots",
        "ninfer_max_pending_requests", "ninfer_max_private_continuations",
        "ninfer_max_shared_prefixes",
        "ninfer_pending_timeout_ms",
        "ninfer_default_thinking_budget", "ninfer_prefill_chunk",
        "halogen_image", "halogen_vision", "halogen_ctx", "halogen_kv_pool",
        "halogen_max_tok",
        "halogen_pin_trunk",
        "display_name",
    ]

    def get_model_setting(self, model_path: str, key: str, default=None):
        """Récupère un paramètre pour un modèle spécifique, avec fallback global."""
        if not model_path:
            return self.get(key, default)
        model_key = _model_key(model_path)
        model_settings = self._data.get("model_settings", {})
        if model_key in model_settings and key in model_settings[model_key]:
            return model_settings[model_key][key]
        return self.get(key, default)

    def default_device(self) -> str:
        """Device par défaut des NOUVEAUX modèles (global).

        Utilisé quand un modèle n'a ni ``device`` explicite (≠ auto),
        ni ``devices``, ni ``backend`` propre. Sur cette machine :
        ``Vulkan1`` = iGPU Strix (Vulkan0 = RTX 5090, réservée à NInfer).
        Retourne "" si non défini (comportement legacy = backend global).
        """
        dd = (self.get("default_device", "") or "").strip()
        if dd.lower() == "auto":
            return ""
        return dd

    def set_model_settings(self, model_path: str, settings: dict):
        """Sauvegarde plusieurs paramètres pour un modèle spécifique."""
        if not model_path:
            return
        model_key = _model_key(model_path)
        if "model_settings" not in self._data:
            self._data["model_settings"] = {}
        if model_key not in self._data["model_settings"]:
            self._data["model_settings"][model_key] = {}
        self._data["model_settings"][model_key].update(settings)

    def get_model_settings(self, model_path: str) -> dict:
        """Retourne tous les paramètres sauvegardés pour un modèle."""
        if not model_path:
            return {}
        model_key = _model_key(model_path)
        return self._data.get("model_settings", {}).get(model_key, {})

    def has_model_settings(self, model_path: str) -> bool:
        """Vérifie si un modèle a des paramètres personnalisés."""
        return bool(self.get_model_settings(model_path))

    def remove_model_settings(self, model_path: str):
        """Supprime le profil de paramètres d'un modèle (retour aux défauts globaux)."""
        if not model_path:
            return
        key = _model_key(model_path)
        self._data.get("model_settings", {}).pop(key, None)
        self._data.get("model_advanced_args", {}).pop(key, None)

    @property
    def data(self) -> dict:
        return self._data

    # ------------------------------------------------------------------
    # Instances (serveurs multiples)
    # ------------------------------------------------------------------

    INSTANCE_KEYS = [
        "name", "port", "host", "api_key", "api_key_enabled", "api_mode",
        "last_model", "last_mtp_model", "last_mmproj_model", "last_draft_model",
        "chat_template", "active",
    ]

    def _default_instance(self, instance_id: str) -> dict:
        port = 1412 if instance_id == "1" else 1414
        return {
            "name": f"Instance {instance_id}",
            "port": port,
            "host": "127.0.0.1",
            "api_key": "",
            "api_key_enabled": False,
            "api_mode": "chat_completions",
            "last_model": "",
            "last_mtp_model": "",
            "last_mmproj_model": "",
            "last_draft_model": "",
            "chat_template": "",
            "active": False,
            "autostart": False,
        }

    def _ensure_instances(self) -> bool:
        """Migration : transforme l'ancienne config globale en instances.

        Retourne True si une migration a été effectuée (instances créées).
        """
        migrated = False
        if "instances" not in self._data or not isinstance(self._data["instances"], dict):
            legacy = {
                "port": self._data.get("port", 1412),
                "host": self._data.get("host", "127.0.0.1"),
                "api_key": self._data.get("api_key", ""),
                "api_key_enabled": self._data.get("api_key_enabled", False),
                "api_mode": self._data.get("api_mode", "chat_completions"),
                "last_model": self._data.get("last_model", ""),
                "last_mtp_model": self._data.get("last_mtp_model", ""),
                "last_mmproj_model": self._data.get("last_mmproj_model", ""),
                "last_draft_model": self._data.get("last_draft_model", ""),
                "chat_template": self._data.get("chat_template", ""),
                "active": False,
            }
            inst1 = self._default_instance("1")
            inst1.update({k: v for k, v in legacy.items() if k in inst1})
            inst1["name"] = "Instance 1"
            self._data["instances"] = {"1": inst1, "2": self._default_instance("2")}
            migrated = True

        # Garantir que toutes les clés existent sur chaque instance
        for iid in self.instance_ids():
            inst = self._data["instances"].setdefault(iid, self._default_instance(iid))
            base = self._default_instance(iid)
            for k, v in base.items():
                inst.setdefault(k, v)
            inst["name"] = inst.get("name") or base["name"]
        return migrated

    def instance_ids(self) -> list[str]:
        ids = list(self._data.get("instances", {}).keys())
        return sorted(ids, key=lambda x: int(x) if str(x).isdigit() else 9999)

    def autostart_instance_ids(self) -> list[str]:
        """Ids des instances marquées « Démarrage automatique »."""
        return [
            iid for iid in self.instance_ids()
            if self.instance_value(iid, "autostart", False)
        ]

    def get_instance(self, instance_id: str) -> dict:
        return self._data.setdefault("instances", {}).setdefault(
            instance_id, self._default_instance(instance_id))

    def instance_value(self, instance_id: str, key: str, default=None):
        return self.get_instance(instance_id).get(key, default)

    def set_instance_value(self, instance_id: str, key: str, value):
        self.get_instance(instance_id)[key] = value

    def add_instance(self) -> str:
        """Ajoute une instance avec un port libre et retourne son id."""
        self._ensure_instances()
        next_id = max((int(i) for i in self.instance_ids() if str(i).isdigit()), default=0) + 1
        used_ports = {int(self.instance_value(i, "port", 0)) for i in self.instance_ids()}
        port = 1414
        while port in used_ports:
            port += 2
        inst = self._default_instance(str(next_id))
        inst["port"] = port
        self._data["instances"][str(next_id)] = inst
        return str(next_id)

    def remove_instance(self, instance_id: str):
        """Supprime une instance, puis renumérote les suivantes 1..N.

        Sans renumérotation, une suppression laisse un trou (« 1, 2, 3, 5 »)
        et les libellés ne correspondent plus à l'ordre d'affichage.
        """
        insts = self._data.get("instances", {})
        if instance_id not in insts:
            return []
        del insts[instance_id]
        self._removed_instances.add(instance_id)
        mapping = self.renumber_instances()
        self.force_save()
        return mapping

    def renumber_instances(self) -> list:
        """Compacte les identifiants en 1..N, en conservant l'ordre.

        Retourne la liste des couples (ancien, nouveau) pour que l'appelant
        puisse remapper ce qui garde des références (contrôleurs, PID files).
        """
        insts = self._data.get("instances", {})
        if not isinstance(insts, dict):
            return []
        ordered = sorted(insts.items(),
                         key=lambda kv: int(kv[0]) if str(kv[0]).isdigit() else 9999)
        mapping = [(old, str(index)) for index, (old, _) in enumerate(ordered, start=1)]
        self._data["instances"] = {new: value for (old, new), (_, value)
                                   in zip(mapping, ordered)}
        self._removed_instances.clear()
        return [(old, new) for old, new in mapping if old != new]

    def instance_api_url(self, instance_id: str) -> str:
        host = self.instance_value(instance_id, "host", "127.0.0.1")
        port = int(self.instance_value(instance_id, "port", 1412))
        return f"http://{host}:{port}"

    def instance_api_chat_url(self, instance_id: str) -> str:
        return f"{self.instance_api_url(instance_id)}/v1/chat/completions"

    def free_memory_mb(self) -> int:
        """Mémoire système disponible (MemAvailable) en Mo."""
        try:
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemAvailable:"):
                        return int(line.split()[1]) // 1024
        except OSError:
            pass
        return 0

    @property
    def models_path(self) -> Path:
        p = Path(self.get("models_path", "~/models/rocmfp4"))
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def port(self) -> int:
        return int(self.get("port", 1412))

    @property
    def api_url(self) -> str:
        host = self.get("host", "127.0.0.1")
        return f"http://{host}:{self.port}"

    @property
    def api_chat_url(self) -> str:
        return f"{self.api_url}/v1/chat/completions"

    @property
    def api_completions_url(self) -> str:
        return f"{self.api_url}/v1/completions"

    @property
    def api_embeddings_url(self) -> str:
        return f"{self.api_url}/v1/embeddings"

    @property
    def api_health_url(self) -> str:
        return f"{self.api_url}/health"

    # ------------------------------------------------------------------
    # Lucebox / dflash_server
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Halogen (halogen-flash-server, conteneur peonist-ai)
    # ------------------------------------------------------------------

    HALOGEN_DEFAULT_IMAGE = "ghcr.io/peonist-ai/halogen-flash-server:0.20.7"
    HALOGEN_WEIGHT_DIR = Path.home() / "models" / "halogen"

    def is_halogen_model(self, model_path: str) -> bool:
        """Détecte un checkpoint Halogen (.hgn) pour le conteneur halogen-flash-server.

        Un dossier contenant au moins un fichier ``.hgn`` (ex.
        ``~/models/halogen/qwen38-flash-next-w4b.hgn`` + son overlay) est
        un modèle Halogen. Le serveur est alors lancé via ``podman`` plutôt
        que llama-server : il sert nativement /v1/chat/completions ET
        /v1/responses (pas d'adaptateur).
        """
        if not model_path:
            return False
        p = Path(model_path)
        if p.suffix.lower() == ".hgn":
            return True
        # Chemin pointant vers un dossier de poids Halogen
        if p.is_dir() and any(f.suffix.lower() == ".hgn" for f in p.iterdir()):
            return True
        return False

    def halogen_env(self, model_path: str, instance_id: str = "1") -> dict:
        """Variables d'environnement du conteneur halogen-flash-server.

        Le conteneur est configuré uniquement par des variables HALOGEN_*.
        Budget mémoire validé sur la machine (Strix 124 Go, GTT 105 Go) :
        ctx 65536 + pool 65536 (1 conversation) ≈ 4,5 Go de KV device,
        les poids verrouillés (~68 Go) + host-KV NInfer (36 Go) tiennent.
        """
        g = lambda k, d: self.get_model_setting(model_path, k, d)
        port = int(self.instance_value(instance_id, "port", 1414))
        # Pré-réglages machine (Strix 124 Go / GTT 105 Go) : ctx 64k, pool
        # 64k = 1 conversation. Editables par modèle (halogen_ctx / kv_pool).
        # Le moteur exige des multiples de 256 (alignement des blocs KV) :
        # 134000 → « at least --ctx 134000, a multiple of 256 ». On arrondit
        # par défaut (134000 → 133888) ; le pool doit rester ≥ ctx.
        ctx = (int(g("halogen_ctx", 65536) or 65536) // 256) * 256
        kv_pool = (int(g("halogen_kv_pool", 65536) or 65536) // 256) * 256
        if kv_pool < ctx:
            kv_pool = ctx
        # Slots KV = requêtes servies en parallèle. Le pool est PARTAGÉ : deux
        # slots = deux moitiés de pool, donc deux fois moins de contexte par
        # requête. Une requête ne peut pas réclamer plus que sa part.
        slots = max(1, min(8, int(g("halogen_kv_slots", 1) or 1)))
        if slots > 1:
            per_slot = max(256, (kv_pool // slots // 256) * 256)
            if ctx > per_slot:
                ctx = per_slot
        # Arène de prefill (HALOGEN_MAX_TOK) : plus gros appel de prefill en
        # une fois. ~16,7 Go à 32768, ~8,4 Go à 16384 (prefill ~8 % plus
        # lent, réponses identiques). À baisser si le moteur signale «
        # internal sizing error in the per-forward arena » (vu avec un pool
        # 131k sur machine partagée).
        max_tok = int(g("halogen_max_tok", 32768) or 32768)
        env = {
            # Port API publié (remplace le 8731 par défaut du conteneur)
            "HALOGEN_API_PORT": str(port),
            # Contexte : 64k par défaut (1 conversation à la fois, budget machine)
            "HALOGEN_CTX": str(ctx),
            # Pool KV : 1 conversation 64k (~4,5 Go device, dans le GTT 105 Go)
            "HALOGEN_KV_POOL_POSITIONS": str(kv_pool),
            # Arène de prefill : 32768 par défaut, 16384 si l'arena ne tient pas
            "HALOGEN_MAX_TOK": str(max_tok),
            # Slots KV : 1 conversation à la fois par défaut ; 2+ pour servir
            # plusieurs requêtes en parallèle (tâches auxiliaires d'un agent).
            "HALOGEN_KV_SLOTS": str(slots),
            # Pin des poids : OFF par défaut sur cette machine partagée. Le pin
            # exige MemAvailable ≥ poids + 16 Go (81,6 Go), ce qui ne tient pas
            # avec NInfer (36 Go host-KV) en cours. OFF = poids via page cache
            # (décode plus lent sous pression, mais démarre).
            "HALOGEN_FLASH_PIN_TRUNK": "1" if g("halogen_pin_trunk", False) else "0",
        }
        if model_path and Path(model_path).is_file():
            # Le dossier du checkpoint est monté sur /models : on nomme le
            # fichier explicitement, car l'image a son propre défaut (w4b) et
            # chargerait le mauvais .hgn si plusieurs cohabitent.
            env["HALOGEN_CHECKPOINT"] = f"/models/{Path(model_path).name}"
        if g("halogen_vision", False):
            # Vision : chercher la tower à côté des poids (sidecar séparé)
            env["HALOGEN_VISION_TOWER"] = "1"
        return env

    def halogen_model_path(self, model_path: str = "") -> str:
        """Retourne le checkpoint Halogen à utiliser.

        Si ``model_path`` est fourni et est un chemin ``.hgn`` (ou un dossier
        de poids Halogen), on le renvoie tel quel. Sinon on cherche le premier
        checkpoint dans ``HALOGEN_WEIGHT_DIR`` (``~/models/halogen``) : le
        checkpoint de base (``*.hgn`` sans ``.overlay``), sinon le dossier.
        """
        if model_path:
            p = Path(model_path)
            if p.suffix.lower() == ".hgn" or (p.is_dir() and any(
                    f.suffix.lower() == ".hgn" for f in p.iterdir() if f.is_file())):
                return str(p)
        d = self.HALOGEN_WEIGHT_DIR
        if d.is_dir():
            base = [f for f in d.iterdir()
                    if f.is_file() and f.suffix.lower() == ".hgn"
                    and ".overlay" not in f.name.lower()]
            if base:
                return str(sorted(base)[0])
            if any(f.suffix.lower() == ".hgn" for f in d.iterdir() if f.is_file()):
                return str(d)
        return ""

    def is_lucebox_model(self, model_path: str) -> bool:
        """Détecte si le modèle nécessite dflash_server (Lucebox/DeepSeek V4)."""
        name = Path(model_path).name.lower()
        if not any(kw in name for kw in [
            "deepseek-v4-flash", "rocmfp2-strix", "ds4", "dspark"
        ]):
            return False
        for p in [
            Path.home() / "ROCmFPX-profiles" / "dflash-ds4" / "server" / "build" / "dflash_server",
            Path.home() / "lucebox" / "server" / "build-hip" / "dflash_server",
        ]:
            if p.exists():
                return p
        return False

    def is_ninfer_model(self, model_path: str) -> bool:
        """Détecte un artefact NInfer (.ninfer) pour RTX 5090 / RTX 3090.

        Reconnaît aussi les artefacts ``.infernix`` (fork Infernix du même
        moteur, utilisé pour Qwen3.8-Flash-Next NVFP4) : le lancement, la
        propagation de l'id public (``ninfer_model_id``) et le fait que le
        moteur sert /v1/responses nativement sont identiques.
        """
        if not model_path:
            return False
        return Path(model_path).suffix.lower() in (".ninfer", ".infernix")

    def is_infernix_engine(self, model_path: str) -> bool:
        """True si le modèle est servi par Infernix (fork Wallawalla47).

        Les options agentiques et de cache de préfixe récentes
        (--restore-tool-reasoning, --cache-tool-hold-secs, --prefix-cache-file,
        --host-context-mib…) n'existent que dans Infernix : on les réserve aux
        artefacts ``.infernix`` ou aux modèles dont le binaire est infernix-serve.
        """
        if not model_path:
            return False
        if Path(model_path).suffix.lower() == ".infernix":
            return True
        b = self.ninfer_binary_path(model_path)
        return bool(b) and "infernix" in b.name.lower()

    NINFER_VARIANTS = ("5090", "3090", "nicefox")

    def ninfer_variant(self, model_path: str) -> str:
        """Retourne la variante moteur NInfer : '5090' (sm_120a), '3090' (sm_86)
        ou 'nicefox' (fork co-l/ninfer, sm_120a, archi state-slots + DFlash2)."""
        v = str(self.get_model_setting(model_path, "ninfer_variant", "5090")).strip()
        return v if v in self.NINFER_VARIANTS else "5090"

    def ninfer_variant_label(self, model_path: str) -> str:
        """Libellé court de la variante NInfer (titre de groupe / label profil)."""
        v = self.ninfer_variant(model_path)
        return {"5090": "RTX 5090", "3090": "RTX 3090",
                "nicefox": "nicefox (co-l)"}.get(v, v)

    def ninfer_binary_home(self, model_path: str) -> Path:
        """Dossier d'installation du moteur NInfer selon la variante."""
        return Path.home() / f"ninfer-{self.ninfer_variant(model_path)}"

    def ninfer_binary_path(self, model_path: str):
        """Binaire ninfer-serve explicite (override par modèle), sinon None.

        Permet d'utiliser un fork (ex. gzenz/ninfer kv-nvfp4-yarn) en
        complément des variantes ~/ninfer-5090 / ~/ninfer-3090, sans toucher
        au binaire existant.
        """
        b = str(self.get_model_setting(model_path, "ninfer_binary", "")).strip()
        if b:
            return Path(b).expanduser()
        return None

    # Suffixe des GGUF multi-parties (« ...-00001-of-00002 »).
    _MODEL_PART_RE = re.compile(r"-\d{5}-of-\d{5}$")
    _MODEL_EXTENSIONS = (".gguf", ".infernix", ".ninfer", ".hgn")

    @classmethod
    def short_model_name(cls, model_path: str, max_len: int = 48) -> str:
        """Nom de fichier raccourci pour l'affichage (sans dossier ni suffixe)."""
        name = Path(model_path).name
        lower = name.lower()
        for ext in cls._MODEL_EXTENSIONS:
            if lower.endswith(ext):
                name = name[: -len(ext)]
                break
        name = cls._MODEL_PART_RE.sub("", name)
        if name.lower().startswith("mmproj-"):
            name = name[len("mmproj-"):]
        if len(name) > max_len:
            # Ellipse au milieu : on garde le début du nom et la fin (quant).
            head = (max_len - 1) // 2
            tail = max_len - 1 - head
            name = f"{name[:head]}…{name[-tail:]}"
        return name

    def display_model_name(self, model_path: str) -> str:
        """Nom court à afficher pour un modèle (UI, notifications).

        Priorité : nom personnalisé saisi dans la Config (``display_name``),
        puis l'id public NInfer (``ninfer_model_id``, celui que le moteur sert
        et que les clients envoient), puis le nom de fichier raccourci (sans
        dossier, extension ni suffixe multi-parties).
        """
        if not model_path:
            return ""
        explicit = str(self.get_model_setting(model_path, "display_name", "") or "").strip()
        if explicit:
            return explicit
        if self.is_ninfer_model(model_path):
            mid = str(self.get_model_setting(model_path, "ninfer_model_id", "")).strip()
            if mid:
                return mid
        return self.short_model_name(model_path)

    def build_ninfer_args(self, model_path: str, instance_id: str = "1") -> list:
        """Construit la liste d'arguments pour ninfer-serve.

        NInfer est un moteur CUDA dédié (RTX 5090 / sm_120a ou RTX 3090 / sm_86) :
        ses flags sont différents de ceux de llama-server. On réutilise
        ``context_size`` comme --max-context.
        """
        g = lambda k, d: self.get_model_setting(model_path, k, d)
        host = self.instance_value(instance_id, "host", "127.0.0.1")
        args = [
            str(model_path),
            "--host", host,
            "--port", str(self.instance_value(instance_id, "port", 1412)),
            "--max-context", str(int(g("context_size", 32768))),
        ]

        model_id = str(g("ninfer_model_id", "")).strip()
        if model_id:
            args.extend(["--model-id", model_id])

        kv = str(g("ninfer_kv_capacity", "auto")).strip() or "auto"
        args.extend(["--kv-capacity", kv])

        kv_dtype = str(g("ninfer_kv_dtype", "bf16")).strip() or "bf16"
        if kv_dtype in ("bf16", "bf16p", "int8", "rk8v4", "fp8", "nvfp4", "k8v4", "vq2", "k4v2"):
            args.extend(["--kv-dtype", kv_dtype])

        mc = int(g("ninfer_max_concurrency", 2) or 2)
        args.extend(["--max-concurrency", str(max(1, min(8, mc)))])

        # « auto » = largeur de vérification adaptative (Infernix >= 2026-10-31,
        # MTP « adaptive-mtp » ou DFlash/DFlash2) ; sinon un nombre fixe de drafts.
        draft_raw = str(g("ninfer_draft_tokens", 3) or 0).strip()
        if draft_raw.lower() == "auto":
            spec = str(g("ninfer_spec", "mtp")).strip() or "mtp"
            args.extend(["--spec", spec, "--draft-tokens", "auto"])
            if g("ninfer_lm_head_draft", True):
                args.append("--lm-head-draft")
        else:
            draft_tokens = int(draft_raw or 0)
            if draft_tokens > 0:
                # mtp (Qwen MTP head), dflash (35B-A3B) ou dflash2 (Qwen3.8-27B +
                # poids DFlash2 compagnon, fork nicefox ; drafts 1..15).
                spec = str(g("ninfer_spec", "mtp")).strip() or "mtp"
                args.extend(["--spec", spec, "--draft-tokens", str(draft_tokens)])
                if g("ninfer_lm_head_draft", True):
                    args.append("--lm-head-draft")

        if g("ninfer_vision", False):
            args.append("--vision")
            # Buffers média : par défaut on NE les transmet PAS (0) → défauts
            # moteur (cache 1024 MiB + live 2048 MiB), dimensionnés pour la
            # taille d'image maximale supportée. Ne les réduire que si la VRAM
            # est vraiment serrée : un --media-live-mib trop petit empêche le
            # démarrage ("media live-byte capacity cannot hold the maximum
            # supported Vision prompt").
            media_cache = int(g("ninfer_media_cache_mib", 0) or 0)
            if media_cache > 0:
                args.extend(["--media-cache-mib", str(media_cache)])
            media_live = int(g("ninfer_media_live_mib", 0) or 0)
            if media_live > 0:
                args.extend(["--media-live-mib", str(media_live)])

        # Extension de contexte YaRN + KV NVFP4/hôte (fork gzenz/ninfer
        # kv-nvfp4-yarn) : flags supplémentaires pour le contexte étendu.
        rope_factor = float(g("ninfer_rope_scaling_factor", 0.0) or 0.0)
        if rope_factor > 1.0:
            if self.is_infernix_engine(model_path):
                # Infernix : YaRN remplace --rope-scaling-factor, et il n'a pas
                # d'équivalent à --rope-scaling-original-context.
                args.extend(["--rope-yarn-factor", f"{rope_factor:g}"])
            else:
                args.extend(["--rope-scaling-factor", f"{rope_factor:g}"])
                rope_orig = int(g("ninfer_rope_original_context", 262144) or 262144)
                if rope_orig > 0:
                    args.extend(["--rope-scaling-original-context", str(rope_orig)])

        host_kv = int(g("ninfer_host_kv_mib", 0) or 0)
        if host_kv > 0:
            args.extend(["--host-kv-mib", str(host_kv)])

        # Archi state-slots (fork nicefox / co-l) : capacité de checkpoint KV.
        # 0 = défauts moteur (device-state=max-concurrency, host-state=8, host-kv=8 GiB).
        dev_slots = int(g("ninfer_device_state_slots", 0) or 0)
        if dev_slots > 0:
            args.extend(["--device-state-slots", str(dev_slots)])
        host_slots = int(g("ninfer_host_state_slots", 0) or 0)
        if host_slots > 0:
            args.extend(["--host-state-slots", str(host_slots)])

        # Parking / limites (fork nicefox / co-l, config prod multi-agents) :
        # 0 = défauts moteur (pending 16 / private 2×concurrency / shared max(conc,4)).
        max_pending = int(g("ninfer_max_pending_requests", 0) or 0)
        if max_pending > 0:
            args.extend(["--max-pending-requests", str(max_pending)])
        max_private = int(g("ninfer_max_private_continuations", 0) or 0)
        if max_private > 0:
            args.extend(["--max-private-continuations", str(max_private)])
        max_shared = int(g("ninfer_max_shared_prefixes", 0) or 0)
        if max_shared > 0:
            args.extend(["--max-shared-prefixes", str(max_shared)])

        # Délai d'admission (ms) avant 503 request_queue_timeout. Le défaut
        # moteur (30000) est trop court pour les gros prompts + évictions KV
        # host (21-53 s) → le client VS Code voit un 503 = "no stream response".
        pending_timeout = int(g("ninfer_pending_timeout_ms", 0) or 0)
        if pending_timeout > 0:
            args.extend(["--pending-timeout-ms", str(pending_timeout)])

        # Budget de réflexion par défaut + taille de chunk de préfill
        # (profil Swift 1.5 : 16384 / 4096 ; 0 = défauts moteur).
        thinking_budget = int(g("ninfer_default_thinking_budget", 0) or 0)
        if thinking_budget > 0:
            args.extend(["--default-thinking-budget", str(thinking_budget)])
        prefill_chunk = int(g("ninfer_prefill_chunk", 0) or 0)
        if prefill_chunk > 0:
            args.extend(["--prefill-chunk", str(prefill_chunk)])

        if g("ninfer_tolerant_tool_calls", False):
            # Infernix ≥ 2026-12-05 attend une valeur (le flag nu est refusé).
            args.extend(["--tolerant-tool-calls", "on"])

        default_max_tokens = int(g("ninfer_default_max_tokens", 0) or 0)
        if default_max_tokens > 0:
            args.extend(["--default-max-tokens", str(default_max_tokens)])

        if g("ninfer_preserve_thinking", False):
            args.append("--preserve-thinking")

        # Infernix (fork Wallawalla47) : confort agentique et cache de préfixe.
        # Ces flags n'existent pas dans ninfer-{5090,3090,nicefox} → réservés
        # aux moteurs Infernix.
        if self.is_infernix_engine(model_path):
            if g("ninfer_restore_tool_reasoning", False):
                # Renommé --restore-reasoning dans Infernix ≥ 2026-12-05.
                args.append("--restore-reasoning")

            end_mode = str(g("ninfer_end_in_thinking", "")).strip().lower()
            if end_mode in ("refuse", "allow"):
                args.extend(["--end-in-thinking", end_mode])

            prompt_mode = str(g("ninfer_claude_code_prompt", "")).strip().lower()
            if prompt_mode in ("as-sent", "local"):
                args.extend(["--claude-code-prompt", prompt_mode])

            # Qwen3.5 uniquement : Qwen3.8-Flash-Next (qwen4_exp) refuse une
            # valeur non nulle au démarrage.
            tool_hold = int(g("ninfer_cache_tool_hold_secs", 0) or 0)
            if tool_hold > 0:
                args.extend(["--cache-tool-hold-secs", str(min(3600, tool_hold))])

            next_turn = int(g("ninfer_cache_next_turn_ms", 0) or 0)
            if next_turn > 0:
                args.extend(["--cache-next-turn-ms", str(min(3600000, next_turn))])

            host_ctx = int(g("ninfer_host_context_mib", 0) or 0)
            if host_ctx > 0:
                args.extend(["--host-context-mib", str(host_ctx)])

            cache_file = str(g("ninfer_prefix_cache_file", "")).strip()
            if cache_file:
                args.extend(["--prefix-cache-file", str(Path(cache_file).expanduser())])
                save_mins = int(g("ninfer_prefix_cache_save_mins", 0) or 0)
                if save_mins > 0:
                    args.extend(["--prefix-cache-save-mins", str(save_mins)])

        # Arguments avancés (champ libre de la Config), passés tels quels
        # à ninfer-serve (ex. --default-max-tokens 512).
        extra = self.get_model_args(model_path)
        if extra:
            import shlex
            try:
                args.extend(shlex.split(extra))
            except ValueError as e:
                raise ValueError(
                    f"Malformed advanced arguments for model:\n{extra}\n\n"
                    f"Error: {e}\n\n"
                    "Check quotes in the 'Advanced arguments' field "
                    "(Configuration tab)."
                ) from e

        return args

    def build_lucebox_args(self, model_path: str, instance_id: str = "1") -> list:
        """Construit la liste d'arguments pour dflash_server (Lucebox)."""
        g = lambda k, d: self.get_model_setting(model_path, k, d)
        host = self.instance_value(instance_id, "host", "127.0.0.1")
        args = [
            str(model_path),
            "--host", host,
            "--port", str(self.instance_value(instance_id, "port", 1412)),
            "--max-ctx", str(g("context_size", 8192)),
            "--chunk", str(g("batch_size", 2048)),
        ]

        # Draft model (DSpark)
        draft = self.instance_value(instance_id, "last_draft_model", "")
        if draft:
            args.extend(["--draft", draft])

        # Device : dflash_server est HIP-only (iGPU Strix Halo). hip:0 explicite
        # pour ne pas laisser "auto" choisir le mauvais GPU (RTX 5090 présente).
        device = g("lucebox_device", "hip:0")
        args.extend(["--target-device", device])

        # DeepSeek4 options
        if g("ds4_fused_decode", True):
            args.append("--ds4-fused-decode")

        top_k = g("ds4_expert_top_k", 4)
        if top_k > 0:
            args.extend(["--ds4-expert-top-k", str(top_k)])

        # dense = prefill chunké (rapide) ; exact = token par token (lent sur
        # les longs prompts, ex. OpenWebUI avec outils). sparse = le plus rapide.
        prefill = g("ds4_prefill", "dense")
        if prefill != "exact":
            args.extend(["--ds4-prefill", prefill])

        if g("flash_attn", True):
            args.extend(["--fa-window", "0"])

        # dflash_server uses its own hardcoded template or --chat-template-file
        chat_template = g("chat_template", "")
        if chat_template:
            args.extend(["--chat-template-file", chat_template])

        # Model name : configurable, défaut = nom du fichier (tronqué)
        model_name = g("lucebox_model_name", "").strip() or Path(model_path).stem[:40]
        args.extend(["--model-name", model_name])

        # Arguments avancés (champ libre de la Config), passés tels quels à
        # dflash_server (ex. --no-mmap, requis pour un GGUF de ~92 Go sur
        # mémoire unifiée : le mmap MAP_POPULATE bloque le chargement).
        # Les tokens VAR=VALEUR sont des variables d'ENVIRONNEMENT : retirés
        # ici et réinjectés par _start_lucebox (sinon dflash_server les rejette).
        extra = self.get_model_args(model_path)
        if extra:
            try:
                _env_tokens, cli_tokens = split_env_tokens(extra)
                args.extend(cli_tokens)
            except ValueError as e:
                raise ValueError(
                    f"Malformed advanced arguments for model:\n{extra}\n\n"
                    f"Error: {e}\n\n"
                    "Check quotes in the 'Advanced arguments' field "
                    "(Configuration tab)."
                ) from e

        return args

    def extract_ds4_sidecars(self, model_path: str) -> list:
        """Matérialise les codebooks embarqués du GGUF DeepSeek V4 vers les
        fichiers sidecar externes attendus par dflash_server.

        Le GGUF MIX (Geometric-AI/Lucebox) stocke les codebooks des qtype 105/106
        en métadonnée GGUF (clés ``deepseek4.gumix.sidecar`` et
        ``deepseek4.p4mix.sidecar``, arrays uint8). La branche
        ``feat/qtype106-down-surface`` de dflash les lit depuis des fichiers
        externes ``<gguf>.gumix.bin`` / ``<gguf>.p4mix.bin``. On les matérialise
        une fois, idempotent (saute si déjà présents). Retourne les chemins créés.
        """
        import struct

        path = Path(model_path)
        targets = {
            "deepseek4.gumix.sidecar": Path(str(path) + ".gumix.bin"),
            "deepseek4.p4mix.sidecar": Path(str(path) + ".p4mix.bin"),
        }
        missing = {k: v for k, v in targets.items() if not v.exists()}
        if not missing:
            return []

        created = []
        try:
            with open(path, "rb") as f:
                if f.read(4) != b"GGUF":
                    return []
                f.read(4)  # version
                f.read(8)  # n_tensors
                nkv = struct.unpack("<Q", f.read(8))[0]

                def rd_str():
                    n = struct.unpack("<Q", f.read(8))[0]
                    return f.read(n).decode("utf-8", "replace")

                def skip(typ):
                    if typ in (0, 1, 7):
                        f.read(1)
                    elif typ in (2, 3):
                        f.read(2)
                    elif typ in (4, 5, 6):
                        f.read(4)
                    elif typ == 8:
                        n = struct.unpack("<Q", f.read(8))[0]
                        f.read(n)
                    elif typ == 9:
                        et = struct.unpack("<I", f.read(4))[0]
                        n = struct.unpack("<Q", f.read(8))[0]
                        for _ in range(n):
                            skip(et)
                    elif typ in (10, 11, 12):
                        f.read(8)

                for _ in range(nkv):
                    k = rd_str()
                    typ = struct.unpack("<I", f.read(4))[0]
                    if typ == 9 and k in missing:
                        et = struct.unpack("<I", f.read(4))[0]
                        n = struct.unpack("<Q", f.read(8))[0]
                        if et == 0:  # array uint8 = bytes bruts
                            data = f.read(n)
                            out = missing[k]
                            out.write_bytes(data)
                            created.append(str(out))
                        else:
                            for _ in range(n):
                                skip(et)
                    else:
                        skip(typ)
        except (OSError, struct.error, ValueError):
            pass
        return created

    def build_server_args(self, model_path: str, mtp_path: str = "", mmproj_path: str = "", instance_id: str = "1") -> list:
        """Construit la liste d'arguments pour llama-server.
        Utilise les paramètres spécifiques au modèle si disponibles, sinon les globaux.
        """
        g = lambda k, d: self.get_model_setting(model_path, k, d)

        # GPU/device : le choix explicite "device" prime sur le backend par défaut.
        # Support multi-GPU (eGPU + iGPU) : "devices" = liste séparée par des
        # virgules, ex. "ROCm0,Vulkan0" (carte rapide en premier). Un seul "device"
        # reste compatible avec l'ancien comportement.
        device = (g("device", "") or "").strip()
        devices_raw = (g("devices", "") or "").strip()
        if devices_raw:
            devices = [d.strip() for d in devices_raw.split(",") if d.strip()]
        elif device and device.lower() != "auto":
            devices = [device]
        else:
            # Device par défaut des nouveaux modèles :
            #   1. "backend" propre au modèle (profil explicite legacy)
            #   2. "default_device" global (ex. Vulkan1 = Strix : sur cette
            #      machine Vulkan0 = RTX 5090, réservée au moteur NInfer)
            #   3. "backend" global → "Vulkan0"
            ms = self.get_model_settings(model_path)
            if "backend" in ms:
                devices = [ms["backend"]]
            else:
                dd = self.default_device()
                devices = [dd] if dd else [g("backend", "Vulkan0")]
        dev_arg = devices[0]

        args = [
            "--model", model_path,
            "--host", self.instance_value(instance_id, "host", "127.0.0.1"),
            "--port", str(self.instance_value(instance_id, "port", 1412)),
            "--n-gpu-layers", str(g("gpu_layers", 999)),
            "--ctx-size", str(g("context_size", 32768)),
            "--parallel", str(g("parallel", 1)),
            "--batch-size", str(g("batch_size", 2048)),
            "--ubatch-size", str(g("ubatch_size", 1024)),
        ]
        # Un SEUL -dev avec des valeurs séparées par des virgules : répéter le
        # flag est déprécié (« argument '-dev' specified multiple times … only
        # last value will be used »), donc `-dev A -dev B` ne gardait que B et
        # le split retombait silencieusement sur un seul GPU.
        args.extend(["-dev", ",".join(devices)])

        # Répartition des couches entre plusieurs GPU (eGPU rapide + iGPU).
        # layer = chaque couche sur un seul GPU (pipeline) — le bon choix sur
        # eGPU/OCuLink. row = tensor parallelism (à éviter sur eGPU : trop de
        # transferts PCIe par couche).
        if len(devices) > 1:
            split_mode = (g("split_mode", "layer") or "").strip().lower()
            if split_mode and split_mode != "none":
                args.extend(["--split-mode", split_mode])
            ts = (g("tensor_split", "") or "").strip()
            if ts:
                args.extend(["--tensor-split", ts])
            args.extend(["--main-gpu", str(int(g("main_gpu", 0) or 0))])

        if g("flash_attn", True):
            args.append("--flash-attn")
            args.append("on")

        # Fix SWA cache invalidation (llama.cpp PR #13194)
        # --no-kv-unified : alternative légère, ne double PAS la VRAM
        # --swa-full      : garantit le fix mais DOUBLE la VRAM du cache SWA → crash si VRAM insuffisante
        if g("no_kv_unified", False):
            args.append("--no-kv-unified")

        args.extend(["--cache-type-k", g("cache_type_k", "q8_0")])
        args.extend(["--cache-type-v", g("cache_type_v", "q8_0")])

        # Vision model (mmproj)
        mmproj = mmproj_path or self.instance_value(instance_id, "last_mmproj_model", "")
        if mmproj:
            args.extend(["--mmproj", mmproj])

        # Chat template: explicit file overrides --jinja
        chat_template = self.instance_value(instance_id, "chat_template", "")
        if chat_template:
            args.extend(["--chat-template-file", chat_template])
        else:
            args.append("--jinja")

        rf = g("reasoning_format", "deepseek")
        if rf:
            args.extend(["--reasoning-format", rf])

        if self.instance_value(instance_id, "api_key_enabled", False):
            api_key = self.instance_value(instance_id, "api_key", "")
            if api_key:
                args.extend(["--api-key", api_key])

        # MTP / DFlash spéculatif
        if g("mtp_enabled", False):
            # Draft model: explicit draft > MTP companion > main model (self-speculative)
            draft_model = (self.instance_value(instance_id, "last_draft_model", "") or
                          mtp_path or
                          model_path)

            # Auto-détection DFlash : si le nom du draft contient "dflash", utiliser
            # --spec-type draft-dflash au lieu de draft-mtp.
            is_dflash = "dflash" in Path(draft_model).name.lower()

            if is_dflash:
                # --- DFlash speculative decoding ---
                # Flags spécifiques DFlash (compatibles Laguna, DeepSeek V4, etc.)
                # -md = modèle draft, -ngld = layers GPU du draft
                args.extend([
                    "--spec-type", "draft-dflash",
                    "-md", draft_model,
                    "-ngld", str(g("gpu_layers", 999)),
                    "--spec-draft-n-max", str(g("mtp_n_max", 4)),
                    "--spec-draft-p-min", str(g("mtp_p_min", 0.55)),
                ])
            else:
                # --- MTP standard ---
                # n-gram optionnel par-dessus le MTP : gros gain sur le code
                # (--spec-type draft-mtp,ngram-mod), quasi nul sur la prose.
                spec_type = "draft-mtp,ngram-mod" if g("mtp_ngram", False) else "draft-mtp"
                args.extend([
                    "--spec-type", spec_type,
                    "--spec-draft-model", draft_model,
                    "--spec-draft-device", dev_arg,
                    "--spec-draft-ngl", str(g("gpu_layers", 999)),
                    "--spec-draft-n-max", str(g("mtp_n_max", 4)),
                    "--spec-draft-p-min", str(g("mtp_p_min", 0.55)),
                    "--spec-draft-p-split", str(g("mtp_p_split", 0.10)),
                    # KV du draft = même type que le KV cible (choisi dans l'UI).
                    # Avant: forcé en f16 (2x la mémoire du q8_0).
                    "--spec-draft-type-k", g("cache_type_k", "q8_0"),
                    "--spec-draft-type-v", g("cache_type_v", "q8_0"),
                    "--spec-draft-backend-sampling",
                ])

        # Utiliser les arguments spécifiques au modèle si disponibles.
        # Les tokens VAR=VALEUR sont des variables d'ENVIRONNEMENT, pas des
        # arguments CLI : ils sont retirés ici et réinjectés par
        # build_server_env (sinon llama-server les rejette, ex.
        # "invalid argument: ROCBLAS_USE_HIPBLASLT=1").
        extra = self.get_model_args(model_path)
        if extra:
            try:
                _env_tokens, cli_tokens = split_env_tokens(extra)
                args.extend(cli_tokens)
            except ValueError as e:
                # Chaîne malformée (ex: guillemet non fermé) → message clair
                raise ValueError(
                    f"Malformed advanced arguments for model:\n{extra}\n\n"
                    f"Error: {e}\n\n"
                    "Check quotes in the 'Advanced arguments' field "
                    "(Configuration tab)."
                ) from e

        return args

    def build_server_env(self, server_bin, model_path: str = "") -> dict:
        """Construit l'environnement de llama-server selon les paramètres du modèle.
        Utilise les paramètres spécifiques au modèle si disponibles, sinon les globaux.
        """
        g = lambda k, d: self.get_model_setting(model_path, k, d) if model_path else self.get(k, d)
        env = os.environ.copy()
        if g("env_hsa_override_gfx", True):
            env["HSA_OVERRIDE_GFX_VERSION"] = "11.5.1"
        if g("env_unified_memory", True):
            env["GGML_HIP_ENABLE_UNIFIED_MEMORY"] = "1"
        if g("env_prepend_ld_library_path", True):
            bin_dir = str(Path(server_bin).resolve().parent)
            old = env.get("LD_LIBRARY_PATH")
            env["LD_LIBRARY_PATH"] = bin_dir + (os.pathsep + old if old else "")

        # Vulkan : lever la limite de taille d'un seul buffer (max_buffer_size).
        # Sans ça, le buffer de calcul d'un gros modèle à gros ubatch (ex. Step-3.7
        # 197B, b8192/u2048) dépasse la limite du driver → "Failed to allocate
        # pinned memory (... exceeds device buffer size limit)".
        # 64 Go : largement au-delà du buffer de calcul, mais < GTT (113 Go).
        # Configurable via vk_max_buffer_size (0 = désactivé, limite du driver).
        vk_max_buf = int(self.get("vk_max_buffer_size", 68719476736))
        if vk_max_buf > 0:
            env["GGML_VK_FORCE_MAX_BUFFER_SIZE"] = str(vk_max_buf)

        # Vision/multimodal : placer l'encodeur mmproj sur un device dédié
        # (ex. Vulkan0 = iGPU Strix) via MTMD_BACKEND_DEVICE (non documenté).
        # Par défaut l'encodeur va sur le 1er device GPU (souvent déjà plein).
        mmproj_dev = self.resolve_mmproj_device(model_path)
        if mmproj_dev:
            env["MTMD_BACKEND_DEVICE"] = mmproj_dev

        # Variables d'ENVIRONNEMENT déclarées dans les args avancés du modèle
        # (tokens VAR=VALEUR, ex. ROCBLAS_USE_HIPBLASLT=1) : retirées de la
        # ligne de commande par build_server_args, réinjectées ici. Elles
        # prennent la priorité sur les valeurs ci-dessus (déclaration
        # explicite de l'utilisateur).
        try:
            env_tokens, _ = split_env_tokens(
                self.get_model_args(model_path) if model_path
                else self.get("advanced_args", "")
            )
            for k, v in env_tokens.items():
                env[k] = v
        except ValueError:
            pass  # args malformés : déjà signalé par build_server_args

        return env

    def resolve_mmproj_device(self, model_path: str = "") -> str:
        """Device pour l'encodeur vision (mmproj).

        Priorité :
        1. ``mmproj_device`` explicite (par modèle, sinon global).
        2. En multi-GPU (``devices`` à plusieurs entrées), le DERNIER device
           (typiquement l'iGPU) — libère la carte principale.
        3. Sinon vide (= défaut llama.cpp : 1er device GPU).
        """
        g = lambda k, d: self.get_model_setting(model_path, k, d) if model_path else self.get(k, d)
        mmproj_dev = (g("mmproj_device", "") or "").strip()
        if mmproj_dev:
            return mmproj_dev
        devices_raw = (g("devices", "") or "").strip()
        if devices_raw:
            devs = [d.strip() for d in devices_raw.split(",") if d.strip()]
            if len(devs) > 1:
                return devs[-1]
        return ""

    # ------------------------------------------------------------------
    # Profils ROCmFPX
    # ------------------------------------------------------------------

    @property
    def rocmfpx_active_profile(self) -> str:
        return self.get("rocmfpx_active_profile", "charlie-main")

    @property
    def rocmfpx_profiles(self) -> dict:
        return self.get("rocmfpx_profiles", {})

    def get_rocmfpx_build_dirs(self) -> list[Path]:
        """Retourne tous les répertoires build/bin possibles (tous profils)."""
        from pathlib import Path
        paths = []
        profiles = self.rocmfpx_profiles
        profiles_base = Path.home() / "ROCmFPX-profiles"

        for pid, info in profiles.items():
            build_dir = info.get("build_dir", "build-strix-rocmfp4")
            # Nouveau chemin (multi-profils)
            p = profiles_base / pid / build_dir / "bin"
            if p.exists():
                paths.append(p)
            # Compatibilité legacy: ~/ROCMFPX/build-strix-rocmfp4/bin/
            if pid == "charlie-main":
                legacy = Path.home() / "ROCMFPX" / build_dir / "bin"
                if legacy.exists() and legacy not in paths:
                    paths.append(legacy)

        # Ajouter aussi le rocmfpx_path legacy si défini
        rocmfpx_path = self.get("rocmfpx_path", "")
        if rocmfpx_path:
            from pathlib import Path
            rp = Path(rocmfpx_path)
            candidates = [
                rp / "build-strix-rocmfp4" / "bin",
                rp / "build" / "bin",
            ]
            for c in candidates:
                if c.exists() and c not in paths:
                    paths.append(c)

        return paths
