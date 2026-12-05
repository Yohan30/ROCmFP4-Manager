"""Utilitaires de gestion des processus."""

import os
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Optional

# Fichier PID partagé (fallback si aucun pid_file n'est fourni)
PID_FILE = Path.home() / ".cache" / "rocmfp4-manager" / "server.pid"


def pid_alive(pid: int) -> bool:
    """True si le PID existe encore et n'est pas un zombie.

    Un zombie répond encore à ``kill(pid, 0)`` alors qu'il a libéré ses
    ressources (dont la VRAM) : on lit l'état dans /proc/PID/stat pour ne pas
    attendre indéfiniment qu'un parent non-reaper le ramasse.
    """
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    try:
        state = stat.rsplit(")", 1)[1].split()[0]
    except (IndexError, AttributeError):
        return False
    return state != "Z"


def user_systemd_unit(pid: int) -> Optional[str]:
    """Nom de l'unité systemd *utilisateur* qui possède ce PID (ou None).

    cgroup v2 d'un service utilisateur :
    ``.../user@1000.service/app.slice/ninfer-27b.service``.
    Les unités système (``/system.slice/...``) sont ignorées : sans privilèges
    on ne peut pas les arrêter, et ``systemctl --user`` ne les verrait pas.
    """
    try:
        cgroup = Path(f"/proc/{pid}/cgroup").read_text()
    except OSError:
        return None
    for line in cgroup.splitlines():
        path = line.split(":", 2)[-1].strip()
        if "/user@" not in path:
            continue
        unit = path.rsplit("/", 1)[-1]
        if unit.endswith(".service"):
            return unit
    return None


