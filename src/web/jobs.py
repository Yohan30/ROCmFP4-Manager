"""Journal d'événements d'une tâche de fond, lu par polling depuis le SSE.

Les tâches longues (téléchargement, benchmark) tournent dans un thread : elles
ne peuvent pas pousser directement dans une boucle asyncio appartenant à la
requête HTTP. Plutôt que de ponter les deux mondes, on tient un journal
horodaté et le générateur SSE le relit à intervalle court (0,2 s) — un thread
n'a alors aucune dépendance à la boucle, et l'arrêt du service reste immédiat
(la connexion SSE est annulée comme les autres).
"""

import threading
import time


class JobLog:
    """Événements ``(seq, genre, données)`` consultables depuis ``seq``."""

    def __init__(self, maxlen: int = 4000):
        self._events: list[tuple[int, str, object]] = []
        self._lock = threading.Lock()
        self._seq = 0
        self._maxlen = maxlen
        self.finished = threading.Event()
        self.stop = threading.Event()
        self.started_at = time.time()

    def emit(self, kind: str, data=None) -> None:
        with self._lock:
            self._seq += 1
            self._events.append((self._seq, kind, data))
            if len(self._events) > self._maxlen:
                del self._events[:len(self._events) - self._maxlen]

    def since(self, seq: int) -> list[tuple[int, str, object]]:
        with self._lock:
            return [e for e in self._events if e[0] > seq]

    @property
    def seq(self) -> int:
        with self._lock:
            return self._seq

    def finish(self) -> None:
        self.finished.set()

    def request_stop(self) -> bool:
        """Demande l'arrêt ; renvoie False si la tâche était déjà finie."""
        if self.finished.is_set():
            return False
        self.stop.set()
        return True


class JobRegistry:
    """Registre des tâches en cours, adressables par identifiant court."""

    def __init__(self, limit: int = 20):
        self._jobs: dict[str, JobLog] = {}
        self._lock = threading.Lock()
        self._counter = 0
        self._limit = limit

    def create(self) -> tuple[str, JobLog]:
        with self._lock:
            self._counter += 1
            job_id = f"j{self._counter}"
            job = JobLog()
            self._jobs[job_id] = job
            # Ne garder que les plus récentes (les terminées les plus vieilles
            # n'ont plus d'intérêt et leurs journaux peuvent être volumineux).
            if len(self._jobs) > self._limit:
                for old in list(self._jobs)[:-self._limit]:
                    if self._jobs[old].finished.is_set():
                        del self._jobs[old]
            return job_id, job

    def get(self, job_id: str) -> JobLog | None:
        with self._lock:
            return self._jobs.get(job_id)

    def stop(self, job_id: str) -> bool:
        job = self.get(job_id)
        return bool(job and job.request_stop())
