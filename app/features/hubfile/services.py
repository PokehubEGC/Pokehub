import hashlib
import os
import re
import shutil
import tempfile
import unicodedata
import uuid
from pathlib import Path

from flask import request
from flask_login import current_user
from splent_framework.services.BaseService import BaseService

from app.features.auth.models import User
from app.features.dataset.models import DataSet
from app.features.flamapy.uvl_validator import validate_uvl
from app.features.hubfile.models import Hubfile, HubfileViewRecord
from app.features.hubfile.repositories import (
    HubfileDownloadRecordRepository,
    HubfileRepository,
    HubfileViewRecordRepository,
)
from app.features.hubfile.zip_processor import ZipBudget, process_zip
from app.features.statistics.services import StatisticsService

UUID_PREFIX_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}_")


class HubfileService(BaseService):
    def __init__(self):
        super().__init__(HubfileRepository())
        self.hubfile_view_record_repository = HubfileViewRecordRepository()
        self.hubfile_download_record_repository = HubfileDownloadRecordRepository()

    def get_owner_user_by_hubfile(self, hubfile: Hubfile) -> User:
        return self.repository.get_owner_user_by_hubfile(hubfile)

    def get_dataset_by_hubfile(self, hubfile: Hubfile) -> DataSet:
        return self.repository.get_dataset_by_hubfile(hubfile)

    def get_path_by_hubfile(self, hubfile: Hubfile) -> str:

        hubfile_user = self.get_owner_user_by_hubfile(hubfile)
        hubfile_dataset = self.get_dataset_by_hubfile(hubfile)
        working_dir = os.getenv("WORKING_DIR")

        path = os.path.join(
            working_dir,
            "uploads",
            f"user_{hubfile_user.id}",
            f"dataset_{hubfile_dataset.id}",
            "uvl",
            *(hubfile.directory_path.split("/") if hubfile.directory_path else ()),
            hubfile.name,
        )

        return path

    def get_by_ids(self, ids: list[int]) -> list[Hubfile]:
        return self.repository.get_by_ids(ids)

    def create_from_file(
        self, feature_model_id: int, dataset_id: int, filepath: str, directory_path: str = ""
    ) -> Hubfile:
        """Create a Hubfile from a .uvl file already placed in the destination directory.

        Args:
            feature_model_id (int): ID of the FeatureModel the file belongs to.
            dataset_id (int): ID of the dataset (container) the file belongs to.
            filepath (str): Full path to the UVL file.
            directory_path (str): POSIX relative folder inside the dataset's uvl
                tree ("" for the root).

        Returns:
            Hubfile: The created instance.
        """
        if not os.path.isfile(filepath):
            raise FileNotFoundError(f"File not found: {filepath}")

        return self.repository.create(
            commit=False,
            feature_model_id=feature_model_id,
            dataset_id=dataset_id,
            name=os.path.basename(filepath),
            directory_path=directory_path,
            size=os.path.getsize(filepath),
            checksum=self._calculate_checksum(filepath),
        )

    @staticmethod
    def _calculate_checksum(filepath: str) -> str:
        """Compute the SHA256 hash of the file."""
        sha256 = hashlib.sha256()
        with open(filepath, "rb") as f:
            for chunk in iter(lambda: f.read(4096), b""):
                sha256.update(chunk)
        return sha256.hexdigest()

    def get_hubfile_url(self, hubfile: Hubfile) -> str:
        dataset = self.get_dataset_by_hubfile(hubfile)
        ds_meta = dataset.ds_meta_data
        if not ds_meta or not ds_meta.dataset_doi:
            return None

        path = f"/doi/{ds_meta.dataset_doi}/files/{hubfile.name}"

        return path

    def clear_temp(self):
        """Wipe and recreate the current user's temp folder. Raises on I/O error;
        the route maps the outcome to an HTTP response."""
        temp_folder = current_user.temp_folder()
        if os.path.exists(temp_folder):
            shutil.rmtree(temp_folder, ignore_errors=True)
        os.makedirs(temp_folder, exist_ok=True)