def unit_main_pid(unit: str) -> Optional[int]:
    """PID principal d'une unité utilisateur (``None`` si illisible)."""
    try:
        result = subprocess.run(
            ["systemctl", "--user", "show", "-p", "MainPID", "--value", unit],
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    try:
        return int(result.stdout.strip() or 0) or None
    except ValueError:
        return None


def stop_unit_for(pid: int) -> Optional[str]:
    """Unité systemd à arrêter pour ce PID, ou ``None`` s'il faut un signal.

    ``systemctl --user stop`` n'est correct que pour une unité **dédiée** au
    moteur (``ninfer-27b.service`` & co, ``Restart=on-failure``) : là, un simple
    SIGTERM passerait pour un échec et l'unité relancerait le moteur.

    Un moteur lancé **par le manager** vit dans le cgroup du manager. Utiliser
    son unité arrêterait l'interface elle-même — c'était le cas du ``restart``
    d'instance, et aussi de tout client (test d'intégration, autre process) qui
    pilote un moteur hébergé par le service. Le discriminant fiable est le PID
    principal de l'unité : le moteur n'est « possédé » par son unité que s'il en
    est lui-même le processus principal.
    """
    unit = user_systemd_unit(pid)
    if not unit:
        return None
    if unit_main_pid(unit) == pid:
        return unit
    return None


class ProcessManager:
    """Gère le cycle de vie d'un processus externe."""

    def __init__(self, pid_file: Optional[Path] = None):
        self._process: Optional[subprocess.Popen] = None
        self._log_file: Optional[Path] = None
        self._reader_thread: Optional[threading.Thread] = None
        self._line_listeners: list[Callable[[str], None]] = []
        self._exit_listener: Optional[Callable[[], None]] = None
        self._pid_file = pid_file or PID_FILE
        # Nettoyer un éventuel ancien serveur orphelin (spécifique à ce pid_file)
        self._cleanup_orphan()

    def set_pid_file(self, pid_file: Path):
        """Change le fichier PID (renumérotation d'instance)."""
        self._pid_file = pid_file

    @property
    def is_running(self) -> bool:
        if self._process is None:
            return False
        return self._process.poll() is None

    @property
    def pid(self) -> Optional[int]:
        if self._process and self.is_running:
            return self._process.pid
        return None

    def adopt(self, pid: int) -> bool:
        """Adopte un processus existant (déjà en cours) pour le suivre.

        Permet à l'UI de surveiller un llama-server lancé indépendamment."""
        try:
            # Vérifier que le processus existe
            if not pid_alive(pid):
                return False
            # Créer un objet Popen fictif pour les métriques
            proc_path = Path(f"/proc/{pid}")
            if not proc_path.exists():
                return False

            class FakeProcess:
                _adopted = True
                def __init__(self, pid):
                    self.pid = pid
                    self.returncode = None
                def poll(self):
                    return None if pid_alive(self.pid) else 0
                def wait(self, timeout=None):
                    time.sleep(timeout or 1)
                    return None if pid_alive(self.pid) else 0

            self._process = FakeProcess(pid)
            return True
        except (ProcessLookupError, PermissionError):
            return False

    @property
    def adopted_pid(self) -> Optional[int]:
        """PID du processus adopté (lancé hors du manager), sinon None."""
        if self._process and getattr(self._process, "_adopted", False) and self.is_running:
            return self._process.pid
        return None

    def _cleanup_orphan(self):
        """Tue un éventuel ancien serveur orphelin (PID stocké)."""
        if self._pid_file.exists():
            try:
                old_pid = int(self._pid_file.read_text().strip())
                # Vérifier si c'est bien un llama-server
                try:
                    with open(f"/proc/{old_pid}/cmdline") as f:
                        cmd = f.read()
                    if "llama-server" in cmd:
                        os.kill(old_pid, signal.SIGTERM)
                        # Attendre un peu
                        for _ in range(5):
                            try:
                                os.kill(old_pid, 0)
                                time.sleep(0.5)
                            except ProcessLookupError:
                                break
                        else:
                            os.kill(old_pid, signal.SIGKILL)
                except (FileNotFoundError, ProcessLookupError, OSError):
                    pass
            except (ValueError, OSError):
                pass
            finally:
                try:
                    self._pid_file.unlink(missing_ok=True)
                except OSError:
                    pass

    def start(self, args: list, cwd: Optional[Path] = None,
              log_path: Optional[Path] = None, env: Optional[dict] = None) -> bool:
        """Démarre un processus avec les arguments donnés."""
        if self.is_running:
            return False

        self._log_file = log_path
        # Réinitialiser les listeners : chaque démarrage est une nouvelle session.
        self._line_listeners = []
        self._exit_listener = None

        # Toujours utiliser PIPE pour stdout afin d'éviter le block-buffering
        # qui empêcherait la lecture des logs en temps réel quand stdout
        # est redirigé vers un fichier (comportement par défaut de la libc).
        stdout = subprocess.PIPE
        stderr = subprocess.STDOUT  # fusionner stderr dans stdout

        try:
            self._process = subprocess.Popen(
                args,
                stdout=stdout,
                stderr=stderr,
                cwd=str(cwd) if cwd else None,
                env=env,
                text=True,
                bufsize=1,  # line-buffered sur le PIPE
                start_new_session=True,
            )
            # Sauvegarder le PID pour nettoyage inter-instances
            try:
                self._pid_file.parent.mkdir(parents=True, exist_ok=True)
                self._pid_file.write_text(str(self._process.pid))
            except OSError:
                pass

            # Thread lecteur unique : lit le PIPE stdout une seule fois et
            # distribue chaque ligne au fichier de log ET aux listeners.
            # (Deux threads lisant le même pipe en parallèle répartissaient
            # les lignes au hasard entre les deux consommateurs.)
            if log_path:
                log_path.parent.mkdir(parents=True, exist_ok=True)
            self._start_pipe_reader(log_path)

            return True
        except FileNotFoundError as e:
            raise FileNotFoundError(
                f"Exécutable introuvable : {args[0] if args else '?'}"
            ) from e

    def stop(self, timeout: int = 5, stop_adopted: bool = False):
        """Arrête le processus et tout son groupe (SIGTERM puis SIGKILL si timeout).

        ``stop_adopted`` autorise l'arrêt d'un processus adopté (lancé hors du
        manager) : c'est le cas d'un clic « Stop » de l'utilisateur. À la
        fermeture du manager on laisse ``stop_adopted=False`` pour ne pas tuer
        un moteur externe (NInfer lancé par systemd, par exemple).
        """
        if not self._process or not self.is_running:
            self._process = None
            return

        pid = self._process.pid
        if getattr(self._process, '_adopted', False):
            if stop_adopted:
                self._stop_adopted(pid, timeout)
            self._process = None
            return

        pgid = pid
        try:
            pgid = os.getpgid(pid)
        except ProcessLookupError:
            self._process = None
            return
        try:
            # Tuer tout le groupe de processus (négatif = groupe en Unix)
            os.kill(-pgid, signal.SIGTERM)
            self._process.wait(timeout=timeout)
        except (subprocess.TimeoutExpired, OSError):
            try:
                os.kill(-pgid, signal.SIGKILL)
                self._process.wait(timeout=2)
            except (subprocess.TimeoutExpired, OSError):
                pass

        self._process = None
        self._reader_thread = None
        # Nettoyer le fichier PID
        try:
            self._pid_file.unlink(missing_ok=True)
        except OSError:
            pass

    @staticmethod
    def _stop_adopted(pid: int, timeout: int) -> bool:
        """Arrête un processus adopté : ``systemctl --user stop`` si une unité
        le possède, sinon SIGTERM puis SIGKILL.

        Passer par systemd est indispensable pour un service ``Restart=on-failure`` :
        un SIGTERM seul serait interprété comme un échec et l'unité relancerait
        le moteur quelques secondes plus tard (VRAM toujours occupée).
        """
        unit = stop_unit_for(pid)
        if unit:
            try:
                subprocess.run(
                    ["systemctl", "--user", "stop", unit],
                    capture_output=True, timeout=timeout + 10,
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
            if not pid_alive(pid):
                return True

        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False

        for _ in range(timeout * 2):
            if not pid_alive(pid):
                return True
            time.sleep(0.5)
        try:
            os.kill(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        return not pid_alive(pid)

    @property
    def stdout(self):
        """Retourne le pipe stdout du processus (None si pas démarré ou adopté)."""
        if self._process and not getattr(self._process, '_adopted', False):
            return self._process.stdout
        return None

    def add_line_listener(self, callback: Callable[[str], None]):
        """Ajoute un callback appelé pour chaque ligne de sortie du processus."""
        self._line_listeners.append(callback)

    def set_exit_listener(self, callback: Callable[[], None]):
        """Définit un callback appelé quand le processus se termine."""
        self._exit_listener = callback

    def _start_pipe_reader(self, log_path: Optional[Path]):
        """Démarre un thread daemon qui lit le PIPE stdout, écrit chaque ligne
        dans le fichier de log (flush immédiat) et notifie les listeners.

        Ceci résout deux problèmes :
        1. Le block-buffering : quand stdout est un fichier (pas un terminal),
           la libc bufferise par blocs de 4-8 Ko. En passant par un PIPE
           (line-buffered) puis en flushant dans le fichier, les logs sont
           visibles en temps réel.
        2. La concurrence : un seul thread consomme le pipe et distribue les
           lignes, au lieu de deux threads qui se partageaient les lignes
           (l'UI perdait alors des logs, et la détection de fin pouvait
           survenir prématurément).
        """
        def _reader():
            log_f = None
            try:
                if log_path:
                    log_f = open(log_path, "a", buffering=1)
                for line in self._process.stdout:
                    if log_f:
                        log_f.write(line)
                        log_f.flush()
                    line = line.rstrip("\n")
                    for cb in list(self._line_listeners):
                        try:
                            cb(line)
                        except Exception:
                            pass
            except (ValueError, OSError):
                pass  # pipe fermé, processus terminé
            finally:
                if log_f:
                    try:
                        log_f.close()
                    except OSError:
                        pass
                if self._exit_listener:
                    try:
                        self._exit_listener()
                    except Exception:
                        pass

        self._reader_thread = threading.Thread(target=_reader, daemon=True)
        self._reader_thread.start()

    def read_output(self) -> str:
        """Lit la sortie capturée (mode PIPE uniquement)."""
        if not self._process:
            return ""
        output = ""
        if self._process.stdout and not self._process.stdout.closed:
            try:
                output = self._process.stdout.read()
            except ValueError:
                pass
        return output

    def get_memory_mb(self) -> Optional[float]:
        """Lit la mémoire RSS du processus depuis /proc."""
        pid = self.pid
        if pid is None:
            return None
        try:
            with open(f"/proc/{pid}/status") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        # "VmRSS: 12345 kB"
                        parts = line.split()
                        if len(parts) >= 2:
                            return int(parts[1]) / 1024
        except (FileNotFoundError, IOError, ValueError):
            pass
        return None
