"""Common multi-format model import service (UVL and Pokéhub JSON)."""

import logging
import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Callable

from app.features.hubfile.github_importer import GitHubImportLimits, import_github_archive
from app.features.hubfile.zip_processor import (
    FileValidationResult,
    ProcessedZip,
    ZipBudget,
    ZipLimits,
    process_zip,
)

logger = logging.getLogger(__name__)

SKIP_REASON_MESSAGES = {
    "extension_not_selected": "File extension is not supported for the selected dataset format.",
    "outside_selected_folder": "File is outside the selected folder.",
}


@dataclass(frozen=True)
class FormatSpec:
    dataset_kind: str
    extensions: tuple[str, ...]
    validator: Callable[[Path], FileValidationResult]


@dataclass(frozen=True)
class ImportedFile:
    original_path: str
    relative_path: str
    dataset_kind: str
    stored_filename: str | None = None
    staged_path: str | None = None

    def to_dict(self) -> dict:
        return {
            "original_path": self.original_path,
            "relative_path": self.relative_path,
            "dataset_kind": self.dataset_kind,
            "stored_filename": self.stored_filename,
        }


@dataclass(frozen=True)
class RejectedFile:
    original_path: str
    relative_path: str
    dataset_kind: str
    diagnostics: tuple[dict, ...]

    @property
    def reason(self) -> str:
        return "; ".join(diag["message"] for diag in self.diagnostics if diag.get("message"))

    def to_dict(self) -> dict:
        return {
            "original_path": self.original_path,
            "relative_path": self.relative_path,
            "dataset_kind": self.dataset_kind,
            "reason": self.reason,
            "diagnostics": list(self.diagnostics),
        }


@dataclass(frozen=True)
class SkippedFile:
    original_path: str
    code: str
    reason: str

    def to_dict(self) -> dict:
        return {
            "original_path": self.original_path,
            "code": self.code,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class ImportBatchResult:
    source: str
    dataset_kind: str
    imported: tuple[ImportedFile, ...] = ()
    rejected: tuple[RejectedFile, ...] = ()
    skipped: tuple[SkippedFile, ...] = ()
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "source": self.source,
            "dataset_kind": self.dataset_kind,
            "imported": [item.to_dict() for item in self.imported],
            "rejected": [item.to_dict() for item in self.rejected],
            "skipped": [item.to_dict() for item in self.skipped],
            "summary": {
                "imported_count": len(self.imported),
                "rejected_count": len(self.rejected),
                "skipped_count": len(self.skipped),
            },
            **self.metadata,
        }


def _validate_uvl_lazy(path: Path) -> FileValidationResult:
    from app.features.flamapy.uvl_validator import validate_uvl

    return validate_uvl(path)


def _validate_json_lazy(path: Path) -> FileValidationResult:
    from app.features.pokehub.validators import validate_json

    return validate_json(path)


def _validate_multiformat(path: Path) -> FileValidationResult:
    suffix = path.suffix.lower()
    if suffix == ".json":
        return _validate_json_lazy(path)
    if suffix == ".uvl":
        return _validate_uvl_lazy(path)
    from app.features.pokehub.validators import JsonDiagnostic, JsonValidationResult

    return JsonValidationResult((JsonDiagnostic("unsupported_extension", f"Unsupported file extension: {suffix}"),))


def _kind_for_path(path_str: str, default_kind: str) -> str:
    if default_kind != "auto":
        return default_kind
    lower = path_str.lower()
    if lower.endswith(".json"):
        return "pokehub"
    if lower.endswith(".uvl"):
        return "uvl"
    return default_kind


def resolve_format(dataset_kind: str | None) -> FormatSpec:
    """Resolve ``dataset_kind`` into its extensions and validator contract."""
    normalized = (dataset_kind or "uvl").strip().lower()
    if normalized == "uvl":
        return FormatSpec(dataset_kind="uvl", extensions=(".uvl",), validator=_validate_uvl_lazy)
    if normalized in {"pokehub", "json"}:
        return FormatSpec(dataset_kind="pokehub", extensions=(".json",), validator=_validate_json_lazy)
    if normalized in {"auto", "all"}:
        return FormatSpec(dataset_kind="auto", extensions=(".uvl", ".json"), validator=_validate_multiformat)
    raise ValueError(f"Unsupported dataset kind: '{dataset_kind}'. Expected 'uvl', 'pokehub', or 'auto'.")


def _serialize_diagnostics(diagnostics) -> tuple[dict, ...]:
    serialized = []
    for diag in diagnostics:
        entry = {"code": diag.code, "message": diag.message}
        line = getattr(diag, "line", None)
        column = getattr(diag, "column", None)
        field_name = getattr(diag, "field", None)
        if line is not None:
            entry["line"] = line
        if column is not None:
            entry["column"] = column
        if field_name is not None:
            entry["field"] = field_name
        serialized.append(entry)
    return tuple(serialized)


