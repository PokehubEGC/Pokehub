"""Validation for Pokéhub Pokémon team JSON files, compatible with zip_processor."""

import json
import logging
from dataclasses import dataclass
from os import PathLike
from pathlib import Path
from typing import Any

try:
    from app.features.dataset.services import DatasetMetadataValidationError
except Exception:

    class DatasetMetadataValidationError(Exception):
        pass


logger = logging.getLogger(__name__)


class PokehubValidationError(DatasetMetadataValidationError, ValueError):
    """Raised when a Pokémon team JSON payload violates the Pokéhub schema."""


@dataclass(frozen=True)
class JsonDiagnostic:
    code: str
    message: str
    line: int | None = None
    column: int | None = None
    field: str | None = None


@dataclass(frozen=True)
class JsonValidationResult:
    diagnostics: tuple[JsonDiagnostic, ...] = ()

    @property
    def accepted(self) -> bool:
        return not self.diagnostics


def is_strict_int(value: Any) -> bool:
    """Return True only when value is an integer and not a boolean."""
    return isinstance(value, int) and not isinstance(value, bool)


def is_strict_bool(value: Any) -> bool:
    """Return True only when value is a boolean."""
    return isinstance(value, bool)


def is_non_empty_str(value: Any) -> bool:
    """Return True when value is a non-empty string."""
    return isinstance(value, str) and len(value.strip()) > 0


REQUIRED_POKEMON_STR_FIELDS = ("nombre", "tipo1", "naturaleza", "habilidad", "tera-type")
OPTIONAL_POKEMON_STR_FIELDS = ("mote", "tipo2", "objeto")
REQUIRED_POKEMON_STAT_FIELDS = ("nivel", "vida", "ataque", "ataque_esp", "defensa", "defensa_esp", "velocidad")
MAX_TAG_TEXT_LENGTH = 120
SQL_INT32_MIN = -(2**31)
SQL_INT32_MAX = (2**31) - 1


def _schema_error(message: str, field: str | None = None) -> JsonDiagnostic:
    return JsonDiagnostic(code="json_schema", message=message, field=field)


def _collect_schema_diagnostics(payload: Any) -> list[JsonDiagnostic]:
    """Validate a parsed JSON object against the Pokéhub schema and collect all diagnostics."""
    diagnostics: list[JsonDiagnostic] = []

    if not isinstance(payload, dict):
        return [_schema_error("Root JSON value must be an object.")]

    # 1. Validate 'tags'
    if "tags" not in payload:
        diagnostics.append(_schema_error("Missing required root field 'tags'.", field="tags"))
    else:
        tags = payload["tags"]
        if not isinstance(tags, dict):
            diagnostics.append(_schema_error("Field 'tags' must be an object.", field="tags"))
        else:
            for required_tag in ("reglamento", "monotype", "modalidad"):
                if required_tag not in tags:
                    diagnostics.append(
                        _schema_error(f"Missing required field 'tags.{required_tag}'.", field=f"tags.{required_tag}")
                    )

            if "reglamento" in tags:
                if not is_non_empty_str(tags.get("reglamento")):
                    diagnostics.append(
                        _schema_error("Field 'tags.reglamento' must be a non-empty string.", field="tags.reglamento")
                    )
                elif len(tags["reglamento"].strip()) > MAX_TAG_TEXT_LENGTH:
                    diagnostics.append(
                        _schema_error(
                            f"Field 'tags.reglamento' must be at most {MAX_TAG_TEXT_LENGTH} characters.",
                            field="tags.reglamento",
                        )
                    )

            if "generacion" in tags and tags["generacion"] is not None:
                if not is_strict_int(tags["generacion"]):
                    diagnostics.append(
                        _schema_error("Field 'tags.generacion' must be an integer or null.", field="tags.generacion")
                    )
                elif not (SQL_INT32_MIN <= tags["generacion"] <= SQL_INT32_MAX):
                    diagnostics.append(
                        _schema_error(
                            f"Field 'tags.generacion' must be between {SQL_INT32_MIN} and {SQL_INT32_MAX}.",
                            field="tags.generacion",
                        )
                    )

            if "monotype" in tags and not is_strict_bool(tags.get("monotype")):
                diagnostics.append(_schema_error("Field 'tags.monotype' must be a boolean.", field="tags.monotype"))

            if "modalidad" in tags:
                if not is_non_empty_str(tags.get("modalidad")):
                    diagnostics.append(
                        _schema_error("Field 'tags.modalidad' must be a non-empty string.", field="tags.modalidad")
                    )
                elif len(tags["modalidad"].strip()) > MAX_TAG_TEXT_LENGTH:
                    diagnostics.append(
                        _schema_error(
                            f"Field 'tags.modalidad' must be at most {MAX_TAG_TEXT_LENGTH} characters.",
                            field="tags.modalidad",
                        )
                    )

    # 2. Validate 'equipo'
    if "equipo" not in payload:
        diagnostics.append(_schema_error("Missing required root field 'equipo'.", field="equipo"))
    else:
        equipo = payload["equipo"]
        if not isinstance(equipo, list):
            diagnostics.append(_schema_error("Field 'equipo' must be an array of Pokémon objects.", field="equipo"))
        elif len(equipo) < 1:
            diagnostics.append(_schema_error("Field 'equipo' must contain at least 1 Pokémon.", field="equipo"))
        else:
            for idx, pokemon in enumerate(equipo):
                prefix = f"equipo[{idx}]"
                if not isinstance(pokemon, dict):
                    diagnostics.append(_schema_error(f"Element '{prefix}' must be an object.", field=prefix))
                    continue

                # Required string fields
                for field_name in REQUIRED_POKEMON_STR_FIELDS:
                    full_field = f"{prefix}.{field_name}"
                    if field_name not in pokemon:
                        diagnostics.append(_schema_error(f"Missing required field '{full_field}'.", field=full_field))
                    elif not is_non_empty_str(pokemon[field_name]):
                        diagnostics.append(
                            _schema_error(f"Field '{full_field}' must be a non-empty string.", field=full_field)
                        )

                # Optional nullable string fields
                for field_name in OPTIONAL_POKEMON_STR_FIELDS:
                    if field_name in pokemon and pokemon[field_name] is not None:
                        full_field = f"{prefix}.{field_name}"
                        if not isinstance(pokemon[field_name], str):
                            diagnostics.append(
                                _schema_error(f"Field '{full_field}' must be a string or null.", field=full_field)
                            )

                # Optional nullable boolean field 'genero'
                if "genero" in pokemon and pokemon["genero"] is not None:
                    full_field = f"{prefix}.genero"
                    if not is_strict_bool(pokemon["genero"]):
                        diagnostics.append(
                            _schema_error(f"Field '{full_field}' must be a boolean or null.", field=full_field)
                        )

                # Required boolean field 'shiny'
                shiny_field = f"{prefix}.shiny"
                if "shiny" not in pokemon:
                    diagnostics.append(_schema_error(f"Missing required field '{shiny_field}'.", field=shiny_field))
                elif not is_strict_bool(pokemon["shiny"]):
                    diagnostics.append(_schema_error(f"Field '{shiny_field}' must be a boolean.", field=shiny_field))

                # Required array[string] field 'movimientos'
                moves_field = f"{prefix}.movimientos"
                if "movimientos" not in pokemon:
                    diagnostics.append(_schema_error(f"Missing required field '{moves_field}'.", field=moves_field))
                else:
                    movimientos = pokemon["movimientos"]
                    if not isinstance(movimientos, list) or len(movimientos) < 1:
                        diagnostics.append(
                            _schema_error(
                                f"Field '{moves_field}' must be a non-empty array of strings.", field=moves_field
                            )
                        )
                    else:
                        for m_idx, move in enumerate(movimientos):
                            if not is_non_empty_str(move):
                                diagnostics.append(
                                    _schema_error(
                                        f"Element '{moves_field}[{m_idx}]' must be a non-empty string.",
                                        field=f"{moves_field}[{m_idx}]",
                                    )
                                )

                # Required integer stat fields
                for stat_field in REQUIRED_POKEMON_STAT_FIELDS:
                    full_field = f"{prefix}.{stat_field}"
                    if stat_field not in pokemon:
                        diagnostics.append(_schema_error(f"Missing required field '{full_field}'.", field=full_field))
                    elif not is_strict_int(pokemon[stat_field]):
                        diagnostics.append(_schema_error(f"Field '{full_field}' must be an integer.", field=full_field))

    return diagnostics


