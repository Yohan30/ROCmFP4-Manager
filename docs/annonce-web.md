# ROCmFP4 Manager passe sur une interface web

**Décembre 2026** — le manager n'est plus une application Qt : c'est un service
web (FastAPI) qui pilote les moteurs, affiché dans une fenêtre native sur le
Beelink et accessible depuis n'importe quel poste du réseau local.

Rien n'a été réécrit côté métier : `src/core/` et `src/utils/` (≈ 6 600 lignes,
zéro import PySide6) sont réutilisés tels quels. Seule la couche d'affichage
change, ce qui a permis de tout porter sans régression de comportement.

---

## Ce qui change pour toi

| Avant | Maintenant |
|---|---|
| App Qt à lancer à la main, une seule fenêtre | Service `rocmfp4-web` au boot (`Linger=yes`) + fenêtre native au login |
| Utilisable seulement sur le Beelink | `http://<ip-du-beelink>:8760` depuis tout le réseau local |
| Config éditable seulement sur place | Tout est administrable à distance (instances, modèles, réglages, clés) |
| Sélecteur de fichiers = poste local | Sélecteur = **fichiers du serveur**, jamais ceux du client |

L'app Qt reste utilisable en secours (`venv/bin/python src/main.py`), mais ne
démarre plus automatiquement : deux managers adopteraient les mêmes moteurs sans
se synchroniser.

## Nouveautés fonctionnelles

**Server** — statut live (PID, modèle, débit, TTFT), Start/Stop/Restart,
**port LAN éditable par instance** (doublons autorisés, adaptateur sur port+1),
**suppression d'instance avec renumérotation automatique** 1..N, logs en flux
SSE redimensionnables, agrandissables et en plein écran.

**Models** — recherche HuggingFace et téléchargement **exécutés sur le serveur** :
les fichiers arrivent directement dans `models_path`, un navigateur distant ne
téléverse jamais un modèle. Sélection multi-fichiers, marqueurs de quantification
(ROCmFP4 / STRIX_LEAN / iMatrix / MTP), pause / reprise / annulation, sous-dossiers
des dépôts conservés (`v2/…`, `mmproj/…`), jeton HuggingFace pour les dépôts
sous licence.

**Bench** — deux modes, **indépendants du moteur** (API HTTP du port de
l'instance, donc compatibles Infernix, NInfer, Halogen et llama-server) :
latence/débit sur tailles de prompt choisies (TTFT, préremplissage, décodage,
barres comparatives, export CSV) et test d'agents concurrents qui remplit le KV
tour après tour (progression par agent, débit agrégé, taille KV lue dans le log).

**Chat** — assistant agentique : il peut consulter et piloter les instances,
lire/écrire des fichiers du serveur et lancer des commandes (compilation, git,
tests). Chaque appel d'outil est affiché. Garde-fous : chemins confinés aux
racines autorisées, commandes destructrices refusées, réglage global pour couper
l'exécution shell.

**Settings / API keys** — réglages globaux (mot de passe, écoute, chemins,
jeton HF), clés API nommées globales à tous les modèles avec URL copiable.

## Architecture

```
src/core/, src/utils/     logique métier, inchangée, sans Qt
src/web/app.py            routes FastAPI + pages
src/web/{engine,hf,bench,jobs,chat,files,auth,forms}.py
src/web/templates|static  front sans build (HTML + CSS + JS natif)
src/web/desktop.py        fenêtre native (QWebEngineView)
src/web/service.py        unité systemd --user
```

Flux temps réel en **SSE** (logs, téléchargements, benchmarks), sessions
**sans état** (cookie signé HMAC, survit aux redémarrages, invalidé par un
changement de mot de passe).

## Corrections notables apportées pendant la migration

- Trois instances adoptaient le même PID (adoption par port seul) → l'adoption
  matche désormais aussi le nom du modèle.
- Le merge de configuration **ressuscitait des instances supprimées** → sémantique
  de suppression explicite (`force_save`, `_removed_instances`).
- Un flux SSE synchrone bloquait l'arrêt du service (15,5 s + core dump) →
  générateur asynchrone (arrêt en 4,3 s, propre).
- `restart` d'une instance **arrêtait l'interface** : un moteur lancé par le
  manager vit dans son cgroup, et le code faisait `systemctl --user stop` sur
  l'unité du manager → arrêt par systemd réservé aux unités dont le moteur est
  le processus principal.
- Le chemin d'erreur du Bench n'affichait jamais son message (import manquant
  **et** slot non enregistré) et laissait l'onglet bloqué → signaux Qt.
- Fenêtre native : cookie de session perdu (profil WebEngine collecté) → session
  posée localement, sans mot de passe à ressaisir sur le serveur.
- Chat : requête sans champ `model` refusée par Infernix, et accents/jetons
  collés (décodage ISO-8859-1 du flux) → flux entièrement JSON + décodage UTF-8.

## Démarrage

```bash
# backend (déjà installé comme service utilisateur)
venv/bin/python -m src.web.service install --host 0.0.0.0 --port 8760

# fenêtre native au login + entrée de menu
venv/bin/python -m src.web.desktop --install

# ouverture manuelle
./start-web.sh
```

Mot de passe obligatoire dès que l'écoute n'est pas `127.0.0.1`
(Settings → Interface web).

## Validation

| Vérification | Résultat |
|---|---|
| `python -m compileall src/ scripts/` | OK |
| `pyflakes src/` | 0 problème |
| Suite rapide (`pytest tests/`, Qt hors écran) | **87 passed, 1 skipped** |
| Test d'intégration réel (`INFERNIX_IT=1`) | **1 passed** — arrêt, démarrage, `/health`, SSE logs, arrêt |
| Syntaxe JS (8 fichiers) | OK |
| Fenêtre Qt complète (7 onglets) reconstruite | OK |
| Raccourci de session (`desktop-file-validate`) | OK |

## Limitations connues

- Le mode `llama-bench` de l'ancien onglet Bench n'est pas porté : aucun moteur
  utilisé ici ne passe par ce binaire. Les deux modes web couvrent les mesures.
- Les onglets **ROCmFPX** (clone/compilation) et **LM Studio** restent dans l'app Qt.
- `src/core/responses_adapter.py` (2 100 lignes) n'a pas encore de test direct :
  c'est la prochaine dette à traiter, c'est la pièce qui casse le plus
  silencieusement (traduction SSE, `previous_response_id`, tool calls).
