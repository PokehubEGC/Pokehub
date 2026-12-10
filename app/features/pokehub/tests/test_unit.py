import copy
import json

import pytest

from app.features.dataset.models import BaseDataset, DataSet, UVLDataset
from app.features.pokehub.models import JsonDataset, PokehubDataset
from app.features.pokehub.validators import (
    PokehubValidationError,
    is_strict_bool,
    is_strict_int,
    validate_pokehub_json,
)

pytestmark = pytest.mark.unit


def _valid_team_payload() -> dict:
    return {
        "tags": {
            "reglamento": "VGC 2024 Reg G",
            "generacion": 9,
            "monotype": False,
            "modalidad": "Dobles",
        },
        "equipo": [
            {
                "nombre": "Incineroar",
                "mote": "Tigre",
                "tipo1": "Fuego",
                "tipo2": "Siniestro",
                "genero": True,
                "naturaleza": "Firme",
                "habilidad": "Intimidación",
                "nivel": 50,
                "movimientos": ["Sorpresa", "Envite Ígneo", "Última Palabra", "Desarme"],
                "objeto": "Gafas Protectoras",
                "tera-type": "Fantasma",
                "shiny": False,
                "vida": 201,
                "ataque": 154,
                "ataque_esp": 90,
                "defensa": 122,
                "defensa_esp": 132,
                "velocidad": 81,
            }
        ],
    }


def test_strict_type_helpers_distinguish_bool_and_int():
    assert is_strict_int(42) is True
    assert is_strict_int(0) is True
    assert is_strict_int(True) is False
    assert is_strict_int(False) is False
    assert is_strict_int(50.0) is False
    assert is_strict_int("50") is False

    assert is_strict_bool(True) is True
    assert is_strict_bool(False) is True
    assert is_strict_bool(1) is False
    assert is_strict_bool(0) is False


def test_validate_pokehub_json_accepts_valid_dict_and_json_string():
    payload = _valid_team_payload()
    assert validate_pokehub_json(payload) == payload
    raw_str = json.dumps(payload)
    assert validate_pokehub_json(raw_str) == payload
    assert validate_pokehub_json(raw_str.encode("utf-8")) == payload


def test_validate_pokehub_json_accepts_null_optional_fields():
    payload = _valid_team_payload()
    payload["tags"]["generacion"] = None
    pokemon = payload["equipo"][0]
    pokemon["mote"] = None
    pokemon["tipo2"] = None
    pokemon["genero"] = None
    pokemon["objeto"] = None

    validated = validate_pokehub_json(payload)
    assert validated["tags"]["generacion"] is None
    assert validated["equipo"][0]["mote"] is None
    assert validated["equipo"][0]["tipo2"] is None
    assert validated["equipo"][0]["genero"] is None
    assert validated["equipo"][0]["objeto"] is None


def test_validate_pokehub_json_rejects_malformed_or_empty_json():
    with pytest.raises(PokehubValidationError, match="empty"):
        validate_pokehub_json("   ")

    with pytest.raises(PokehubValidationError, match="Invalid JSON"):
        validate_pokehub_json("{broken json")

    with pytest.raises(PokehubValidationError, match="Root JSON value"):
        validate_pokehub_json("[1, 2, 3]")


def test_validate_pokehub_json_rejects_missing_tags_or_equipo():
    payload = _valid_team_payload()
    del payload["tags"]
    with pytest.raises(PokehubValidationError, match="tags"):
        validate_pokehub_json(payload)

    payload = _valid_team_payload()
    del payload["equipo"]
    with pytest.raises(PokehubValidationError, match="equipo"):
        validate_pokehub_json(payload)

    payload = _valid_team_payload()
    payload["equipo"] = []
    with pytest.raises(PokehubValidationError, match="at least 1 Pokémon"):
        validate_pokehub_json(payload)


