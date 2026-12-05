#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Prépare Qwen3.8-Flash-Next sur la RTX 5090 via le moteur **Infernix** (fork de
NInfer) : une instance par variante du modèle.

    dense8  -> instance 3, port 1417, id API « qwen38-flash-next-dense8 »
    swift15 -> instance 4, port 1419, id API « qwen38-flash-next-dense8-swift »
               (Swift 1.5, le fine-tune d'UkisAI qui « pense en moins de
                tokens » ; artefacts 76,9 Go, même volume n-gram partagé)

Une seule des deux peut tourner à la fois : la 5090 (32 Go) n'héberge qu'un
cache d'experts. Les deux instances existent pour basculer d'un clic dans la
barre d'instances du manager.

À exécuter APRÈS avoir fermé le manager (l'app réécrit settings.json pendant
qu'elle tourne).

Usage :
    python3 scripts/prepare-infernix-5090.py                    # dense8 (défaut)
    python3 scripts/prepare-infernix-5090.py --variant swift15   # Swift 1.5
    python3 scripts/prepare-infernix-5090.py --variant swift15 --dry-run

Contexte (2026-10-13) — pourquoi Infernix et pas llama.cpp :
  Le split Vulkan 5090 + iGPU plafonne à ~490 tok/s de prefill (voir
  scripts/prepare-strix-5090-split.py) alors que la cible est 2-3k tok/s de
  prefill et 100-150 tok/s de decode. Infernix l'atteint, MESURÉ sur cette
  machine (lien OCuLink Gen4 x4, 7,2 GB/s sondés par le moteur) :

    prefill : 2,2k tok/s @16k · 3,84k @27k · 8,1k @63k
    decode  : 126-144 tok/s (MTP accepté 70-85 %)
    contexte: 262 144 natif (1M avec --rope-yarn-factor, non activé ici)

  Les experts routés (63 GiB) vivent dans la RAM du Strix Halo, la table
  n-gram de 52 Go est lue à la demande sur le NVMe, la 5090 garde le modèle
  dense + un cache d'experts chaud (22 GiB) : c'est ça, la « config mixte »
  qui tient les chiffres.

Ce que le script fait sur ~/.config/rocmfp4-manager/settings.json :
  1. Sauvegarde settings.json -> settings.json.bak-<timestamp>
  2. Instance 3 : port 1417, host 127.0.0.1, last_model = shard 1 de
     l'artefact .infernix (le moteur ouvre les 3 shards lui-même).
  3. Paramètres par modèle de l'artefact .infernix :
       ninfer_binary  = ~/Infernix/build/apps/infernix-serve (override du binaire)
       ninfer_variant = 5090
       ninfer_model_id= qwen38-flash-next-dense8
       context_size   = 262144
       ninfer_kv_dtype = int8, ninfer_kv_capacity = auto
       ninfer_max_concurrency = 1
       ninfer_spec = mtp, ninfer_draft_tokens = 4, ninfer_lm_head_draft = True
       ninfer_prefill_chunk = 4096
       ninfer_tolerant_tool_calls = True  (récupération des tool calls malformés)
       ninfer_restore_tool_reasoning = True  (voir « Mise à jour du 2026-11-05 »)
       ninfer_prefix_cache_file = ~/.cache/rocmfp4-manager/prefix-cache/<id>.bin
     Les clés propres aux forks NInfer (nicefox/gzenz) sont REMISES À ZÉRO :
     Infernix ne connaît ni --device-state-slots, ni --host-kv-mib (il utilise
     --host-context-mib), ni --rope-scaling-factor (il utilise
     --rope-yarn-factor), ni --max-pending-requests / --host-state-slots. Les
     laisser à 0 est ce qui rend la ligne de commande du manager valide pour
     Infernix. --pending-timeout-ms, lui, EXISTE dans Infernix : 120000 ms
     couvre les admissions de 21-53 s (gros prompts + évictions KV host) qui
     sinon ressortent en 503 request_queue_timeout côté client.
     ninfer_model_id est le point clé : le manager s'en sert à la fois pour
     --model-id ET comme nom de modèle envoyé par l'onglet Chat. Infernix
     VALIDE ce champ ("model not found" sinon), donc les deux doivent coïncider
     — ce que le manager fait déjà tout seul.
  4. Args avancés : --ngram-volume <volume 52 Go> --chat-template qwen3_8.jinja
     (le template embarqué dans l'artefact refuse un message système après le
     premier tour, ce que Claude Code et consorts envoient normalement).

Concurrence et contexte : MESURÉS (2026-10-14, 500 tokens par requête, prompt en
cache, KV int8, 5090 + lien OCuLink 7,2 GB/s) :

    config                              solo    2 req. en //   prefill 250k   decode @250k
    -------------------------------------------------------------------------------------
    conc 1, ctx 262 144 (avant)        156,7         —              —              —
    conc 2, ctx 262 144                155,8      242,2 (+55 %)   7,21k tok/s     65,4 t/s
    conc 2, ctx 524 288 + YaRN 2       158,4      222,0           7,34k tok/s     89,6 t/s
    -------------------------------------------------------------------------------------
  - concurrency 2 : coût solo ~0,6 %, mais +55 % de débit AGRÉGÉ dès deux requêtes
    simultanées (le cas des agents) ; le cache d'experts ne perd que 48 experts.
  - contexte doublé : AUCUN coût au démarrage (8 517 vs 8 541 experts, le KV ne
    grandit qu'à l'usage) et pas de perte en solo. En parallèle, −8 % d'agrégat
    (222 vs 242) car la capacité KV passe à 1M de tokens.
  - décodage profond : c'est le CONTEXTE, pas le doublage, qui coûte — le cache
    d'experts tombe à ~30-36 % de hits et chaque manque traverse le lien. Et à
    250k, le ctx 524 288 décode 89,6 t/s contre 65,4 avec ctx 262 144 (+37 %),
    à taux de hit comparable : la configuration d'attention (QSA/choix de blocs)
    s'adapte au contexte maximal déclaré. Mesure d'un seul passage, mais l'écart
    est large et reproductible sur deux configurations.
  - YaRN reste un choix de QUALITÉ : l'auteur prévient qu'il « change légèrement
    les contextes courts » (son test de rappel à 470k passe 3/3 avec facteur 2).
    Si la fidélité à contexte moyen compte, refaire un A/B sur une tâche connue.

Optimisations testées puis REJETÉES (A/B mesuré le 2026-10-14 : 3 passes de
500 tokens, prompt en cache, débit rapporté par le moteur) :

    int8, sans n-gram      161,9 / 162,4 tok/s   <-- RETENU
    int8 + --ngram-draft-tokens 7   158,7 / 159,0 tok/s   (-2 %)
    nvfp4 + --ngram-draft-tokens 7  151,4 / 152,7 tok/s   (-6 %)

  Le KV nvfp4 divise bien la mémoire du KV par ~1,8 (3,56 -> 2,03 GiB à 262k) mais
  n'ajoute que ~79 experts au cache (8 589 -> 8 668) : le coût de déquantification
  dépasse ce que rapporte la place gagnée. Le drafting n-gram, lui, accepte 49/77
  copies sur ce texte mais ajoute des rounds → léger coût net. Ne réessayer nvfp4
  que si la VRAM devient réellement contrainte, et le n-gram que sur un usage
  massivement répétitif (édition de code).

Variante Swift 1.5 vs Dense8 : MESURÉS le 2026-10-14 au même protocole que
ci-dessus mais en streaming (TTFT = préfill, débit décode mesuré hors préfill),
les DEUX serveurs lancés À CHAUD (expert-state restauré), prompts identiques :

    métrique                          Dense8                Swift 1.5
    -------------------------------------------------------------------
    décode solo (3 passes)            145,6 t/s             143,2 t/s
    décode // x2 (agrégat)            180,3 t/s             192,3 t/s
    préfill 16k / 63k / 250k          7,18 / 7,93 / 34,13 s 7,16 / 7,91 / 34,16 s
    décode @16k / @63k / @250k        82,1 / 109,1 / 107,7  78,7 / 108,1 / 100,4 t/s
    -------------------------------------------------------------------
  Les deux variantes sont ÉQUIVALENTES (±5 %, dans le bruit de mesure) : mêmes
  couches denses, même table n-gram partagée, et le calcul des experts routés
  n'est de toute façon pas le goulot d'étranglement — c'est leur FETCH sur le
  lien x4. Autrement dit, la variante à choisir se choisit sur le STYLE, pas
  sur la vitesse. L'auteur ne publie ni benchmark ni éval de qualité.

  PIÈGE — le démarrage à froid fausse tout : sans expert-state, la 1re passe
  décode ~100 t/s (contre 162-167 à chaud) et une variante froide paraît 20-25 %
  plus lente que l'autre (113 vs 146 t/s « solo ») sans que ce soit vrai : c'est
  uniquement le cache d'experts vide. Toujours comparer à chaud.

  FORME DU PRÉFILL — un prompt INÉDIT paie un plancher d'environ 7,2 à 8,4 s
  quel que soit son nombre de tokens (~15-30 % de hits seulement : les experts
  de ce prompt ne sont pas en cache et traversent le lien), puis le débit
  marginal vaut 6 700-7 600 tok/s. En pratique : ~7,5 s de TTFT pour 16k, ~34 s
  pour 250k — mais 0,1-0,2 s pour un prompt DÉJÀ VU (préfixe en cache). Le log
  du moteur le confirme : « expert cache 15.5% hit » sur le prompt 250k, alors
  qu'il rapporte 10-13k tok/s instantanés dans la même fenêtre.

Pourquoi ces valeurs :
  - int8 KV : recommandé, ET mesuré plus rapide que nvfp4 ici (voir le A/B
    ci-dessous).
  - --prefill-chunk 4096 : 1,4-1,6x sur les longs prompts pour 2-5 % de decode.
  - --spec mtp --draft-tokens 4 --lm-head-draft : 70-85 % d'acceptation ici.
  - max_concurrency 2 : débit maximal mono-requête quasi inchangé (-0,6 %) et
    +55 % de débit AGRÉGÉ dès deux requêtes simultanées (voir le banc ci-dessous).
  - context_size 524288 + --rope-yarn-factor 2 : 2x le contexte natif, sans coût
    au démarrage ; YaRN change légèrement les contextes courts (choix de qualité).

Réglages à ajuster :
  - Si le démarrage refuse d'allouer : baisser --expert-ram-mib (ou mettre
    --expert-ram-mib 49152 pour plafonner les experts en RAM) : le surplus
    passe alors en lecture disque (tier SSD, plus lent).
  - Contexte au-delà de 524288 : passer --rope-yarn-factor à 4 (max) et
    context_size à 1048576.

