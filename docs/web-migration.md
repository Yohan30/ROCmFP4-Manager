# Migration de l'interface Qt vers une interface web

## Objectif

Piloter la machine **Beelink** depuis deux endroits avec **une seule UI** :

1. une **fenêtre native sur le Beelink** (pas de navigateur, pas de barre d'outils) ;
2. un **navigateur sur le réseau local** (poste principal, téléphone, tablette).

Contraintes actées :

- l'onglet **Chat est supprimé** ;
- la carte **API Key** de l'onglet Server est supprimée (les clés se gèrent dans l'onglet *API keys*, globales) ;
- le choix d'un fichier de modèle doit **toujours lister les fichiers du Beelink**, jamais ceux du poste client — c'est le serveur qui énumère, le navigateur ne fait qu'afficher.

## Architecture cible

```
                    ┌──────────────────────────── Beelink ────────────────────────────┐
   navigateur LAN   │  uvicorn (FastAPI)  ──►  src/core  ──►  moteurs (infernix-serve…)│
   ───────────────► │        │                     │                                   │
                    │        │                     └──► systemd --user / PID files      │
   fenêtre native   │   QWebEngineView ─────────┘                                     │
   (PySide6)  ─────► │   http://127.0.0.1:8760                                          │
                    └──────────────────────────────────────────────────────────────────┘
```

- **Un seul processus backend** : `uvicorn` sert l'API **et** le front statique, en service `systemd --user` — il survit à la fermeture du navigateur et continue de porter les moteurs.
- **La fenêtre native est un client** : un `QWebEngineView` qui pointe sur `http://127.0.0.1:8760`. Même code, même rendu, sans navigateur.
- **Aucune logique métier n'est réécrite** : `src/core` (4 408 lignes) et `src/utils` (2 227 lignes) n'importent pas PySide6. Le backend les consomme tels quels.

## Découpage

| Phase | Livrable | Critère de sortie |
|---|---|---|
| **0. Nettoyage** | onglet Chat retiré, carte API Key retirée du Server | l'app Qt démarre, moteur pilotable |
| **1. Socle backend** | `FastAPI` + endpoints statut/instances/start/stop + SSE logs + auth | `curl` démarre et arrête l'instance 5 sur le Beelink |
| **2. Onglet Server web** | page Server (cartes, statut, contrôles, logs live) | pilotage complet depuis le navigateur |
| **3. Sélecteur de fichiers serveur** | API `/api/fs/list` + composant de navigation | choisir `/home/Yohan/models/…` depuis un poste distant |
| **4. Models + Configuration** | listes de modèles, réglages par modèle, args avancés | parité fonctionnelle avec les onglets Qt |
| **5. Settings + API keys** | réglages globaux, clés nommées | parité |
| **6. Fenêtre native** | launcher `QWebEngineView` | fenêtre plein écran sur le Beelink, sans navigateur |
| **7. Service + LAN** | `systemd --user`, binding `0.0.0.0`, login, HTTPS | accès depuis un autre poste, protégé |
| **8. Bascule** | Qt retiré ou conservé comme client de secours | décision explicite |

## État d'avancement

| Phase | État |
|---|---|
| 0. Nettoyage | ✅ Chat retiré, carte API Key retirée du Server |
| 1. Socle backend | ✅ `src/web/app.py`, SSE, auth par session |
| 2. Onglet Server web | ✅ statut, endpoints, Start/Stop/Restart, logs live |
| 3. Sélecteur de fichiers serveur | ✅ `/api/fs/list`, dialogue de navigation |
| 4. Models + Configuration | ✅ liste des modèles, assignation, profil par modèle |
| 5. Settings + API keys | ✅ réglages globaux, clés nommées avec URL copiable |
| 6. Fenêtre native | ✅ `python -m src.web.desktop` (QWebEngineView, session locale auto) |
| 7. Service + LAN | ✅ `python -m src.web.service install`, login, cookie |
| 8. Bascule | ✅ le web est le manager de référence |
| 9. Chat agentique | ✅ onglet Chat, outils serveur/fichiers/shell |
| 10. Models HF + Bench | ✅ recherche/téléchargement Hub côté serveur, benchmarks HTTP |

### Onglet Chat (assistant agentique)

`/chat` discute avec le moteur de l'instance choisie et lui donne des **outils** :
le modèle peut inspecter et piloter le serveur, lire/écrire des fichiers et
lancer des commandes (compilation, git, tests). Chaque appel est affiché dans la
conversation (🔧 *outil(args)* puis son résultat tronqué).