@pytest.mark.parametrize(
    "tag_field,bad_value,expected_match",
    [
        ("reglamento", "", "tags.reglamento"),
        ("reglamento", None, "tags.reglamento"),
        ("reglamento", 123, "tags.reglamento"),
        ("generacion", True, "tags.generacion"),
        ("generacion", False, "tags.generacion"),
        ("generacion", "9", "tags.generacion"),
        ("generacion", 9.5, "tags.generacion"),
        ("monotype", 1, "tags.monotype"),
        ("monotype", 0, "tags.monotype"),
        ("monotype", "false", "tags.monotype"),
        ("modalidad", "   ", "tags.modalidad"),
        ("modalidad", None, "tags.modalidad"),
    ],
)
def test_validate_pokehub_json_rejects_invalid_tags_fields(tag_field, bad_value, expected_match):
    payload = _valid_team_payload()
    payload["tags"][tag_field] = bad_value
    with pytest.raises(PokehubValidationError, match=expected_match):
        validate_pokehub_json(payload)


@pytest.mark.parametrize(
    "poke_field,bad_value",
    [
        ("nombre", ""),
        ("nombre", None),
        ("mote", 123),
        ("tipo1", ""),
        ("tipo2", 456),
        ("genero", "masculino"),
        ("genero", 1),
        ("genero", 0),
        ("naturaleza", ""),
        ("habilidad", None),
        ("nivel", True),
        ("nivel", False),
        ("nivel", "50"),
        ("nivel", 50.5),
        ("movimientos", []),
        ("movimientos", "Placaje"),
        ("movimientos", ["Placaje", ""]),
        ("movimientos", [123]),
        ("objeto", 99),
        ("tera-type", ""),
        ("shiny", 1),
        ("shiny", 0),
        ("shiny", "true"),
        ("vida", True),
        ("ataque", False),
        ("ataque_esp", "100"),
        ("defensa", 100.2),
        ("defensa_esp", None),
        ("velocidad", True),
    ],
)
def test_validate_pokehub_json_rejects_invalid_pokemon_fields(poke_field, bad_value):
    payload = copy.deepcopy(_valid_team_payload())
    payload["equipo"][0][poke_field] = bad_value
    with pytest.raises(PokehubValidationError):
        validate_pokehub_json(payload)


@pytest.mark.parametrize(
    "missing_field",
    [
        "nombre",
        "tipo1",
        "naturaleza",
        "habilidad",
        "nivel",
        "movimientos",
        "tera-type",
        "shiny",
        "vida",
        "ataque",
        "ataque_esp",
        "defensa",
        "defensa_esp",
        "velocidad",
    ],
)
def test_validate_pokehub_json_rejects_missing_required_pokemon_field(missing_field):
    payload = copy.deepcopy(_valid_team_payload())
    del payload["equipo"][0][missing_field]
    with pytest.raises(PokehubValidationError, match=missing_field):
        validate_pokehub_json(payload)


def test_polymorphic_dataset_classes_expose_domain_behavior():
    uvl_ds = UVLDataset()
    poke_ds = PokehubDataset()

    assert issubclass(UVLDataset, BaseDataset)
    assert issubclass(PokehubDataset, BaseDataset)
    assert JsonDataset is PokehubDataset
    assert DataSet is BaseDataset

    assert uvl_ds.storage_subdirectory() == "uvl"
    assert uvl_ds.allowed_extension() == ".uvl"
    assert uvl_ds.available_download_formats() == ("uvl", "glencoe", "dimacs", "splot")
    assert uvl_ds.file_type_label() == "UVL file"
    assert uvl_ds.detail_panel_template() == "dataset/_uvl_workbench.html"

    assert poke_ds.storage_subdirectory() == "json"
    assert poke_ds.allowed_extension() == ".json"
    assert poke_ds.available_download_formats() == ("json",)
    assert poke_ds.file_type_label() == "JSON file"
    assert poke_ds.detail_panel_template() == "pokehub/_pokehub_workbench.html"