Mise à jour du moteur (2026-11-05, build 68cb6992) — nouveautés RETENUES :
  - --tolerant-tool-calls : récupère les appels complets mais mal formés
    (suffixe après l'appel, second appel cassé, tail coupé par le budget de
    sortie, ouvreur <=NAME> / <function:NAME>, paramètre sans mot-clé) au lieu
    de les rendre en texte. ACTIVÉ.
  - --restore-tool-reasoning : rend au message assistant d'un tool call la
    réflexion que le serveur a générée pour lui. Sans lui, l'historique rendu
    diffère des tokens générés et chaque tour re-préfille ce message ; avec lui
    le tour suivant repart du cache de préfixe. ACTIVÉ (profil agentique).
  - --prefix-cache-file / --prefix-cache-save-mins : sauve le tier Host du
    cache de préfixe à l'arrêt (et toutes les 30 min entre deux requêtes) puis
    le restaure au démarrage → premier tour à chaud après un redémarrage, au
    lieu du plancher de ~7-8 s sur un prompt inédit. ACTIVÉ.
  - --end-in-thinking refuse|allow : refuse (défaut moteur) interdit les
    tokens de fin de tour — et <tool_call> quand des outils sont déclarés —
    tant que la réflexion est ouverte, donc le modèle la ferme avant d'appeler.
    allow rend la distribution du modèle et rend utile la récupération des
    appels coincés dans une thinking non fermée. Laissé à refuse.
  - --host-context-mib : pool RAM pinnée du cache de préfixe (défaut moteur
    8192 ; snapshots de 116 Mo + blocs KV, pris sur la RAM des experts).
    Laissé à 0 = défaut moteur.
  - --claude-code-prompt local|as-sent : réécrit le prompt système de Claude
    Code pour un modèle local (API Anthropic Messages). Laissé à as-sent.
  NON applicables à Qwen3.8-Flash-Next : --cache-tool-hold-secs (les holds de
  tool calls n'existent que pour Qwen3.5 ; l'architecture qwen4_exp refuse une
  valeur non nulle au démarrage : ses endpoints sont publiés en asynchrone) et
  --cache-next-turn-ms (off par défaut chez elle : sa route par défaut reprend
  déjà 94 % des tours agentiques à la fin de la réponse). Avec 2 instances
  Flash-Next, ces deux champs doivent rester à 0.
  Le reste de la MAJ est dans le binaire, donc rien à passer : parsing
  Anthropic Messages / Claude Code (noms d'outils longs, choices forcées
  acceptées comme advisories, résultats multi-parties), FP4-Local jusqu'à 575
  colonnes, GEMV decode en programmatic dependents, swap adaptatif du cache
  d'experts à marge d'un route.
  --draft-tokens auto (largeur de vérification adaptative) reste disponible
  via la case « Draft tokens auto » de la Config ; on garde ici la valeur fixe
  4, mesurée à 70-85 % d'acceptation sur cette machine.