| Outil | Rôle |
|---|---|
| `server_status` | instances, état, PID, port, modèle chargé |
| `server_action` | `start` / `stop` / `restart` d'une instance (mêmes chemins que l'UI) |
| `list_dir` | énumération d'un dossier **du serveur**, restreinte aux racines autorisées |
| `read_file` / `write_file` | lecture et écriture de fichiers dans ces racines |
| `run_command` | commande shell dans une racine autorisée (`cwd`, timeout 120 s) |

Garde-fous : chemins résolus puis vérifiés contre les racines autorisées
(`models_path`, dossier du projet, `~/models`) — tout `..`, chemin absolu
extérieur ou lien symbolique sortant est refusé ; les commandes destructrices
(`rm -rf /`, `mkfs`, `dd of=/dev/…`, `shutdown`, `reboot`…) sont refusées ;
sortie tronquée à 4 000 caractères ; 6 tours d'outils maximum. Le réglage global
**« Commandes depuis le chat »** (`chat_commands`, onglet Settings) coupe
`run_command` sans toucher au reste (lecture d'état et fichiers).

Le flux SSE du chat est **entièrement encodé en JSON** : un jeton peut commencer
par une espace (que le lecteur SSE retire) ou contenir un saut de ligne, et les
réponses accentuées arrivent en UTF-8 décodé explicitement (le `Content-Type`
du moteur n'annonce pas de charset).

### Onglet Models : HuggingFace côté serveur

Le bloc « Rechercher sur HuggingFace » interroge le Hub **depuis le serveur**
(`/api/hf/search`, cache 5 min — les HEAD de taille sont coûteux), affiche les
dépôts triés ROCmFP4 d'abord puis par téléchargements, et ouvre la liste des
GGUF d'un dépôt (double-clic ou bouton *Fichiers*). Les fichiers se sélectionnent
par clic, avec les raccourcis *Tout / Aucun / Recommandés* (ROCmFP4 et iMatrix,
hors MTP) et un sous-dossier cible (par défaut le nom du dépôt).

Le téléchargement est lancé côté serveur (`POST /api/downloads`) : les octets
vont directement dans `models_path`, jamais depuis le poste client. L'état des
tâches est suivi en SSE (`/api/downloads/stream`, instantané complet envoyé à
chaque changement) avec pause / reprise / annulation — la reprise continue le
`.part` existant. Les sous-dossiers du dépôt (`v2/modele.gguf`) sont conservés
dans la destination ; chaque segment est validé (pas de `..`, pas de chemin
absolu, pas de segment caché).

Le jeton HuggingFace (dépôts privés ou sous licence) se règle dans
**Settings → Modèles → Jeton HuggingFace** (masqué, laisser vide pour garder).

### Onglet Bench

Deux modes, **indépendants du moteur** (NInfer, Infernix, Halogen,
llama-server) puisqu'ils passent par l'API HTTP du port de l'instance :

| Mode | Mesures |
|---|---|
| **Latence & débit** | prompt de taille choisie (2 k → 128 k, ou valeur libre) × passes ; TTFT, jetons de prompt réels, préremplissage t/s, décodage t/s, durée ; barres comparatives + médianes |
| **Agents concurrents** | N agents en parallèle qui ajoutent chaque réponse à leur historique (le contexte KV grandit) ; barres de progression par agent, TTFT, débit, jetons, contexte atteint, débit agrégé, erreur trouvée ou non |

Chaque passe de la mesure rapide utilise un **prompt unique** (identifiant en
tête) : sans cela le cache de préfixe du moteur resservirait la passe précédente
et afficherait 300 k t/s au lieu des ~16 k t/s réels.

Les mesures utilisent `usage` (jetons réels) quand le moteur le publie : sinon
une estimation ~4 caractères/jeton. `stream_options` est renvoyé sans si le
moteur le refuse (HTTP 400). Une passe interrompue par **Stop** n'entre pas dans
les résultats (mesure partielle = médiane fausse). Export CSV dans les deux
modes.

### Accès réseau (Linux)

```bash
# 1) mot de passe (obligatoire dès que l'écoute n'est pas 127.0.0.1)
#    Settings → « Mot de passe web », ou directement dans settings.json

# 2) service sur toutes les interfaces
venv/bin/python -m src.web.service install --host 0.0.0.0 --port 8760

# 3) pare-feu : la zone FedoraWorkstation autorise déjà 1025-65535/tcp
sudo firewall-cmd --zone=FedoraWorkstation --query-port=8760/tcp

# 4) démarrage au boot même sans session ouverte
loginctl enable-linger "$USER"
```

Vérifications faites sur cette machine : `0.0.0.0:8760` en écoute, `200` sur
`/api/health` depuis l'IP LAN, `401` sur `/api/status` sans session, `303` vers
`/login`, session valide après redémarrage du service (cookie signé, sans état
serveur) et invalidée si le mot de passe change.

**Point d'attention** : l'interface web est protégée, mais les **ports des
moteurs** (1412-1415) restent ouverts sur le LAN. La clé nommée ne protège que
l'adaptateur (port + 1) ; pour fermer l'accès direct, activer `api_key` sur
l'instance (elle devient `--api-key` du moteur) ou passer l'écoute des moteurs
en `127.0.0.1` et ne laisser que l'adaptateur accessible.

### Lancer

```bash
venv/bin/python -m src.web                      # 127.0.0.1:8760
venv/bin/python -m src.web --host 0.0.0.0       # réseau (mot de passe requis)
venv/bin/python -m src.web.service install --host 0.0.0.0 --port 8760
venv/bin/python -m src.web.desktop              # fenêtre native, sans navigateur
venv/bin/python -m src.web.desktop --install    # lancement au login + entrée de menu
./start-web.sh                                  # lancement manuel (menu ou terminal)
```

Trois façons d'ouvrir la fenêtre : l'entrée **ROCmFP4 Manager** du menu
applications, `./start-web.sh`, ou `venv/bin/python -m src.web.desktop`.
Le lancement est protégé par un verrou (`$XDG_RUNTIME_DIR/rocmfp4-manager-window-<uid>.pid`,
périmé détecté via `/proc`) : une deuxième tentative affiche « déjà ouverte »
au lieu d'ouvrir un doublon.

### Fenêtre native au login

Le service tourne seul (`Linger=yes`) mais n'ouvre aucune fenêtre : c'est le
rôle de `--install`, qui écrit deux entrées pointant sur
`venv/bin/python -m src.web.desktop` :

* `~/.config/autostart/rocmfp4-manager.desktop` — ouverture au login (remplace
  l'ancienne entrée qui lançait le manager Qt `src/main.py`) ;
* `~/.local/share/applications/rocmfp4-manager.desktop` — entrée du menu.

La fenêtre **attend** le backend (`/api/health`, 45 s) et lance
`systemctl --user start rocmfp4-web` si besoin, puis pose elle-même un cookie
de session signé (`AuthManager.issue_token`) **uniquement sur la boucle
locale** : pas de mot de passe à ressaisir sur le serveur, alors qu'un
navigateur venu du réseau, lui, doit se connecter. Le jeton est signé avec le
mot de passe de la config et expire comme les autres sessions (12 h) ; la
fenêtre le repose à chaque démarrage. L'app Qt reste lançable à la main
(`venv/bin/python src/main.py`) comme client de secours, mais ne doit pas
tourner en même temps que le service.

### Tests

```bash
venv/bin/python -m pytest tests/ -q                 # 78 tests, sans GPU
INFERNIX_IT=1 venv/bin/python -m pytest tests/test_web_integration.py -v
```

Le test d'intégration démarre réellement l'instance 5, attend `/health`,
vérifie que le SSE émet des lignes, puis arrête le moteur.

Les onglets **Bench** et **ROCmFPX** sont volontairement en dernier : peu utilisés au quotidien et coûteux à porter (tests concurrents pour Bench).

## API prévue

| Méthode | Route | Rôle |
|---|---|---|
| `GET` | `/api/status` | version, instances, moteur actif, VRAM/RAM |
| `GET` | `/api/instances` | liste des instances (nom, port, autostart, modèle) |
| `POST` | `/api/instances/{id}/start` \| `/stop` \| `/restart` | pilotage |
| `GET` | `/api/instances/{id}/logs` (SSE) | flux de logs temps réel |
| `GET` | `/api/instances/{id}/events` (SSE) | statut, t/s, TTFT, capacité |
| `GET` | `/api/fs/list?path=` | **énumération côté serveur** (racine = `models_path`) |
| `GET`/`PUT` | `/api/settings` | config globale et par modèle |
| `GET`/`POST`/`DELETE` | `/api/keys` | clés API nommées |
| `GET` | `/api/health` | sonde non authentifiée |
| `POST` | `/api/instances/{id}/port` | port LAN d'une instance (doublons acceptés, `restart_required`) |
| `DELETE` | `/api/instances/{id}` | suppression **et renumérotation** 1..N |
| `POST` | `/api/chat` (SSE) | conversation + outils de l'onglet Chat |
| `GET` | `/api/hf/search?q=&limit=` | recherche Hub (cache 5 min) |
| `GET` | `/api/hf/files?repo=` | GGUF d'un dépôt avec leurs tailles |
| `POST` | `/api/downloads` | lance 1..N téléchargements (`repo`, `files`, `subdir`) |
| `GET` | `/api/downloads` \| `/stream` | état des tâches (SSE : instantané complet) |
| `POST` | `/api/downloads/{task}/pause` \| `/resume` \| `/cancel` | pilotage |
| `POST` | `/api/bench/quick` \| `/agents` | démarre un benchmark, renvoie l'id de tâche |
| `POST` | `/api/bench/{job}/stop` | interrompt une tâche |
| `GET` | `/api/bench/{job}/stream` | événements de la tâche (SSE) |

## Tests

Ces tests sont la condition de la bascule : sans eux, on ne remplace pas un outil qui pilote un GPU.

### 1. Unitaires (rapides, sans moteur)
- `tests/test_web_files.py` — `list_dir` : racine autorisée, `..` refusé (traversée), lien symbolique hors racine refusé, tri dossiers/fichiers, filtre d'extensions (`.gguf`, `.infernix`, `.ninfer`, `.hgn`).
- `tests/test_web_auth.py` — mot de passe requis si `0.0.0.0`, cookie de session, expiration, `/api/health` toujours libre.
- `tests/test_api_keys.py` — création, révocation, `authenticate()` refuse une clé désactivée.

### 2. Contrat d'API (TestClient, sans moteur)
- `tests/test_web_api.py` — chaque route répond avec le bon schéma ; erreurs 404/409 propres ; `start` sur un modèle absent renvoie un message lisible.

### 3. Intégration (vrai moteur, marqués `slow`)
- `tests/test_web_integration.py` — démarrage réel de l'instance 5 via l'API, attente de `/health`, vérification que le SSE émet au moins une ligne de log et un événement `started`, arrêt propre, port libéré, VRAM rendue.

### 4. Sécurité
- requête API sans session → 401 ;
- `/api/fs/list?path=/etc` → refusée ;
- `/api/fs/list?path=../../..` → refusée.

### 5. Parité fonctionnelle
Pour chaque onglet Qt conservé : un scénario « je fais X, j'attends Y », exécuté sur le web. Un onglet n'est déclaré migré que si son scénario passe.

### 6. Non-régression de l'app Qt
Tant que Qt coexiste : démarrage réel, et un changement fait dans un front doit apparaître dans l'autre (fusion 3 voies déjà en place).

## Risques et parades

| Risque | Parade |
|---|---|
| Deux fronts à maintenir | Qt reste client de secours tant que la parité n'est pas atteinte, puis retrait décidé en phase 8 |
| Exposer l'admin sur le LAN | login obligatoire dès que le binding n'est pas `127.0.0.1`, cookie `HttpOnly`/`SameSite`, HTTPS via Caddy |
| Navigateur fermé = moteurs arrêtés | backend en service, les moteurs sont ses enfants — indépendants du client |
| Logs volumineux en SSE | ring buffer borné par instance, reprise par `Last-Event-ID` |
| Moteur adopté = journal vide | un moteur lancé hors du manager n'a pas de pipe stdout : `_monitor_log_file()` suit son fichier de log (amorçage sur les 200 dernières lignes, puis lecture incrémentale) |
| Sélecteur de fichiers ambigu | une seule API serveur, le front n'accède jamais au disque du client |
| Régression silencieuse | tests 3 et 5 avant chaque bascule d'onglet |

## Bascule (phase 8, faite)

Le web est le **seul manager au démarrage** :

- `~/.config/autostart/rocmfp4-manager.desktop` porte `Hidden=true` — l'app Qt
  ne se relance plus au login. Le fichier reste en place : retirer la ligne
  `Hidden=true` la réactive.
- Le service `rocmfp4-web` est `enabled` + `Linger=yes` : il démarre au boot
  même sans session graphique.
- L'app Qt reste **utilisable manuellement** (`./venv/bin/python src/main.py`)
  comme client de secours, mais ne doit pas tourner en même temps que le
  service : deux managers adoptent les mêmes moteurs, un `Stop` dans l'un
  n'étant pas reflété dans l'autre.

## Décisions encore ouvertes

- **Stack du front** : `htmx` + Jinja (pas de build npm, CSS du mockup réutilisable) — recommandé pour démarrer.
- **Sort du Qt après bascule** : client de secours conservé, ou suppression.
