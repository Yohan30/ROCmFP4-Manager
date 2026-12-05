"""Contrôle le cycle de vie du serveur llama-server."""

import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Optional, Callable

from src.core.api_keys import ApiKeyStore
from src.utils.config import Config, split_env_tokens
from src.utils.process_utils import ProcessManager
from src.core.responses_adapter import ResponsesAdapter

# Halogen (serve_api.py) déverse le log d'accès uvicorn de l'API
# (ex : INFO:     127.0.0.1:49960 - "GET /health HTTP/1.1" 200 OK) sur
# stdout. Ces pollings (health, /models) inondent l'affichage de logs du
# manager et font défiler les lignes utiles (vitesses decode, prefill).
# On les filtre de l'affichage UI uniquement ; le fichier de log garde
# tout pour le debug.
_UVICORN_ACCESS_RE = re.compile(
    r'^INFO:\s+\d+\.\d+\.\d+\.\d+:\d+ - "(?:GET|POST|PUT|DELETE|HEAD|OPTIONS|PATCH) '
)

# Vitesse decode Halogen : "serve_api: mtp 187 tok in 4.61s = 40.53 t/s | ..."
_HALOGEN_TPS_RE = re.compile(r'=\s*([0-9]+(?:\.[0-9]+)?)\s*t/s')

# Temps de prefill (prompt processing) Halogen : "... prompt 6604, prefill 12.85s"
_HALOGEN_PREFILL_RE = re.compile(r'prefill\s+([0-9]+(?:\.[0-9]+)?)\s*s')

# Statistiques Infernix : "req#3 done | ... TTFT 29.4 ms | total 1.0s | ... decode 521.6 tok/s"
_TOKEN_HINT_RE = re.compile(
    r'(?:tok/s|tokens/s|generation:)', re.IGNORECASE
)
_INFERNIX_DECODE_RE = re.compile(r'decode\s+([0-9]+(?:\.[0-9]+)?)\s*tok/s')
_INFERNIX_TTFT_RE = re.compile(r'TTFT\s+([0-9]+(?:\.[0-9]+)?)\s*ms')

# Lignes de log expliquant un échec de démarrage moteur (NInfer, Infernix,
# llama-server, Halogen) — remontées dans la popup d'autostart.
_FAILURE_LINE_RE = re.compile(
    r'\b(FATAL|ERROR|error|failed|failure|not fit|cannot|refus|infeasible)\b',
    re.IGNORECASE,
)


