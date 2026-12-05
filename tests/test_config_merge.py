"""Fusion à trois voies de la configuration.

Le fichier `settings.json` n'est plus un instantané complet : il ne contient
que les surcharges, et chaque enregistrement fusionne l'état chargé, l'état en
mémoire et le fichier sur le disque. Le point délicat est la **suppression** :
une instance retirée dans l'interface ne doit pas réapparaître parce que le
disque la contenait encore.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.utils.config import _merge3, _MISSING


def test_valeur_externe_reprise_si_non_modifiee():
    base = {"a": 1}
    assert _merge3(base, {"a": 1}, {"a": 9}) == {"a": 9}


def test_valeur_locale_gagne_si_modifiee():
    base = {"a": 1}
    assert _merge3(base, {"a": 5}, {"a": 9}) == {"a": 5}


def test_suppression_locale_ne_ressuscite_pas():
    """Le bug : instance supprimée dans l'UI, toujours sur le disque."""
    base = {"instances": {"5": {"nom": "I5"}}}
    ours = {"instances": {}}                      # supprimée en mémoire
    theirs = {"instances": {"5": {"nom": "I5"}}}  # encore sur le disque
    assert _merge3(base, ours, theirs) == {"instances": {}}


def test_suppression_externe_est_respectee():
    base = {"a": 1, "b": 2}
    ours = {"a": 1, "b": 2}          # rien touché
    theirs = {"a": 1}                # clé retirée à la main
    assert _merge3(base, ours, theirs) == {"a": 1}


def test_cle_presente_avant_reste_si_modifiee_localement():
    base = {"a": 1, "b": 2}
    ours = {"a": 1, "b": 7}
    theirs = {"a": 1}
    assert _merge3(base, ours, theirs) == {"a": 1, "b": 7}


def test_ajout_externe_conserve():
    base = {"a": 1}
    assert _merge3(base, {"a": 1}, {"a": 1, "z": 3}) == {"a": 1, "z": 3}


def test_ajout_des_deux_cotes_local_gagne():
    base = {}
    assert _merge3(base, {"n": 1}, {"n": 2}) == {"n": 1}


def test_profondeur_mixte():
    base = {"p": {"x": 1, "y": 2}}
    ours = {"p": {"x": 1, "y": 9}}
    theirs = {"p": {"x": 7, "y": 2}}
    assert _merge3(base, ours, theirs) == {"p": {"x": 7, "y": 9}}


def test_suppression_profonde_dune_cle():
    base = {"p": {"x": 1, "y": 2}}
    ours = {"p": {"x": 1}}
    theirs = {"p": {"x": 1, "y": 2}}
    assert _merge3(base, ours, theirs) == {"p": {"x": 1}}


def test_sans_etat_charge_local_gagne():
    assert _merge3(_MISSING, {"a": 1}, {"a": 2}) == {"a": 1}


def test_instance_perdue_par_accident_est_restauree(tmp_path, monkeypatch):
    """Garde-fou : une instance ne peut disparaître que par remove_instance()."""
    import json
    from src.utils.config import Config

    Config.CONFIG_DIR = tmp_path
    Config.CONFIG_PATH = tmp_path / "settings.json"
    Config.CONFIG_PATH.write_text(json.dumps({
        "instances": {"1": {"name": "Un"}, "4": {"name": "Quatre"}},
    }), encoding="utf-8")

    config = Config()
    assert "4" in config.instance_ids()

    # L'état en mémoire perd l'instance 4 (bug, ou écriture concurrente)
    del config._data["instances"]["4"]
    config.save()

    saved = json.loads(Config.CONFIG_PATH.read_text(encoding="utf-8"))
    assert "4" in saved["instances"]          # restaurée depuis le disque


def test_instance_supprimee_volontairement_ne_revient_pas(tmp_path):
    import json
    from src.utils.config import Config

    Config.CONFIG_DIR = tmp_path
    Config.CONFIG_PATH = tmp_path / "settings.json"
    Config.CONFIG_PATH.write_text(json.dumps({
        "instances": {"1": {"name": "Un"}, "4": {"name": "Quatre"}},
    }), encoding="utf-8")

    config = Config()
    config.remove_instance("4")
    config.save()

    saved = json.loads(Config.CONFIG_PATH.read_text(encoding="utf-8"))
    assert "4" not in saved["instances"]


def _config_with(tmp_path, instances):
    import json
    from src.utils.config import Config
    Config.CONFIG_DIR = tmp_path
    Config.CONFIG_PATH = tmp_path / "settings.json"
    Config.CONFIG_PATH.write_text(json.dumps({"instances": instances}), encoding="utf-8")
    return Config()


def test_renumerotation_apres_suppression(tmp_path):
    """Supprimer l'instance 3 doit laisser 1,2,3,4 — pas 1,2,4,5."""
    import json
    config = _config_with(tmp_path, {
        "1": {"name": "Un"}, "2": {"name": "Deux"}, "3": {"name": "Trois"},
        "4": {"name": "Quatre"}, "5": {"name": "Cinq"},
    })

    mapping = config.remove_instance("3")
    assert config.instance_ids() == ["1", "2", "3", "4"]
    names = [config.instance_value(i, "name") for i in config.instance_ids()]
    assert names == ["Un", "Deux", "Quatre", "Cinq"]   # l'ordre est conservé
    assert ("4", "3") in mapping and ("5", "4") in mapping

    saved = json.loads(type(config).CONFIG_PATH.read_text(encoding="utf-8"))
    assert sorted(saved["instances"]) == ["1", "2", "3", "4"]


def test_renumerotation_ne_ressuscite_pas_lancien_mapping(tmp_path):
    """Après renumérotation, la fusion ne doit pas réintroduire les vieilles clés."""
    import json
    config = _config_with(tmp_path, {
        "1": {"name": "Un"}, "3": {"name": "Trois"}, "5": {"name": "Cinq"},
    })
    config.remove_instance("3")
    config.set("theme", "dark")
    config.save()
    saved = json.loads(type(config).CONFIG_PATH.read_text(encoding="utf-8"))
    assert sorted(saved["instances"]) == ["1", "2"]