Revert : supprimer l'entrée instances["<id>"] et model_settings[<clé>] de
settings.json. Idempotent : relancer le script ne crée pas de doublons.
"""

from __future__ import annotations

import argparse
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.utils.config import Config  # noqa: E402

INFERNIX_HOME = Path.home() / "Infernix"
INFERNIX_BIN = INFERNIX_HOME / "build" / "apps" / "infernix-serve"
TEMPLATE = INFERNIX_HOME / "tools" / "chat_templates" / "qwen3_8.jinja"
MODELS_BASE = Path.home() / "models" / "infernix"

# Le volume n-gram de 52 Go n'existe QU'UNE FOIS : l'auteur le publie dans le
# dépôt NVIDIA-Dense8 et les conversions Swift / uncensored le réutilisent (leurs
# dépôts ne l'embarquent pas). On le partage donc entre variantes.
SHARED_NGRAM = MODELS_BASE / "qwen38-fn-dense8" / "Qwen3.8-Flash-Next-NVIDIA-NVFP4-Infernix.ngram"

INSTANCE_HOST = "127.0.0.1"

# Une variante = une instance (une seule peut tourner à la fois : la 5090 ne
# peut héberger qu'un cache d'experts) + son propre id public pour l'API.
VARIANTS = {
    "dense8": {
        "label": "Qwen3.8-Flash-Next NVIDIA NVFP4 Dense8 (référence)",
        "artifact_stem": "Qwen3.8-Flash-Next-NVIDIA-NVFP4-Dense8-Infernix",
        "dir": MODELS_BASE / "qwen38-fn-dense8",
        "instance": "3",
        "port": 1417,
        "instance_name": "Instance 3 (Infernix Dense8)",
        "model_id": "qwen38-flash-next-dense8",
    },
    "swift15": {
        "label": "Swift 1.5 Qwen3.8-Flash-Next NVFP4 Dense8 (pense moins)",
        "artifact_stem": "Swift-1.5-Qwen3.8-Flash-Next-NVFP4-Dense8-Infernix",
        "dir": MODELS_BASE / "swift15-fn-dense8",
        "instance": "4",
        "port": 1419,
        "instance_name": "Instance 4 (Infernix Swift 1.5)",
        "model_id": "qwen38-flash-next-dense8-swift",
    },
}

INFERNIX_SETTINGS = {
    "ninfer_binary": str(INFERNIX_BIN),
    "ninfer_variant": "5090",
    # ninfer_model_id est posé par variante (voir VARIANTS).
    "context_size": 524288,          # 2x le contexte natif : YaRN facteur 2 (args avancés)
    "ninfer_kv_dtype": "int8",
    "ninfer_kv_capacity": "auto",
    "ninfer_max_concurrency": 2,
    "ninfer_spec": "mtp",
    "ninfer_draft_tokens": 4,
    "ninfer_lm_head_draft": True,
    "ninfer_prefill_chunk": 4096,
    # Clés des forks NInfer (nicefox/gzenz) : sans objet pour Infernix → 0/False
    "ninfer_vision": True,
    "ninfer_host_kv_mib": 0,
    "ninfer_device_state_slots": 0,
    "ninfer_host_state_slots": 0,
    "ninfer_max_pending_requests": 0,
    "ninfer_max_private_continuations": 0,
    "ninfer_max_shared_prefixes": 0,
    "ninfer_pending_timeout_ms": 120000,
    "ninfer_rope_scaling_factor": 0.0,
    "ninfer_rope_original_context": 0,
    "ninfer_default_thinking_budget": 0,
    "ninfer_tolerant_tool_calls": True,
    "ninfer_preserve_thinking": False,
    "ninfer_default_max_tokens": 0,
    # Infernix >= 2026-11-05 (moteur agentique + cache de préfixe persistant)
    "ninfer_restore_tool_reasoning": True,   # --restore-tool-reasoning
    "ninfer_end_in_thinking": "refuse",      # --end-in-thinking (défaut moteur)
    "ninfer_claude_code_prompt": "as-sent",  # --claude-code-prompt (API Anthropic)
    "ninfer_cache_tool_hold_secs": 0,        # Qwen3.5 seulement : Flash-Next refuse
    "ninfer_cache_next_turn_ms": 0,          # 0 = off (défaut Infernix sur Flash-Next)
    "ninfer_host_context_mib": 0,            # 0 = défaut moteur (8192 MiB)
    "ninfer_prefix_cache_file": "",          # posé par variante (voir PREFIX_CACHE_DIR)
    "ninfer_prefix_cache_save_mins": 30,     # réécriture du fichier toutes les 30 min
}

# Cache de préfixe persistant : le tier Host (snapshots 116 Mo + blocs KV) est
# sauvé à l'arrêt et restauré au démarrage → premier tour à chaud après un
# redémarrage. Un fichier d'un autre artefact / format KV / build est ignoré.
PREFIX_CACHE_DIR = Path.home() / ".cache" / "rocmfp4-manager" / "prefix-cache"

def advanced_args() -> str:
    # --rope-yarn-factor 2 : obligatoire pour dépasser le contexte natif de
    # 262 144 (le moteur refuse --max-context > natif sans facteur YaRN).
    # NB : distinct de ninfer_rope_scaling_factor, qui produit le flag
    # --rope-scaling-factor des forks gzenz (inconnu d'Infernix) → laisser à 0.
    return f"--ngram-volume {SHARED_NGRAM} --chat-template {TEMPLATE} --rope-yarn-factor 2"


def _is_manager_cmd(cmd: str) -> bool:
    """Vrai si cette ligne de commande est une invocation réelle de l'app.

    Un simple « src/main.py » quelque part dans la ligne ne suffit pas : la
    commande shell qui nous a lancés peut le citer (un `pgrep -af src/main.py`,
    par exemple) et provoquer un faux positif qui bloque l'écriture. On exige
    donc un interpréteur python dont l'un des arguments SE TERMINE par le
    chemin du script.
    """
    try:
        tokens = shlex.split(cmd)
    except ValueError:
        tokens = cmd.split()
    if not tokens:
        return False
    return "python" in Path(tokens[0]).name and any(
        t.endswith("src/main.py") for t in tokens[1:]
    )


def _manager_running() -> bool:
    """Le manager réécrit settings.json : le détecter avant d'écrire."""
    try:
        out = subprocess.run(["pgrep", "-af", r"src/main\.py"],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    me, parent = str(os.getpid()), str(os.getppid())
    for line in out.splitlines():
        pid, _, cmd = line.partition(" ")
        if pid in (me, parent):
            continue
        if _is_manager_cmd(cmd):
            return True
    return False


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Infernix sur la RTX 5090 : profil par variante du modèle")
    ap.add_argument("--variant", choices=sorted(VARIANTS), default="dense8",
                    help="variante à configurer (défaut : dense8)")
    ap.add_argument("--dry-run", action="store_true", help="n'écrit rien, affiche les changements")
    args = ap.parse_args()

    var = VARIANTS[args.variant]
    artifact = var["dir"] / f"{var['artifact_stem']}-00001-of-00003.infernix"
    instance_id, port = var["instance"], var["port"]
    model_path = str(artifact)
    settings = dict(
        INFERNIX_SETTINGS,
        ninfer_model_id=var["model_id"],
        ninfer_prefix_cache_file=str(PREFIX_CACHE_DIR / f"{var['model_id']}.bin"),
    )

    cfg_path = Path.home() / ".config" / "rocmfp4-manager" / "settings.json"
    config = Config()

    print(f"Variante  : {args.variant} — {var['label']}")
    print(f"Config    : {cfg_path}")
    print(f"Binaire   : {INFERNIX_BIN}")
    print(f"Artefact  : {artifact.name}")
    print("Volume    : " + (f"{SHARED_NGRAM.name}  ({SHARED_NGRAM.stat().st_size / 1e9:.1f} GB)"
                           if SHARED_NGRAM.exists() else "MANQUANT"))
    print()

    for p, what in ((artifact, "artefact .infernix"), (SHARED_NGRAM, "volume n-gram"),
                    (INFERNIX_BIN, "binaire infernix-serve"), (TEMPLATE, "chat template")):
        if not p.exists():
            print(f"✗ {what} introuvable : {p}")
            return 1
        if not p.is_file():
            print(f"✗ {what} n'est pas un fichier : {p}")
            return 1

    if _manager_running():
        print("⚠  Le manager tourne : il réécrira settings.json. Ferme-le d'abord.")
        if not args.dry_run:
            return 1

    print(f"1) Instance {instance_id}")
    inst = config.get_instance(instance_id)
    print(f"  · port            {inst.get('port')!r} -> {port}")
    print(f"  · last_model      {Path(inst.get('last_model') or 'aucun').name!r} -> {artifact.name!r}")
    print(f"  · name            {inst.get('name')!r} -> {var['instance_name']}")
    for iid in config.instance_ids():
        if iid != instance_id and int(config.instance_value(iid, "port", 0)) == port:
            print(f"✗ le port {port} est déjà pris par l'instance {iid}")
            return 1

    print()
    print(f"2) Paramètres par modèle ({artifact.name})")
    for key, val in settings.items():
        print(f"  · {key:32s} {config.get_model_setting(model_path, key, None)!r} -> {val!r}")
    print(f"  · advanced_args{'':19s} -> {advanced_args()!r}")

    if args.dry_run:
        print("\n(dry-run : rien n'a été écrit)")
        return 0

    if cfg_path.exists():
        bak = cfg_path.with_suffix(f".json.bak-{time.strftime('%Y%m%d-%H%M%S')}")
        shutil.copy2(cfg_path, bak)
        print(f"\n  sauvegarde : {bak}")

    config.set_instance_value(instance_id, "name", var["instance_name"])
    config.set_instance_value(instance_id, "port", port)
    config.set_instance_value(instance_id, "host", INSTANCE_HOST)
    config.set_instance_value(instance_id, "api_mode", "chat_completions")
    config.set_instance_value(instance_id, "last_model", model_path)
    config.set_instance_value(instance_id, "last_mtp_model", "")
    config.set_instance_value(instance_id, "last_mmproj_model", "")
    config.set_instance_value(instance_id, "last_draft_model", "")
    config.set_model_settings(model_path, settings)
    config.set_model_args(model_path, advanced_args())
    config.save()

    # Vérification par le code du manager : la commande réellement lancée.
    c2 = Config()
    cmd = c2.build_ninfer_args(model_path, instance_id=instance_id)
    inferred_id = c2.get_model_setting(model_path, "ninfer_model_id", "")
    print(f"\n=== instance {instance_id} écrite ===")
    print(f"  port={c2.instance_value(instance_id, 'port')} "
          f"is_ninfer_model={c2.is_ninfer_model(model_path)} model_id={inferred_id!r}")
    print(f"  nom affiché dans l'UI : {c2.display_model_name(model_path)!r}")
    print("\n=== commande générée par le manager ===")
    print("  " + str(INFERNIX_BIN) + " " + " ".join(str(a) for a in cmd))
    print(f"\nRelance le manager → onglet Server → instance {instance_id} (port {port}) → Start.")
    print("Le champ « model » envoyé par l'onglet Chat sera "
          f"« {inferred_id} » (id servi par le moteur) : ils coïncident, donc pas de 400.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
