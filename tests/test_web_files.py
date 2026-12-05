"""Tests du sélecteur de fichiers côté serveur (`src/web/files.py`).

Enjeu réel : depuis un navigateur sur un autre poste, on doit voir les
fichiers **du serveur** — et jamais pouvoir sortir des racines autorisées.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.web.files import MODEL_EXTENSIONS, PathNotAllowed, list_dir, resolve_dir, roots_for


@pytest.fixture()
def tree(tmp_path):
    """Une racine de modèles avec un sous-dossier, un modèle, un intrus."""
    root = tmp_path / "models"
    (root / "sub").mkdir(parents=True)
    (root / "model-a.gguf").write_bytes(b"x" * 2048)
    (root / "notes.txt").write_text("pas un modèle")
    (root / "sub" / "inner.infernix").write_bytes(b"y" * 10)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.gguf").write_bytes(b"z")
    return root, outside


def test_liste_racine_trie_dossiers_puis_fichiers(tree):
    root, _ = tree
    result = list_dir("", [root], extensions=MODEL_EXTENSIONS)
    names = [entry["name"] for entry in result["entries"]]
    assert names[0] == "sub"                      # dossier d'abord
    assert "model-a.gguf" in names
    assert "notes.txt" not in names               # extension filtrée
    assert result["parent"] is None               # déjà à la racine


def test_sous_dossier_et_fichier_modele(tree):
    root, _ = tree
    result = list_dir(str(root / "sub"), [root], extensions=MODEL_EXTENSIONS)
    assert [e["name"] for e in result["entries"]] == ["inner.infernix"]
    assert result["entries"][0]["ext"] == ".infernix"
    assert result["parent"] == str(root)


def test_traversee_par_point_point_refusee(tree):
    root, _ = tree
    with pytest.raises(PathNotAllowed):
        list_dir(str(root / ".." / ".." / "etc"), [root])


def test_chemin_absolu_hors_racine_refuse(tree):
    root, outside = tree
    with pytest.raises(PathNotAllowed):
        list_dir(str(outside), [root])


def test_lien_symbolique_sortant_ignore(tree):
    root, outside = tree
    link = root / "raccourci.gguf"
    try:
        link.symlink_to(outside / "secret.gguf")
    except OSError:
        pytest.skip("liens symboliques indisponibles")
    result = list_dir("", [root], extensions=MODEL_EXTENSIONS)
    assert "raccourci.gguf" not in [e["name"] for e in result["entries"]]


def test_fichiers_masques_ignores(tree):
    root, _ = tree
    (root / ".cache").mkdir()
    (root / ".hidden.gguf").write_bytes(b"h")
    result = list_dir("", [root], extensions=MODEL_EXTENSIONS)
    names = [e["name"] for e in result["entries"]]
    assert ".cache" not in names and ".hidden.gguf" not in names


def test_sans_racine_aucun_acces(tmp_path):
    with pytest.raises(PathNotAllowed):
        resolve_dir(str(tmp_path), [])


def test_roots_for_ignore_les_chemins_inexistants(tmp_path):
    existing = tmp_path / "ok"
    existing.mkdir()
    roots = roots_for(str(existing), ["/chemin/qui/n/existe/pas", ""])
    assert roots == [existing.resolve()]
