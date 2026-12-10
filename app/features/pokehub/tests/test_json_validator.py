"""Unit tests for the file-based Pokéhub JSON validator and common import contract."""

import io
import json
import zipfile

import pytest

from app.features.hubfile.import_service import ModelImportService
from app.features.hubfile.zip_processor import process_zip
from app.features.pokehub.validators import (
    JsonValidationResult,
    PokehubValidationError,
    validate_json,
    validate_pokehub_json,
)

pytestmark = pytest.mark.unit


def _valid_team() -> dict:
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


def test_validate_json_accepts_complete_pokehub_team(tmp_path):
    path = tmp_path / "team.json"
    path.write_text(json.dumps(_valid_team()), encoding="utf-8")

    result = validate_json(path)
    assert isinstance(result, JsonValidationResult)
    assert result.accepted is True
    assert result.diagnostics == ()


def test_validate_json_accepts_omitted_and_null_optional_fields(tmp_path):
    payload = _valid_team()
    del payload["tags"]["generacion"]
    poke = payload["equipo"][0]
    poke["mote"] = None
    poke["tipo2"] = None
    del poke["genero"]
    del poke["objeto"]

    path = tmp_path / "minimal.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    result = validate_json(path)
    assert result.accepted is True
    assert result.diagnostics == ()


def test_validate_json_reports_syntax_error_with_line_column_and_no_path_leak(tmp_path):
    path = tmp_path / "broken.json"
    path.write_text('{\n  "tags": {\n    "reglamento": \n  }\n}', encoding="utf-8")

    result = validate_json(path)
    assert result.accepted is False
    assert len(result.diagnostics) == 1
    diag = result.diagnostics[0]
    assert diag.code == "json_syntax"
    assert diag.line == 4
    assert diag.column is not None
    assert str(tmp_path) not in diag.message


def test_validate_json_reports_empty_encoding_and_missing_file(tmp_path):
    empty = tmp_path / "empty.json"
    empty.write_text("   \n\t ", encoding="utf-8")
    empty_res = validate_json(empty)
    assert not empty_res.accepted
    assert empty_res.diagnostics[0].code == "json_empty"

    bad_utf8 = tmp_path / "bad_utf8.json"
    bad_utf8.write_bytes(b"\xff\xfe invalid utf8")
    enc_res = validate_json(bad_utf8)
    assert not enc_res.accepted
    assert enc_res.diagnostics[0].code == "json_encoding"

    missing_res = validate_json(tmp_path / "missing.json")
    assert not missing_res.accepted
    assert missing_res.diagnostics[0].code == "json_read_error"
    assert str(tmp_path) not in missing_res.diagnostics[0].message


def test_validate_json_collects_multiple_schema_diagnostics(tmp_path):
    bad_payload = {
        "tags": {
            "reglamento": "",
            "generacion": True,
            "monotype": "no",
            "modalidad": "x" * 121,
        },
        "equipo": [
            {
                "nombre": "Pikachu",
                "tipo1": "Eléctrico",
                "naturaleza": "Miedosa",
                "habilidad": "Electricidad Estática",
                "nivel": "50",
                "movimientos": [],
                "tera-type": "Eléctrico",
                "shiny": 0,
                "vida": 110,
                "ataque": 75,
                "ataque_esp": 102,
                "defensa": 60,
                "defensa_esp": 70,
                # missing velocidad
            }
        ],
    }
    path = tmp_path / "bad_schema.json"
    path.write_text(json.dumps(bad_payload), encoding="utf-8")

    result = validate_json(path)
    assert not result.accepted
    codes = {d.code for d in result.diagnostics}
    assert codes == {"json_schema"}
    fields = {d.field for d in result.diagnostics}
    assert {
        "tags.reglamento",
        "tags.generacion",
        "tags.monotype",
        "tags.modalidad",
        "equipo[0].nivel",
        "equipo[0].movimientos",
        "equipo[0].shiny",
        "equipo[0].velocidad",
    }.issubset(fields)


def test_validate_json_rejects_reglamento_exceeding_max_length(tmp_path):
    payload = _valid_team()
    payload["tags"]["reglamento"] = "r" * 121
    path = tmp_path / "long_reglamento.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    result = validate_json(path)
    assert not result.accepted
    assert len(result.diagnostics) == 1
    diag = result.diagnostics[0]
    assert diag.code == "json_schema"
    assert diag.field == "tags.reglamento"
    assert "120" in diag.message


@pytest.mark.parametrize("valid_gen", [-2147483648, 0, 9, 2147483647])
def test_validate_json_and_pokehub_json_accept_int32_generacion_bounds(tmp_path, valid_gen):
    payload = _valid_team()
    payload["tags"]["generacion"] = valid_gen
    path = tmp_path / f"gen_{valid_gen}.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    result = validate_json(path)
    assert result.accepted is True
    assert validate_pokehub_json(payload)["tags"]["generacion"] == valid_gen


@pytest.mark.parametrize("overflow_gen", [2147483648, -2147483649, 10**20])
def test_validate_json_and_pokehub_json_reject_generacion_outside_int32_range(tmp_path, overflow_gen):
    payload = _valid_team()
    payload["tags"]["generacion"] = overflow_gen
    path = tmp_path / "gen_overflow.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    result = validate_json(path)
    assert not result.accepted
    assert len(result.diagnostics) == 1
    diag = result.diagnostics[0]
    assert diag.code == "json_schema"
    assert diag.field == "tags.generacion"

    with pytest.raises(PokehubValidationError, match="tags.generacion"):
        validate_pokehub_json(payload)


def test_validate_json_integrates_with_zip_processor_and_common_import_contract(tmp_path):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("pack/valid.json", json.dumps(_valid_team()))
        zf.writestr("pack/invalid.json", json.dumps({"tags": {"reglamento": "OU"}, "equipo": []}))
        zf.writestr("pack/readme.md", "docs")
    buf.seek(0)

    with process_zip(buf, extensions={".json"}, validator=validate_json, strip_wrapper=True) as processed:
        assert [c.relative_path.as_posix() for c in processed.accepted] == ["valid.json"]
        assert [r.relative_path.as_posix() for r in processed.rejected] == ["invalid.json"]
        assert [o.original_path.as_posix() for o in processed.omitted] == ["pack/readme.md"]

    buf.seek(0)
    batch = ModelImportService().import_zip(buf, dataset_kind="pokehub", dest_dir=tmp_path, preserve_tree=True)
    payload = batch.to_dict()
    assert payload["summary"] == {"imported_count": 1, "rejected_count": 1, "skipped_count": 1}
    assert payload["imported"][0]["relative_path"] == "valid.json"
    assert payload["imported"][0]["dataset_kind"] == "pokehub"
    assert payload["rejected"][0]["relative_path"] == "invalid.json"
    assert payload["rejected"][0]["reason"]
    assert payload["skipped"][0]["code"] == "extension_not_selected"
    assert (tmp_path / "valid.json").is_file()
    assert not (tmp_path / "invalid.json").exists()