class HubfileDownloadRecordService(BaseService):
    def __init__(self):
        super().__init__(HubfileDownloadRecordRepository())
        self.statistics_service = StatisticsService()

    def the_record_exists(self, hubfile: Hubfile, user_cookie: str):
        return self.repository.the_record_exists(hubfile, user_cookie)

    def create_cookie(self, hubfile: Hubfile) -> str:
        return self.record_downloads([hubfile])

    def record_downloads(self, hubfiles: list[Hubfile], *, commit: bool = True) -> str:
        user_cookie = request.cookies.get("file_download_cookie") or str(uuid.uuid4())
        new_count = 0
        for hubfile in hubfiles:
            if not self.the_record_exists(hubfile, user_cookie):
                self.repository.create_new_record(hubfile, user_cookie, commit=False)
                new_count += 1

        if new_count:
            self.statistics_service.increment_feature_models_downloaded(new_count, commit=commit)
        return user_cookie


class HubfileViewRecordService(BaseService):
    def __init__(self):
        super().__init__(HubfileViewRecordRepository())
        self.statistics_service = StatisticsService()

    def the_record_exists(self, hubfile: Hubfile, user_cookie: str):
        return self.repository.the_record_exists(hubfile=hubfile, user_cookie=user_cookie)

    def create_new_record(self, hubfile: Hubfile, user_cookie: str) -> HubfileViewRecord:
        return self.repository.create_new_record(hubfile=hubfile, user_cookie=user_cookie)

    def create_cookie(self, hubfile: Hubfile) -> str:
        user_cookie = request.cookies.get("file_view_cookie")
        if not user_cookie:
            user_cookie = str(uuid.uuid4())

        existing = self.the_record_exists(hubfile=hubfile, user_cookie=user_cookie)
        if not existing:
            self.create_new_record(hubfile=hubfile, user_cookie=user_cookie)
            self.statistics_service.increment_feature_models_viewed()

        return user_cookie


class UploadIngestService:
    """Stage loose UVLs and validated ZIP models for the legacy dataset creator."""

    def __init__(self, logger):
        self.logger = logger

    def _strip_uuid_prefix(self, name: str) -> str:
        return UUID_PREFIX_RE.sub("", name)

    def prepare_uvls(self, temp_root: str) -> tuple[str, list[str]]:
        """Return a stage containing only persistable files. The caller owns cleanup.

        The legacy caller has no partial-import confirmation. Inspect every ZIP
        candidate, then discard the whole stage if any model was rejected.
        """
        root = Path(temp_root)
        root.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix="_uvl_stage_", dir=root))
        seen = set()
        folders = {}
        files = set()
        staged = []
        rejected = []
        budget = ZipBudget()

        def stage_file(source: Path, relative: Path) -> None:
            # The downstream walker requires a lower-case .uvl suffix.
            relative = relative.with_suffix(".uvl")
            with source.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            key_parts = tuple(unicodedata.normalize("NFC", part).casefold() for part in relative.parts)
            identity = (key_parts, digest)
            if identity in seen:
                return

            parent = stage
            for index, name in enumerate(relative.parts[:-1], start=1):
                key = key_parts[:index]
                if key in files:
                    raise ValueError(f"Conflicting file and directory in staged models: {relative.as_posix()}")
                parent = folders.setdefault(key, parent / name)
            if key_parts in folders:
                raise ValueError(f"Conflicting file and directory in staged models: {relative.as_posix()}")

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
            staged.append(str(target))

        try:
            for source in sorted(root.rglob("*")):
                first = source.relative_to(root).parts[0]
                if first in {"_uvl_stage", "_extracted_zips"} or first.startswith("_uvl_stage_"):
                    continue
                if source.is_file() and source.suffix.lower() == ".uvl":
                    stage_file(source, Path(self._strip_uuid_prefix(source.name)))

            for archive in sorted(root.iterdir()):
                if not archive.is_file() or archive.suffix.lower() != ".zip":
                    continue
                with process_zip(
                    archive, extensions={".uvl"}, validator=validate_uvl, strip_wrapper=True, budget=budget
                ) as result:
                    for candidate in result.accepted:
                        stage_file(candidate.local_path, Path(candidate.relative_path))
                    for failure in result.rejected:
                        reasons = " ".join(diagnostic.message for diagnostic in failure.diagnostics)
                        rejected.append(f"{failure.original_path}: {reasons}")

            if rejected:
                raise ValueError("ZIP contains rejected UVL models. " + "; ".join(rejected))
            if not staged:
                raise ValueError("No .uvl files were found after processing the uploaded zips and loose files.")
            self.logger.info("[INGEST] UVLs staged: %s", len(staged))
            return str(stage), sorted(staged)
        except BaseException as error:
            try:
                shutil.rmtree(stage)
            except Exception:
                error.add_note("UVL staging directory cleanup also failed.")
            raise