def validate_pokehub_json_result(data_or_raw: str | bytes | dict) -> tuple[dict | None, JsonValidationResult]:
    """Validate raw JSON text/bytes or a parsed object and return ``(payload, JsonValidationResult)``."""
    if isinstance(data_or_raw, (str, bytes)):
        if isinstance(data_or_raw, bytes):
            try:
                text = data_or_raw.decode("utf-8")
            except UnicodeDecodeError:
                return None, JsonValidationResult(
                    (JsonDiagnostic("json_encoding", "The JSON file must be UTF-8 encoded."),)
                )
        else:
            text = data_or_raw

        if not text.strip():
            return None, JsonValidationResult((JsonDiagnostic("json_empty", "The JSON file is empty."),))

        try:
            payload = json.loads(text)
        except json.JSONDecodeError as exc:
            return None, JsonValidationResult(
                (
                    JsonDiagnostic(
                        "json_syntax",
                        f"Invalid JSON syntax: {exc.msg}",
                        line=exc.lineno,
                        column=max(exc.colno - 1, 0),
                    ),
                )
            )
        except (ValueError, TypeError) as exc:
            return None, JsonValidationResult((JsonDiagnostic("json_syntax", f"Invalid JSON syntax: {exc}"),))
    else:
        payload = data_or_raw

    diagnostics = _collect_schema_diagnostics(payload)
    if diagnostics:
        return None, JsonValidationResult(tuple(diagnostics))
    return payload, JsonValidationResult()


def validate_pokehub_json(data_or_raw: str | bytes | dict) -> dict:
    """Strictly validate a Pokémon team JSON object against the Pokéhub specification.

    Accepts either raw JSON text/bytes or an already-parsed Python object.
    Returns the validated dictionary or raises PokehubValidationError.
    """
    payload, result = validate_pokehub_json_result(data_or_raw)
    if not result.accepted or payload is None:
        raise PokehubValidationError(result.diagnostics[0].message)
    return payload


def validate_json(path: str | PathLike) -> JsonValidationResult:
    """Validate a Pokéhub JSON file from disk using the common FileValidationResult contract.

    Diagnostic lines are one-based and columns zero-based, matching ``validate_uvl``.
    """
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return JsonValidationResult((JsonDiagnostic("json_read_error", "The JSON file could not be read."),))
    except Exception:
        logger.exception("Unexpected error reading JSON file")
        return JsonValidationResult(
            (JsonDiagnostic("json_internal_error", "An internal error occurred while reading the JSON file."),)
        )

    try:
        _, result = validate_pokehub_json_result(raw)
        return result
    except Exception:
        logger.exception("Unexpected JSON validation error")
        return JsonValidationResult(
            (JsonDiagnostic("json_internal_error", "An internal error occurred while validating the JSON model."),)
        )
