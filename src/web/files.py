"""Énumération de fichiers côté serveur.

Le point important pour l'usage à distance : quand on choisit un modèle depuis
un navigateur sur un autre poste, ce sont **les fichiers du Beelink** qui
doivent apparaître. L'énumération se fait donc ici, dans le backend, et jamais
dans le navigateur — qui n'a de toute façon aucun accès au disque du serveur.

Toute sortie de la racine autorisée est refusée (``..``, chemin absolu hors
racine, lien symbolique qui pointe dehors).
"""

from pathlib import Path

MODEL_EXTENSIONS = {".gguf", ".infernix", ".ninfer", ".hgn", ".safetensors"}


class PathNotAllowed(Exception):
    """Chemin hors des racines autorisées."""


def roots_for(models_path: str, extra: list = None) -> list:
    """Racines autorisées : le dossier de modèles, plus d'éventuels extras."""
    out = []
    for candidate in [models_path] + list(extra or []):
        if not candidate:
            continue
        path = Path(candidate).expanduser()
        if path.is_dir():
            out.append(path.resolve())
    return out


def _within(target: Path, root: Path) -> bool:
    return target == root or root in target.parents


def resolve_dir(path: str, roots: list) -> Path:
    """Résout ``path`` et vérifie qu'il reste sous une racine autorisée."""
    if not roots:
        raise PathNotAllowed("aucune racine autorisée")
    requested = Path(path).expanduser() if path else roots[0]
    if not requested.is_absolute():
        requested = roots[0] / requested
    try:
        target = requested.resolve()
    except OSError as exc:
        raise PathNotAllowed(str(exc)) from exc
    if not any(_within(target, root) for root in roots):
        raise PathNotAllowed(f"hors racine : {target}")
    return target


def list_dir(path: str, roots: list, extensions=None, show_files: bool = True) -> dict:
    """Contenu d'un dossier, dossiers d'abord puis fichiers triés."""
    target = resolve_dir(path, roots)
    if not target.is_dir():
        raise PathNotAllowed(f"pas un dossier : {target}")

    entries = []
    try:
        children = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    except OSError as exc:
        raise PathNotAllowed(str(exc)) from exc

    for child in children:
        if child.name.startswith("."):
            continue
        try:
            is_dir = child.is_dir()
            resolved = child.resolve()
        except OSError:
            continue
        # Un lien symbolique qui sort de la racine est ignoré, pas listé.
        if not any(_within(resolved, root) for root in roots):
            continue
        if not is_dir and not show_files:
            continue
        suffix = child.suffix.lower()
        if not is_dir and extensions and suffix not in extensions:
            continue
        entry = {
            "name": child.name,
            "path": str(child),
            "is_dir": is_dir,
            "ext": suffix,
        }
        if not is_dir:
            try:
                entry["size"] = child.stat().st_size
            except OSError:
                entry["size"] = 0
        entries.append(entry)

    parent = None
    if not any(target == root for root in roots):
        parent = str(target.parent)

    return {
        "path": str(target),
        "parent": parent,
        "roots": [str(root) for root in roots],
        "entries": entries,
    }
