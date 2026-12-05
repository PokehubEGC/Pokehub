import json
from typing import Any

try:
    from app.features.dataset.services import DatasetMetadataValidationError
except Exception:

    class DatasetMetadataValidationError(Exception):
        pass


class PokehubValidationError(DatasetMetadataValidationError, ValueError):
    """Raised when a Pokémon team JSON payload violates the Pokéhub schema."""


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


def validate_pokehub_json(data_or_raw: str | bytes | dict) -> dict:
    """Strictly validate a Pokémon team JSON object against the Pokéhub specification.

    Accepts either raw JSON text/bytes or an already-parsed Python object.
    Returns the validated dictionary or raises PokehubValidationError.
    """
    if isinstance(data_or_raw, (str, bytes)):
        if isinstance(data_or_raw, bytes):
            try:
                data_or_raw = data_or_raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise PokehubValidationError("The JSON file must be UTF-8 encoded.") from exc
        if not data_or_raw.strip():
            raise PokehubValidationError("The JSON file is empty.")
        try:
            payload = json.loads(data_or_raw)
        except (ValueError, TypeError) as exc:
            raise PokehubValidationError(f"Invalid JSON syntax: {exc}") from exc
    else:
        payload = data_or_raw

    if not isinstance(payload, dict):
        raise PokehubValidationError("Root JSON value must be an object.")

    # 1. Validate 'tags'
    if "tags" not in payload:
        raise PokehubValidationError("Missing required root field 'tags'.")
    tags = payload["tags"]
    if not isinstance(tags, dict):
        raise PokehubValidationError("Field 'tags' must be an object.")

    for required_tag in ("reglamento", "monotype", "modalidad"):
        if required_tag not in tags:
            raise PokehubValidationError(f"Missing required field 'tags.{required_tag}'.")

    if not is_non_empty_str(tags.get("reglamento")):
        raise PokehubValidationError("Field 'tags.reglamento' must be a non-empty string.")

    if "generacion" in tags and tags["generacion"] is not None:
        if not is_strict_int(tags["generacion"]):
            raise PokehubValidationError("Field 'tags.generacion' must be an integer or null.")

    if not is_strict_bool(tags.get("monotype")):
        raise PokehubValidationError("Field 'tags.monotype' must be a boolean.")

    if not is_non_empty_str(tags.get("modalidad")):
        raise PokehubValidationError("Field 'tags.modalidad' must be a non-empty string.")

    # 2. Validate 'equipo'
    if "equipo" not in payload:
        raise PokehubValidationError("Missing required root field 'equipo'.")
    equipo = payload["equipo"]
    if not isinstance(equipo, list):
        raise PokehubValidationError("Field 'equipo' must be an array of Pokémon objects.")
    if len(equipo) < 1:
        raise PokehubValidationError("Field 'equipo' must contain at least 1 Pokémon.")

    for idx, pokemon in enumerate(equipo):
        prefix = f"equipo[{idx}]"
        if not isinstance(pokemon, dict):
            raise PokehubValidationError(f"Element '{prefix}' must be an object.")

        # Required string fields
        for field_name in REQUIRED_POKEMON_STR_FIELDS:
            if field_name not in pokemon:
                raise PokehubValidationError(f"Missing required field '{prefix}.{field_name}'.")
            if not is_non_empty_str(pokemon[field_name]):
                raise PokehubValidationError(f"Field '{prefix}.{field_name}' must be a non-empty string.")

        # Optional nullable string fields
        for field_name in OPTIONAL_POKEMON_STR_FIELDS:
            if field_name in pokemon and pokemon[field_name] is not None:
                if not isinstance(pokemon[field_name], str):
                    raise PokehubValidationError(f"Field '{prefix}.{field_name}' must be a string or null.")

        # Optional nullable boolean field 'genero'
        if "genero" in pokemon and pokemon["genero"] is not None:
            if not is_strict_bool(pokemon["genero"]):
                raise PokehubValidationError(f"Field '{prefix}.genero' must be a boolean or null.")

        # Required boolean field 'shiny'
        if "shiny" not in pokemon:
            raise PokehubValidationError(f"Missing required field '{prefix}.shiny'.")
        if not is_strict_bool(pokemon["shiny"]):
            raise PokehubValidationError(f"Field '{prefix}.shiny' must be a boolean.")

        # Required array[string] field 'movimientos'
        if "movimientos" not in pokemon:
            raise PokehubValidationError(f"Missing required field '{prefix}.movimientos'.")
        movimientos = pokemon["movimientos"]
        if not isinstance(movimientos, list) or len(movimientos) < 1:
            raise PokehubValidationError(f"Field '{prefix}.movimientos' must be a non-empty array of strings.")
        for m_idx, move in enumerate(movimientos):
            if not is_non_empty_str(move):
                raise PokehubValidationError(f"Element '{prefix}.movimientos[{m_idx}]' must be a non-empty string.")

        # Required integer stat fields
        for stat_field in REQUIRED_POKEMON_STAT_FIELDS:
            if stat_field not in pokemon:
                raise PokehubValidationError(f"Missing required field '{prefix}.{stat_field}'.")
            if not is_strict_int(pokemon[stat_field]):
                raise PokehubValidationError(f"Field '{prefix}.{stat_field}' must be an integer.")

    return payload
