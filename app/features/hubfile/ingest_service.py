import hashlib
import re
import shutil
import tempfile
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from app.features.flamapy.uvl_validator import validate_uvl
from app.features.hubfile.zip_processor import ZipBudget, process_zip
from app.features.pokehub.validators import validate_json

UUID_PREFIX_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}_")

DEFAULT_VALIDATORS = {".uvl": validate_uvl, ".json": validate_json}


@dataclass
class IngestItem:
    filename: str
    relative_path: str
    format: str


@dataclass
class RejectedItem:
    filename: str
    reason: str
    diagnostics: list[dict] = field(default_factory=list)


@dataclass
class IngestResult:
    stage_path: str | None
    staged_paths: list[str]
    imported: list[IngestItem]
    rejected: list[RejectedItem]

    def to_dict(self) -> dict:
        return {
            "imported": [
                {
                    "filename": item.filename,
                    "relative_path": item.relative_path,
                    "format": item.format,
                }
                for item in self.imported
            ],
            "rejected": [
                {
                    "filename": item.filename,
                    "reason": item.reason,
                    "diagnostics": item.diagnostics,
                }
                for item in self.rejected
            ],
        }


class CommonIngestService:

    def __init__(self, logger, validators: dict | None = None):
        self.logger = logger
        self.validators = validators if validators is not None else DEFAULT_VALIDATORS

    @staticmethod
    def _strip_uuid_prefix(name: str) -> str:
        return UUID_PREFIX_RE.sub("", name)

    @staticmethod
    def _format_diagnostics(diagnostics) -> tuple[str, list[dict]]:
        serialized = [
            {
                "code": getattr(d, "code", "validation_error"),
                "message": getattr(d, "message", str(d)),
                "line": getattr(d, "line", None),
                "column": getattr(d, "column", None),
            }
            for d in diagnostics
        ]
        reason = " ".join(item["message"] for item in serialized) or "Error de validaciÃ³n."
        return reason, serialized

    def ingest_from_temp_folder(self, temp_root: str) -> IngestResult:
        root = Path(temp_root)
        root.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix="_ingest_stage_", dir=root))

        seen = set()
        folders = {}
        files = set()
        staged_paths: list[str] = []
        imported: list[IngestItem] = []
        rejected: list[RejectedItem] = []
        budget = ZipBudget()
        supported_extensions = set(self.validators.keys())

        def stage_file(source: Path, relative: Path) -> str:
            ext = relative.suffix.lower()
            relative = relative.with_suffix(ext)
            with source.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            key_parts = tuple(unicodedata.normalize("NFC", part).casefold() for part in relative.parts)
            identity = (key_parts, digest)
            if identity in seen:
                return relative.as_posix()

            parent = stage
            for index, name in enumerate(relative.parts[:-1], start=1):
                key = key_parts[:index]
                if key in files:
                    raise ValueError(f"Conflicto entre archivo y directorio en modelos: {relative.as_posix()}")
                parent = folders.setdefault(key, parent / name)
            if key_parts in folders:
                raise ValueError(f"Conflicto entre archivo y directorio en modelos: {relative.as_posix()}")

            parent.mkdir(parents=True, exist_ok=True)
            index = 0
            name = relative.name
            key = key_parts
            while key in files or key in folders:
                index += 1
                suffix = f"_{digest[:8]}" if index == 1 else f"_{digest[:8]}_{index}"
                name = relative.with_stem(relative.stem + suffix).name
                key = (*key_parts[:-1], unicodedata.normalize("NFC", name).casefold())

            target = parent / name
            output = target.open("xb")
            seen.add(identity)
            files.add(key)
            with output, source.open("rb") as stream:
                shutil.copyfileobj(stream, output)
            staged_paths.append(str(target))
            return (relative.parent / name).as_posix() if relative.parent != Path(".") else name

        try:
            for source in sorted(root.rglob("*")):
                first = source.relative_to(root).parts[0]
                if first in {"_uvl_stage", "_extracted_zips"} or first.startswith(("_uvl_stage_", "_ingest_stage_")):
                    continue
                if not source.is_file():
                    continue

                ext = source.suffix.lower()
                if ext == ".zip":
                    continue

                clean_name = self._strip_uuid_prefix(source.name)
                if ext not in supported_extensions:
                    expected = ", ".join(sorted(supported_extensions))
                    reason = f"Unsupported file format '{ext or 'unknown'}' for this dataset (expected: {expected})."
                    rejected.append(
                        RejectedItem(
                            filename=clean_name,
                            reason=reason,
                            diagnostics=[
                                {"code": "unsupported_format", "message": reason, "line": None, "column": None}
                            ],
                        )
                    )
                    continue

                validation = self.validators[ext](source)

                if not validation.accepted:
                    reason, diagnostics = self._format_diagnostics(validation.diagnostics)
                    rejected.append(RejectedItem(filename=clean_name, reason=reason, diagnostics=diagnostics))
                    continue

                final_rel = stage_file(source, Path(clean_name))
                imported.append(
                    IngestItem(
                        filename=clean_name,
                        relative_path=final_rel,
                        format=ext.lstrip("."),
                    )
                )

            for archive in sorted(root.iterdir()):
                if not archive.is_file() or archive.suffix.lower() != ".zip":
                    continue

                with process_zip(
                    archive,
                    extensions=supported_extensions,
                    validator=lambda path: self.validators[path.suffix.lower()](path),
                    strip_wrapper=True,
                    budget=budget,
                ) as result:
                    for candidate in result.accepted:
                        rel_path = Path(candidate.relative_path)
                        final_rel = stage_file(candidate.local_path, rel_path)
                        imported.append(
                            IngestItem(
                                filename=rel_path.name,
                                relative_path=final_rel,
                                format=rel_path.suffix.lower().lstrip("."),
                            )
                        )
                    for failure in result.rejected:
                        reason, diagnostics = self._format_diagnostics(failure.diagnostics)
                        rejected.append(
                            RejectedItem(
                                filename=str(failure.original_path),
                                reason=reason,
                                diagnostics=diagnostics,
                            )
                        )
                    for omitted in result.omitted:
                        if omitted.code == "extension_not_selected":
                            expected = ", ".join(sorted(supported_extensions))
                            ext = omitted.original_path.suffix.lower()
                            reason = f"Unsupported file format '{ext or 'unknown'}' inside ZIP (expected: {expected})."
                            rejected.append(
                                RejectedItem(
                                    filename=str(omitted.original_path),
                                    reason=reason,
                                    diagnostics=[
                                        {"code": "unsupported_format", "message": reason, "line": None, "column": None}
                                    ],
                                )
                            )

            if not staged_paths:
                shutil.rmtree(stage, ignore_errors=True)
                return IngestResult(stage_path=None, staged_paths=[], imported=[], rejected=rejected)

            self.logger.info(
                "[INGEST] Modelos preparados: %s importados, %s rechazados",
                len(staged_paths),
                len(rejected),
            )
            return IngestResult(
                stage_path=str(stage),
                staged_paths=sorted(staged_paths),
                imported=imported,
                rejected=rejected,
            )
        except BaseException as error:
            try:
                shutil.rmtree(stage)
            except Exception:
                error.add_note("Error al limpiar el directorio temporal de ingesta.")
            raise