def _stage_processed_zip(
    processed: ProcessedZip,
    *,
    source: str,
    dataset_kind: str,
    dest_dir: str | Path | None = None,
    preserve_tree: bool = False,
    metadata: dict | None = None,
) -> ImportBatchResult:
    """Copy accepted candidates into ``dest_dir`` (if given) and build a unified ``ImportBatchResult``."""
    imported_items: list[ImportedFile] = []
    created_paths: list[Path] = []
    dest_root = Path(dest_dir).resolve() if dest_dir is not None else None

    try:
        if dest_root is not None:
            dest_root.mkdir(parents=True, exist_ok=True)

        for candidate in processed.accepted:
            item_kind = _kind_for_path(candidate.relative_path.as_posix(), dataset_kind)
            stored_filename: str | None = None
            staged_path: str | None = None

            if dest_root is not None:
                if preserve_tree:
                    target = dest_root.joinpath(*candidate.relative_path.parts)
                    if not target.resolve().is_relative_to(dest_root):
                        raise ValueError(f"Unsafe staging destination for {candidate.relative_path}")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    stored_filename = candidate.relative_path.as_posix()
                else:
                    stored_filename = f"{uuid.uuid4()}_{candidate.relative_path.name}"
                    target = dest_root / stored_filename

                with candidate.local_path.open("rb") as src, target.open("xb") as dst:
                    created_paths.append(target)
                    shutil.copyfileobj(src, dst)
                staged_path = str(target)

            imported_items.append(
                ImportedFile(
                    original_path=candidate.original_path.as_posix(),
                    relative_path=candidate.relative_path.as_posix(),
                    dataset_kind=item_kind,
                    stored_filename=stored_filename,
                    staged_path=staged_path,
                )
            )
    except BaseException:
        for created in created_paths:
            try:
                created.unlink(missing_ok=True)
            except OSError:
                pass
        raise

    rejected_items = tuple(
        RejectedFile(
            original_path=item.original_path.as_posix(),
            relative_path=item.relative_path.as_posix(),
            dataset_kind=_kind_for_path(item.relative_path.as_posix(), dataset_kind),
            diagnostics=_serialize_diagnostics(item.diagnostics),
        )
        for item in processed.rejected
    )

    skipped_items = tuple(
        SkippedFile(
            original_path=item.original_path.as_posix(),
            code=item.code,
            reason=SKIP_REASON_MESSAGES.get(item.code, item.code),
        )
        for item in processed.omitted
    )

    return ImportBatchResult(
        source=source,
        dataset_kind=dataset_kind,
        imported=tuple(imported_items),
        rejected=rejected_items,
        skipped=skipped_items,
        metadata=metadata or {},
    )


class ModelImportService:
    """Format-agnostic orchestrator for importing UVL and Pokéhub JSON models from GitHub or ZIPs."""

    def import_from_github(
        self,
        repo_url: str,
        *,
        dataset_kind: str = "uvl",
        branch: str | None = None,
        folder: str | None = None,
        dest_dir: str | Path | None = None,
        preserve_tree: bool = False,
        limits: GitHubImportLimits | None = None,
        budget: ZipBudget | None = None,
    ) -> ImportBatchResult:
        spec = resolve_format(dataset_kind)
        effective_limits = limits or GitHubImportLimits()

        with import_github_archive(
            repo_url,
            extensions=spec.extensions,
            validator=spec.validator,
            branch=branch,
            folder=folder,
            limits=effective_limits,
            budget=budget,
        ) as (ref, processed):
            return _stage_processed_zip(
                processed,
                source="github",
                dataset_kind=spec.dataset_kind,
                dest_dir=dest_dir,
                preserve_tree=preserve_tree,
                metadata={
                    "repository": ref.canonical_url,
                    "branch": ref.branch,
                    "folder": ref.folder,
                },
            )

    def import_zip(
        self,
        source: str | Path | BinaryIO,
        *,
        dataset_kind: str = "uvl",
        folder: str | None = None,
        strip_wrapper: bool = True,
        dest_dir: str | Path | None = None,
        preserve_tree: bool = False,
        limits: ZipLimits | None = None,
        budget: ZipBudget | None = None,
    ) -> ImportBatchResult:
        spec = resolve_format(dataset_kind)
        effective_limits = limits or ZipLimits()

        with process_zip(
            source,
            extensions=spec.extensions,
            validator=spec.validator,
            folder=folder,
            strip_wrapper=strip_wrapper,
            limits=effective_limits,
            budget=budget,
        ) as processed:
            return _stage_processed_zip(
                processed,
                source="zip",
                dataset_kind=spec.dataset_kind,
                dest_dir=dest_dir,
                preserve_tree=preserve_tree,
                metadata={"folder": folder},
            )