class ServerController:
    """Lance, arrête et surveille llama-server."""

    def __init__(self, config: Config, instance_id: str = "1"):
        self.config = config
        self.instance_id = instance_id
        self._proc = ProcessManager(
            pid_file=Path.home() / ".cache" / "rocmfp4-manager" / f"server-{instance_id}.pid"
        )
        self._listeners: list[Callable] = []
        self._log_buffer: list[str] = []
        self._monitor_thread: Optional[threading.Thread] = None
        self._running = False
        self._tokens_per_sec = 0.0
        self._last_prefill_s = 0.0
        self._model_name = ""
        self._is_ninfer = False
        self._halogen_container = ""
        self._start_time: Optional[float] = None
        self.last_error = ""

        # Port dédié de l'adaptateur Responses (proxy de compression images),
        # distinct du port du backend (celui utilisé par les clients).
        self._adapter_port = self._port + 1
        self._adapter: Optional[ResponsesAdapter] = None

        # Détecter un serveur déjà en cours au démarrage (par port d'instance)
        self._detect_existing_server()

    # ------------------------------------------------------------------
    # Accès à la configuration de cette instance
    # ------------------------------------------------------------------

    def _icfg(self, key: str, default=None):
        return self.config.instance_value(self.instance_id, key, default)

    @property
    def _port(self) -> int:
        return int(self._icfg("port", 1412 if self.instance_id == "1" else 1414))

    @property
    def _host(self) -> str:
        return self._icfg("host", "127.0.0.1")

    def _get_expected_binary_paths(self) -> list[Path]:
        """Retourne les chemins possibles du binaire (profil actif d'abord)."""
        paths = []

        # Depuis le PATH
        which = subprocess.run(["which", "llama-server"], capture_output=True, text=True)
        if which.returncode == 0:
            paths.append(Path(which.stdout.strip()).resolve())

        # Profil actif d'abord
        active_profile = self.active_profile
        active = self._find_in_profile(active_profile, "llama-server")
        if active:
            paths.append(active.resolve())

        # Puis autres profils
        profiles = self.config.get("rocmfpx_profiles", {})
        for pid in profiles:
            if pid == active_profile:
                continue
            p = self._find_in_profile(pid, "llama-server")
            if p:
                paths.append(p.resolve())

        # Legacy + relatif
        legacy = Path.home() / "ROCMFPX" / "build-strix-rocmfp4" / "bin" / "llama-server"
        if legacy.exists():
            paths.append(legacy.resolve())

        local = Path(__file__).parent.parent.parent / "build-strix-rocmfp4" / "bin" / "llama-server"
        if local.exists():
            paths.append(local.resolve())

        return paths

    def _detect_existing_server(self):
        """Cherche un processus llama-server / ninfer-serve déjà en cours et l'adopte.

        - llama-server : ne cible QUE les binaires compilés via ROCmFPX (vérifie
          le chemin du binaire dans /proc/PID/exe) pour éviter d'adopter un
          serveur externe.
        - ninfer-serve (NInfer) : reconnu par le nom du binaire + le port. Un
          process adopté n'est JAMAIS arrêté par le manager (ProcessManager
          ignore _adopted dans stop()), donc NInfer survit aux redémarrages du
          manager — indispensable car NInfer ne doit jamais être interrompu.
        """
        # Une instance Halogen tourne dans un conteneur podman : rien à adopter
        # ici. Sans ce garde-fou, comme toutes les instances partagent le même
        # port, la première créée adopterait le ninfer-serve/infernix-serve
        # d'une autre instance.
        model = self._icfg("last_model", "")
        if model and self.config.is_halogen_model(model):
            return

        expected_bins = self._get_expected_binary_paths()

        try:
            for entry in Path("/proc").iterdir():
                if not entry.name.isdigit():
                    continue
                try:
                    pid = int(entry.name)

                    # Lire le chemin réel de l'exécutable via /proc/PID/exe
                    exe_path = entry / "exe"
                    if not exe_path.exists():
                        continue
                    try:
                        real_exe = exe_path.resolve()
                    except OSError:
                        continue
                    exe_name = real_exe.name

                    if "llama-server" in exe_name:
                        # Uniquement les llama-server compilés via ROCmFPX
                        if not expected_bins or real_exe not in expected_bins:
                            continue
                        is_ninfer = False
                    elif exe_name in ("ninfer-serve", "infernix-serve"):
                        # NInfer / Infernix : on l'adopte (jamais arrêté par le manager)
                        is_ninfer = True
                    else:
                        continue

                    # Lire la ligne de commande. /proc/PID/cmdline sépare les
                    # arguments par des null bytes ; on les remplace par des
                    # espaces (et non .strip("\0")) sinon les regex --port /
                    # --model ne matchent plus et le filtre de port échoue.
                    cmdline_path = entry / "cmdline"
                    if not cmdline_path.exists():
                        continue
                    cmd = cmdline_path.read_text().replace("\0", " ").strip()

                    # Vérifier que le port correspond à celui de cette instance
                    port_match = re.search(r"--port\s+(\d+)", cmd)
                    if port_match and int(port_match.group(1)) != self._port:
                        continue

                    # Plusieurs instances partagent souvent le même port : sans
                    # comparer le modèle, elles adopteraient toutes le même
                    # processus (et l'UI afficherait trois moteurs « running »).
                    expected_model = self.config.instance_value(
                        self.instance_id, "last_model", "")
                    if not expected_model or Path(expected_model).name not in cmd:
                        # Une instance sans modèle sélectionné ne peut pas être
                        # propriétaire d'un moteur déjà lancé.
                        continue

                    # C'est notre serveur !
                    self._proc.adopt(pid)
                    self._running = True
                    self._start_time = time.time()
                    if is_ninfer:
                        # NInfer / Infernix : le 1er argument est le fichier .ninfer/.infernix
                        parts = cmd.split()
                        self._model_name = self.config.display_model_name(
                            parts[1] if len(parts) >= 2 else "") or "ninfer"
                        self._is_ninfer = True
                    else:
                        model_match = re.search(r"--model\s+(\S+)", cmd)
                        if model_match:
                            self._model_name = self.config.display_model_name(
                                model_match.group(1))

                    # Pas de pipe stdout pour un processus adopté : on suit
                    # son fichier de log pour alimenter l'onglet et le SSE.
                    log_dir = Path.home() / ".cache" / "rocmfp4-manager" / "logs"
                    log_name = (f"ninfer-{self.instance_id}.log" if self._is_ninfer
                                else f"llama-server-{self.instance_id}.log")
                    self._monitor_log_file(log_dir / log_name)

                    self._notify("started", {
                        "model": self._model_name,
                        "pid": pid,
                        "detected": True,
                    })
                    # Le proxy (compression vision) doit aussi être actif sur
                    # le port public, même pour un serveur adopté.
                    threading.Timer(2.0, self.start_adapter).start()
                    return
                except (OSError, ValueError):
                    continue
        except PermissionError:
            pass

    def renumber(self, instance_id: str):
        """Adopte un nouvel identifiant après renumérotation des instances."""
        self.instance_id = instance_id
        self._proc.set_pid_file(
            Path.home() / ".cache" / "rocmfp4-manager" / f"server-{instance_id}.pid")

    @property
    def is_running(self) -> bool:
        return self._proc.is_running

    @property
    def pid(self) -> Optional[int]:
        return self._proc.pid

    @property
    def log_buffer(self) -> list[str]:
        return self._log_buffer

    def last_failure_line(self) -> str:
        """Dernière ligne de log évoquant un échec de démarrage (ou "")."""
        for line in reversed(self._log_buffer):
            if _FAILURE_LINE_RE.search(line):
                return line.strip()[:400]
        return ""

    def report_autostart_failure(self, reason: str):
        """Trace un échec de démarrage automatique dans le log de l'instance."""
        self.last_error = reason
        self._log_buffer.append(f"⚠️ Autostart failed: {reason}")
        try:
            from src.core import applog
            applog.get().error("instance %s: autostart échoué — %s", self.instance_id, reason)
        except Exception:
            pass

    @property
    def tokens_per_sec(self) -> float:
        return self._tokens_per_sec

    @property
    def last_prefill_s(self) -> float:
        """Dernier temps de prefill (prompt processing) observé, en secondes."""
        return self._last_prefill_s

    @property
    def uptime_seconds(self) -> float:
        if self._start_time and self.is_running:
            return time.time() - self._start_time
        return 0.0

    @property
    def memory_mb(self) -> Optional[float]:
        return self._proc.get_memory_mb()

    @property
    def api_url(self) -> str:
        return f"http://{self._host}:{self._port}"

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

    @property
    def api_responses_url(self) -> str:
        """URL de l'endpoint Responses API (via l'adaptateur, ou natif NInfer)."""
        if self._is_ninfer:
            return f"{self.api_url}/v1/responses"
        return f"http://{self._host}:{self._adapter_port}/v1/responses"

    @property
    def api_model_name(self) -> str:
        """Nom de modèle public à envoyer dans les requêtes API.

        llama-server ignore le champ ``model`` (il accepte le nom de fichier),
        mais ninfer-serve et dflash_server valident l'id enregistré au lancement
        (--model-id / --model-name). On renvoie donc cet id public.
        """
        model_path = self._icfg("last_model", "")
        if self.config.is_ninfer_model(model_path):
            mid = str(self.config.get_model_setting(model_path, "ninfer_model_id", "")).strip()
            return mid or Path(model_path).name
        if self.config.is_lucebox_model(model_path):
            mid = str(self.config.get_model_setting(model_path, "lucebox_model_name", "")).strip()
            return mid or Path(model_path).stem[:40]
        return Path(model_path).name

    @property
    def adapter_running(self) -> bool:
        """Indique si l'adaptateur Responses est actif."""
        return self._adapter is not None and self._adapter.is_running

    @property
    def adapter_logs(self) -> list[str]:
        """Logs de l'adaptateur Responses."""
        if self._adapter:
            return self._adapter.logs
        return []

    @property
    def logs(self) -> list:
        """Copie des dernières lignes de log (lecture seule, pour l'API web)."""
        return list(self._log_buffer)

    def add_listener(self, callback: Callable):
        """Ajoute un callback appelé sur changement d'état ou nouveau log."""
        self._listeners.append(callback)

    def remove_listener(self, callback: Callable):
        """Retire un callback (fermeture d'un flux SSE par exemple)."""
        try:
            self._listeners.remove(callback)
        except ValueError:
            pass

    def _notify(self, event: str, data=None):
        for cb in self._listeners:
            try:
                cb(event, data)
            except Exception:
                pass

    def _find_llama_server(self) -> Optional[Path]:
        """Cherche le binaire llama-server : profil actif d'abord, puis fallback."""
        # Dans le PATH
        which = subprocess.run(["which", "llama-server"], capture_output=True, text=True)
        if which.returncode == 0:
            return Path(which.stdout.strip())

        # 1. Profil actif en priorité (spécifique au modèle si dispo)
        active_profile = self.active_profile
        active = self._find_in_profile(active_profile, "llama-server")
        if active:
            return active

        # 2. Fallback : tous les autres profils
        profiles = self.config.get("rocmfpx_profiles", {})
        for pid in profiles:
            if pid == active_profile:
                continue
            p = self._find_in_profile(pid, "llama-server")
            if p:
                return p

        # 3. Legacy ~/ROCMFPX
        legacy = Path.home() / "ROCMFPX" / "build-strix-rocmfp4" / "bin" / "llama-server"
        if legacy.exists():
            return legacy

        # 4. Relatif projet
        local = Path(__file__).parent.parent.parent / "build-strix-rocmfp4" / "bin" / "llama-server"
        if local.exists():
            return local

        return None

    def _find_in_profile(self, profile_id: str, binary: str) -> Optional[Path]:
        """Cherche un binaire dans le dossier build d'un profil donné."""
        profiles = self.config.get("rocmfpx_profiles", {})
        info = profiles.get(profile_id, {})
        build_dir = info.get("build_dir", "build-strix-rocmfp4")
        profiles_base = Path.home() / "ROCmFPX-profiles"
        candidate = profiles_base / profile_id / build_dir / "bin" / binary
        if candidate.exists():
            return candidate
        # Legacy
        if profile_id == "charlie-main":
            legacy = Path.home() / "ROCMFPX" / build_dir / "bin" / binary
            if legacy.exists():
                return legacy
        return None

    @property
    def active_profile(self) -> str:
        """Retourne le profil ROCmFPX actif, spécifique au modèle si dispo."""
        model_path = self._icfg("last_model", "")
        return self.config.get_model_setting(model_path, "rocmfpx_active_profile", "charlie-main")

    @property
    def active_profile_label(self) -> str:
        """Label lisible du profil actif (ou du moteur NInfer)."""
        model_path = self._icfg("last_model", "")
        if self.config.is_ninfer_model(model_path):
            return f"NInfer ({self.config.ninfer_variant_label(model_path)})"
        profiles = self.config.get("rocmfpx_profiles", {})
        pid = self.active_profile
        info = profiles.get(pid, {})
        return info.get("label", pid)

    def list_devices(self) -> list[tuple[str, str]]:
        """Retourne [(nom_device, description)] via llama-server --list-devices."""
        server_bin = self._find_llama_server()
        if not server_bin:
            return []
        try:
            out = subprocess.run(
                [str(server_bin), "--list-devices"],
                capture_output=True, text=True, timeout=10,
            ).stdout
        except (subprocess.SubprocessError, OSError):
            return []
        devices = []
        for line in out.splitlines():
            m = re.match(r"^\s*([A-Za-z]+\d+):\s*(.*)$", line)
            if m:
                devices.append((m.group(1), m.group(2).strip()))
        return devices

    def start(self, model_path: str, mtp_path: str = "", mmproj_path: str = "") -> bool:
        """Démarre le serveur avec le modèle donné."""
        if self.is_running:
            return False

        self._is_ninfer = False

        # NInfer (RTX 5090 / RTX 3090) : artefacts .ninfer
        if self.config.is_ninfer_model(model_path):
            return self._start_ninfer(model_path)

        # Lucebox / DeepSeek V4: détection automatique
        if self.config.is_lucebox_model(model_path):
            return self._start_lucebox(model_path)

        # Halogen (halogen-flash-server, conteneur) : checkpoints .hgn
        if self.config.is_halogen_model(model_path):
            return self._start_halogen(model_path)

        server_bin = self._find_llama_server()
        if not server_bin:
            raise FileNotFoundError(
                "llama-server introuvable. Avez-vous compilé ROCmFPX ?\n"
                "Utilisez l'onglet ROCmFPX ou compilez manuellement."
            )

        # Garde-fou mémoire (désactivable dans Settings)
        if self.config.get("memory_guard_enabled", True):
            threshold = int(self.config.get("memory_guard_mb", 4096))
            free = self.config.free_memory_mb()
            if free and free < threshold:
                self.last_error = (
                    f"Low free memory: {free} MB available (threshold {threshold} MB).\n"
                    "The instance was NOT started."
                )
                self._notify("memory_guard", {"free": free, "threshold": threshold})
                return False

        args = self.config.build_server_args(model_path, mtp_path, mmproj_path, instance_id=self.instance_id)
        full_args = [str(server_bin)] + args

        log_dir = Path.home() / ".cache" / "rocmfp4-manager" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / f"llama-server-{self.instance_id}.log"

        self._model_name = self.config.display_model_name(model_path)
        self._log_buffer = []

        env = self.config.build_server_env(server_bin, model_path)

        success = self._proc.start(full_args, log_path=log_file, env=env)
        if success:
            self._start_time = time.time()
            self._running = True
            self._start_monitoring(log_file)
            self.config.set_instance_value(self.instance_id, "active", True)
            self.config.save()
            self._notify("started", {"model": self._model_name, "pid": self.pid})

            # Démarrer l'adaptateur Responses API (toujours actif, coexiste avec Chat Completions)
            threading.Timer(2.0, self.start_adapter).start()

        return success

    def _start_monitoring(self, log_file: Path):
        """Souscrit au lecteur de pipe unique du ProcessManager et extrait
        les métriques (tokens/s) ligne par ligne.

        Ne lit plus directement le pipe stdout : un seul thread (celui du
        ProcessManager) consomme le pipe et distribue les lignes au fichier
        de log ET ici, ce qui évite la perte de logs et une détection de fin
        prématurée.
        """
        def on_line(raw_line: str):
            self._consume_line(raw_line)

        def on_exit():
            # Processus terminé
            if self._running:
                self._running = False
                self._stop_adapter()
                self.config.set_instance_value(self.instance_id, "active", False)
                self.config.save()
                self._notify("stopped", None)

        self._proc.add_line_listener(on_line)
        self._proc.set_exit_listener(on_exit)

    def _monitor_log_file(self, log_file: Path, seed_lines: int = 200):
        """Suit le fichier de log d'un moteur **adopté**.

        Un moteur lancé en dehors du manager n'a pas de pipe stdout à
        surveiller : sans ce suivi, l'instance affiche « running » mais son
        journal reste vide (et le flux SSE ne reçoit rien).
        """
        if getattr(self, "_tail_thread", None) and self._tail_thread.is_alive():
            return

        def tail():
            offset = 0
            try:
                with open(log_file, "rb") as handle:
                    handle.seek(0, os.SEEK_END)
                    size = handle.tell()
                    # On amorce avec la fin du fichier pour que l'onglet ne
                    # soit pas vide à l'ouverture.
                    start = max(0, size - 64_000)
                    handle.seek(start)
                    for raw in handle.read().decode("utf-8", "replace").splitlines()[-seed_lines:]:
                        self._consume_line(raw)
                    offset = size
            except OSError:
                offset = 0

            while self._running:
                try:
                    with open(log_file, "rb") as handle:
                        handle.seek(offset)
                        chunk = handle.read()
                        offset = handle.tell()
                    if chunk:
                        for raw in chunk.decode("utf-8", "replace").splitlines():
                            self._consume_line(raw)
                except OSError:
                    pass
                time.sleep(0.7)

        self._tail_thread = threading.Thread(target=tail, daemon=True,
                                             name=f"logtail-{self.instance_id}")
        self._tail_thread.start()

    def _consume_line(self, raw_line: str):
        """Traite une ligne de log : métriques puis notification aux abonnés."""
        line = raw_line.strip()
        if not line:
            return
        # Le log d'accès uvicorn (Halogen) est du spam : pollings
        # /health, /models qui noient les lignes vitesses dans
        # l'affichage UI. On le laisse dans le FICHIER de log (le
        # ProcessManager y écrit avant de distribuer) mais on ne
        # l'affiche pas dans l'onglet Serveur.
        if _UVICORN_ACCESS_RE.match(line):
            return
        self._log_buffer.append(line)
        # Statistiques Infernix (Flash Next / Qwen4) : decode explicite +
        # TTFT (le "prefill" y est exprimé en tok/s, pas en secondes).
        inf = _INFERNIX_DECODE_RE.search(line)
        if inf:
            try:
                self._tokens_per_sec = float(inf.group(1))
            except ValueError:
                pass
            tm = _INFERNIX_TTFT_RE.search(line)
            if tm:
                try:
                    self._last_prefill_s = float(tm.group(1)) / 1000.0
                except ValueError:
                    pass
            self._notify("log", line)
            return
        # Extraire tokens/s
        m = _HALOGEN_TPS_RE.search(line)
        if m:
            # Ligne Halogen "… = 40.53 t/s | …" : valeur explicite.
            try:
                self._tokens_per_sec = float(m.group(1))
            except ValueError:
                pass
            pm = _HALOGEN_PREFILL_RE.search(line)
            if pm:
                try:
                    self._last_prefill_s = float(pm.group(1))
                except ValueError:
                    pass
        elif _TOKEN_HINT_RE.search(line):
            for word in line.split():
                try:
                    val = float(word.replace(",", "."))
                    if 0 < val < 1000:
                        self._tokens_per_sec = val
                except ValueError:
                    pass
        self._notify("log", line)

    def stop(self, stop_adopted: bool = True):
        """Arrête le serveur et l'adaptateur Responses.

        ``stop_adopted=False`` (fermeture du manager, suppression d'instance)
        laisse tourner un moteur adopté : un clic « Stop » explicite, lui,
        arrête réellement le processus, y compris via systemd.
        """
        self._running = False
        if self._halogen_container:
            self._stop_halogen()
        self._stop_adapter()
        self._proc.stop(stop_adopted=stop_adopted)
        self.config.set_instance_value(self.instance_id, "active", False)
        self.config.save()
        self._notify("stopped", None)

    def restart(self, model_path: str = "", mtp_path: str = "", mmproj_path: str = ""):
        """Redémarre le serveur."""
        self.stop()
        time.sleep(1)
        if model_path:
            self.start(model_path, mtp_path, mmproj_path)

    def get_uptime_str(self) -> str:
        """Retourne l'uptime formaté."""
        secs = self.uptime_seconds
        h, r = divmod(int(secs), 3600)
        m, s = divmod(r, 60)
        if h > 0:
            return f"{h}h {m}m"
        return f"{m}m {s}s"

    # ------------------------------------------------------------------
    # NInfer (RTX 5090 / sm_120a, RTX 3090 / sm_86)
    # ------------------------------------------------------------------

    def _find_ninfer_serve(self, model_path: str = "") -> Optional[Path]:
        """Cherche le binaire ninfer-serve (moteur CUDA NInfer 5090/3090).

        Priorité : override ``ninfer_binary`` du modèle (fork gzenz par ex.),
        puis le binaire de la variante ~/ninfer-<variant>, puis le PATH.
        """
        override = self.config.ninfer_binary_path(model_path)
        if override and override.exists():
            return override
        p = self.config.ninfer_binary_home(model_path) / "build" / "apps" / "ninfer-serve"
        if p.exists():
            return p
        which = subprocess.run(["which", "ninfer-serve"], capture_output=True, text=True)
        if which.returncode == 0:
            return Path(which.stdout.strip())
        return None

    def _start_ninfer(self, model_path: str) -> bool:
        """Démarre ninfer-serve pour un artefact .ninfer (RTX 5090 ou 3090)."""
        server_bin = self._find_ninfer_serve(model_path)
        if not server_bin:
            variant = self.config.ninfer_variant(model_path)
            if variant == "3090":
                repo = "https://github.com/Don-Chad/ninfer-3090.git"
                branch = "master"
            elif variant == "nicefox":
                repo = "https://github.com/co-l/ninfer.git"
                branch = "main"
            else:
                repo = "https://github.com/sergiuszm/ninfer-5090.git"
                branch = "nuntius-serve"
            hint = (
                f"git clone --branch {branch} {repo} ~/ninfer-{variant}\n"
                f"cmake -S ~/ninfer-{variant} -B ~/ninfer-{variant}/build -G Ninja "
                f"-DCMAKE_BUILD_TYPE=Release -DCMAKE_CUDA_ARCHITECTURES=120a\n"
                f"cmake --build ~/ninfer-{variant}/build -j"
            )
            raise FileNotFoundError(
                f"ninfer-serve ({self.config.ninfer_variant_label(model_path)}) introuvable. "
                f"Compilez NInfer :\n{hint}\n"
                f"(forks : gzenz nvfp4/yarn → ~/ninfer-gzenz, nicefox → ~/ninfer-nicefox)"
            )

        args = self.config.build_ninfer_args(model_path, instance_id=self.instance_id)
        full_args = [str(server_bin)] + args

        log_dir = Path.home() / ".cache" / "rocmfp4-manager" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / f"ninfer-{self.instance_id}.log"

        self._model_name = self.config.display_model_name(model_path)
        self._log_buffer = []
        self._is_ninfer = True

        env = os.environ.copy()
        # NInfer charge les bibliothèques CUDA depuis /usr/local/cuda/lib64
        cuda_lib = "/usr/local/cuda/lib64"
        old = env.get("LD_LIBRARY_PATH")
        env["LD_LIBRARY_PATH"] = cuda_lib + (os.pathsep + old if old else "")

        success = self._proc.start(full_args, log_path=log_file, env=env)
        if success:
            self._start_time = time.time()
            self._running = True
            self._start_monitoring(log_file)
            self.config.set_instance_value(self.instance_id, "active", True)
            self.config.save()
            self._notify("started", {"model": self._model_name, "pid": self.pid})
            # Adaptateur (proxy, compression d'images) sur port+1, en plus de
            # l'API native de ninfer (port de l'instance).
            threading.Timer(2.0, self.start_adapter).start()
        return success

    # ------------------------------------------------------------------
    # Lucebox / dflash_server (DeepSeek V4)
    # ------------------------------------------------------------------

    def _find_dflash_server(self) -> Optional[Path]:
        """Cherche le binaire dflash_server."""
        paths = [
            Path.home() / "ROCmFPX-profiles" / "dflash-ds4" / "server" / "build" / "dflash_server",
            Path.home() / "lucebox" / "server" / "build-hip" / "dflash_server",
        ]
        for p in paths:
            if p.exists():
                return p
        # Dans le PATH
        which = subprocess.run(["which", "dflash_server"], capture_output=True, text=True)
        if which.returncode == 0:
            return Path(which.stdout.strip())
        return None

    def _start_lucebox(self, model_path: str) -> bool:
        """Démarre dflash_server pour DeepSeek V4."""
        server_bin = self._find_dflash_server()
        if not server_bin:
            raise FileNotFoundError(
                "dflash_server introuvable. Installez Lucebox :\n"
                "git clone https://github.com/Luce-Org/lucebox.git ~/lucebox"
            )

        # Matérialiser les sidecars codebooks embarqués si besoin (GGUF v3 MIX)
        created = self.config.extract_ds4_sidecars(model_path)
        if created:
            msg = "Sidecars codebooks extraits: " + ", ".join(created)
            self._log_buffer.append(msg)
            self._notify("log", msg)

        args = self.config.build_lucebox_args(model_path, instance_id=self.instance_id)
        full_args = [str(server_bin)] + args

        log_dir = Path.home() / ".cache" / "rocmfp4-manager" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / f"llama-server-{self.instance_id}.log"

        self._model_name = self.config.display_model_name(model_path)
        self._log_buffer = []

        env = os.environ.copy()
        g = lambda k, d: self.config.get_model_setting(model_path, k, d)
        if g("env_hsa_override_gfx", True):
            env["HSA_OVERRIDE_GFX_VERSION"] = "11.5.1"
        if g("env_unified_memory", True):
            env["GGML_HIP_ENABLE_UNIFIED_MEMORY"] = "1"
        # Lucebox DSpark env vars
        env["DFLASH_DS4_SPEC"] = "1"
        env["DFLASH_DS4_FUSED_VERIFY"] = "1"
        env["DFLASH_DS4_SPEC_Q"] = str(self.config.get("ds4_spec_q", 4))
        env["LUCE_MMVQ_MAX_NCOLS"] = "4"

        # Variables d'ENVIRONNEMENT déclarées dans les args avancés du modèle
        # (tokens VAR=VALEUR, ex. HSA_ENABLE_SDMA=0) : retirées de la ligne de
        # commande par build_lucebox_args, réinjectées ici.
        try:
            adv_env, _ = split_env_tokens(self.config.get_model_args(model_path))
        except ValueError:
            adv_env = {}
        env.update(adv_env)

        draft = self._icfg("last_draft_model", "")
        if draft:
            env["DFLASH_DS4_DRAFT"] = draft

        success = self._proc.start(full_args, log_path=log_file, env=env)
        if success:
            self._start_time = time.time()
            self._running = True
            self._start_monitoring(log_file)
            self.config.set_instance_value(self.instance_id, "active", True)
            self.config.save()
            self._notify("started", {"model": self._model_name, "pid": self.pid})

            # Démarrer l'adaptateur Responses API pour Lucebox aussi
            threading.Timer(2.0, self.start_adapter).start()

        return success

    # ------------------------------------------------------------------
    # Halogen (halogen-flash-server, conteneur peonist-ai)
    # ------------------------------------------------------------------

    def _start_halogen(self, model_path: str) -> bool:
        """Démarre le conteneur halogen-flash-server pour un checkpoint .hgn.

        Le conteneur sert nativement /v1/chat/completions ET /v1/responses sur
        le port de l'instance (pas d'adaptateur). La config est passée par
        variables HALOGEN_* (ctx 64k, pool 64k = 1 conversation, validé sur
        la machine). La RAM est partagée avec NInfer (host-KV) et les autres
        modèles : le pool est volontairement restreint.
        """
        import shutil
        if shutil.which("podman") is None:
            raise FileNotFoundError(
                "podman introuvable. Halogen nécessite podman pour lancer le "
                "conteneur ghcr.io/peonist-ai/halogen-flash-server."
            )

        ckpt = self.config.halogen_model_path(model_path) or model_path
        env = self.config.halogen_env(ckpt, self.instance_id)
        port = int(self._port)
        container = f"halogen-{self.instance_id}"
        # Image (défaut Halogen, surchargeable par modèle via halogen_image)
        model_image = str(self.config.get_model_setting(ckpt, "halogen_image", "")).strip() \
            or self.config.HALOGEN_DEFAULT_IMAGE

        log_dir = Path.home() / ".cache" / "rocmfp4-manager" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_file = log_dir / f"halogen-{self.instance_id}.log"

        subprocess.run(["podman", "rm", "-f", container],
                       capture_output=True, text=True)  # ignore si absent

        # Foreground (PAS -d) : le client podman reste en vie et transmet la
        # sortie du conteneur sur le PIPE, que le ProcessManager lit et redirige
        # vers log_file. Avec -d, podman sortirait immédiatement et le ProcessManager
        # déclarerait le serveur arrêté.
        cmd = [
            "podman", "run", "--name", container,
            # Réseau host : le serveur du conteneur écoute 0.0.0.0:<port instance>
            # directement sur la machine (pas de port mapping, pas de NAT).
            # Indispensable : sans ça, rien n'écoute sur le port côté hôte et
            # le chat interne / les clients locaux reçoivent « connection refused ».
            "--network", "host",
            "--device", "/dev/kfd", "--device", "/dev/dri",
            "--group-add", "keep-groups",
            "--security-opt", "seccomp=unconfined",
            "--ipc", "host", "--ulimit", "memlock=-1:-1",
        ]
        for k, v in env.items():
            cmd.extend(["-e", f"{k}={v}"])
        ckpt_dir = str(Path(ckpt).parent if Path(ckpt).is_file() else ckpt)
        cmd.extend(["-v", f"{ckpt_dir}:/models:ro", model_image])

        self._model_name = self.config.display_model_name(ckpt)
        self._log_buffer = []
        self._is_ninfer = True  # /v1/responses natif → pas d'adaptateur
        self._halogen_container = container

        # crun (podman rootless) gère les cgroups via systemd --user (D-Bus).
        # Quand l'app tourne dans une session au bus temporaire (VS Code,
        # /tmp/dbus-*), l'appel org.freedesktop.systemd1 échoue :
        # « OCI runtime error: crun: sd-bus call ... Input/output error ».
        # On pointe le bus systemd user réel (/run/user/UID/bus) pour le
        # processus podman, et on passe le cgroup manager en repli cgroupfs
        # si le bus reste indisponible.
        proc_env = os.environ.copy()
        real_bus = Path(f"/run/user/{os.getuid()}/bus")
        if real_bus.exists():
            proc_env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={real_bus}"
        else:
            # Pas de bus systemd user → gestion des cgroups sans systemd.
            cmd.extend(["--cgroup-manager", "cgroupfs"])
        success = self._proc.start(cmd, log_path=log_file, env=proc_env)
        if success:
            self._start_time = time.time()
            self._running = True
            self._start_monitoring(log_file)
            self.config.set_instance_value(self.instance_id, "active", True)
            self.config.save()
            self._notify("started", {"model": self._model_name, "pid": self.pid})
            # Vérifier la santé (le modèle met des minutes à charger)
            threading.Timer(3.0, self._halogen_health_check, args=(port,)).start()
        return success

    def _halogen_health_check(self, port: int, max_wait_s: int = 1800):
        """Attend que le conteneur Halogen réponde sur /health.

        Le chargement des poids (≈68 Go) prend plusieurs minutes ; on poll
        /health en parallèle sans bloquer l'UI.
        """
        import http.client
        deadline = time.time() + max_wait_s
        while time.time() < deadline:
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                conn.request("GET", "/health")
                resp = conn.getresponse()
                conn.close()
                if resp.status == 200:
                    self._notify("halogen_ready", {"port": port})
                    return
            except (OSError, http.client.HTTPException):
                pass
            time.sleep(3)
        self._notify("log", "[halogen] santé non confirmée (timeout), voir logs")

    def _stop_halogen(self):
        """Arrête le conteneur Halogen de cette instance."""
        if not self._halogen_container:
            return
        container = self._halogen_container
        self._halogen_container = ""
        subprocess.run(["podman", "stop", "-t", "15", container],
                       capture_output=True, text=True)
        subprocess.run(["podman", "rm", "-f", container],
                       capture_output=True, text=True)

    # ------------------------------------------------------------------
    # Adaptateur Responses API
    # ------------------------------------------------------------------

    def start_adapter(self):
        """Démarre l'adaptateur Responses API (proxy vers Chat Completions)."""
        # Toujours tuer l'ancien adaptateur d'abord (évite les zombies)
        self._stop_adapter()

        api_key = self._icfg("api_key", "") if self._icfg("api_key_enabled", False) else ""
        host = self._host
        # L'adaptateur (proxy, compression d'images) écoute sur port+1 et
        # relaie vers le backend (port de l'instance, utilisé par les clients).
        self._adapter = ResponsesAdapter(
            chat_url=f"http://{self._host}:{self._port}/v1/chat/completions",
            api_key=api_key,
            port=self._adapter_port,
            host=host,
            template_path=self._icfg("chat_template", ""),
            bailing_format=self.config.get("bailing_format", False),
            loaded_model=self._model_name,
            model_alias=self.api_model_name,
            vision_image_max_side=int(self.config.get("vision_image_max_side", 1024)),
            vision_image_quality=int(self.config.get("vision_image_quality", 85)),
            api_keys=ApiKeyStore(self.config),
        )
        self._adapter.start()
        self._notify("adapter_started", {"port": self._adapter_port})

    def _stop_adapter(self):
        """Arrête l'adaptateur Responses API."""
        if self._adapter and self._adapter.is_running:
            self._adapter.stop()
            self._adapter = None
            self._notify("adapter_stopped", None)
