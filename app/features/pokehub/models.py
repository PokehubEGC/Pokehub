from typing import List

from app import db
from app.features.dataset.models import BaseDataset


class PokehubModel(db.Model):
    """Domain model representing one validated Pokémon team JSON file inside a PokehubDataset.

    The foreign key ``hubfile_id`` points from this domain table to ``hubfiles.id``
    so the core ``hubfiles`` table remains decoupled from Pokéhub specifics.
    """

    __tablename__ = "pokehub_model"

    id = db.Column(db.Integer, primary_key=True)
    dataset_id = db.Column(db.Integer, db.ForeignKey("datasets.id", ondelete="CASCADE"), nullable=False, index=True)
    hubfile_id = db.Column(
        db.Integer,
        db.ForeignKey("hubfiles.id", ondelete="CASCADE"),
        nullable=True,
        unique=True,
        index=True,
    )
    reglamento = db.Column(db.String(120), nullable=False, default="")
    generacion = db.Column(db.Integer, nullable=True)
    monotype = db.Column(db.Boolean, nullable=False, default=False)
    modalidad = db.Column(db.String(120), nullable=False, default="")
    pokemon_count = db.Column(db.Integer, nullable=False, default=0)

    dataset = db.relationship(
        "PokehubDataset",
        back_populates="pokehub_models",
        foreign_keys=[dataset_id],
    )
    hubfile = db.relationship(
        "Hubfile",
        backref=db.backref("pokehub_model", uselist=False, cascade="all, delete-orphan"),
        foreign_keys=[hubfile_id],
    )

    @property
    def hubfiles(self) -> list:
        """Compatibility accessor matching FeatureModel.hubfiles for generic indexing loops."""
        return [self.hubfile] if self.hubfile is not None else []

    def __repr__(self):
        return f"PokehubModel<{self.id}>"


class PokehubDataset(BaseDataset):
    """Dataset subclass for Pokémon team JSON datasets (Pokéhub)."""

    __mapper_args__ = {
        "polymorphic_identity": "pokehub",
    }

    pokehub_models = db.relationship(
        "PokehubModel",
        back_populates="dataset",
        cascade="all, delete-orphan",
        lazy=True,
        foreign_keys="PokehubModel.dataset_id",
    )

    def storage_subdirectory(self) -> str:
        return "json"

    def allowed_extension(self) -> str:
        return ".json"

    def available_download_formats(self) -> tuple[str, ...]:
        return ("json",)

    def download_format_choices(self) -> list[tuple[str, str]]:
        return [("json", "JSON")]

    def file_type_label(self) -> str:
        return "JSON file"

    def item_label(self, count: int | None = None) -> str:
        n = self.get_files_count() if count is None else count
        return "team" if n == 1 else "teams"

    def detail_panel_template(self) -> str:
        return "pokehub/_pokehub_workbench.html"

    def domain_items(self) -> list:
        return list(self.pokehub_models)

    def files(self) -> List[any]:
        if self.pokehub_models:
            return [pm.hubfile for pm in self.pokehub_models if pm.hubfile is not None]
        return list(getattr(self, "hubfiles", []) or [])

    def validate_replacement_file(self, file_storage) -> None:
        from app.features.dataset.services import DatasetMetadataValidationError
        from app.features.pokehub.validators import validate_pokehub_json

        ext = self.allowed_extension()
        if not (file_storage and file_storage.filename and file_storage.filename.lower().endswith(ext)):
            raise DatasetMetadataValidationError(f"A {ext} file is required.")

        raw = file_storage.read()
        file_storage.stream.seek(0)
        validate_pokehub_json(raw)

    def attach_version_file(self, stage_dir: str) -> list:
        from app.features.pokehub.services import PokehubService

        return PokehubService().create_from_json_files(self, base_dir=stage_dir)

    def on_hubfile_replaced(self, hubfile, dest_path: str) -> None:
        from app.features.pokehub.services import PokehubService

        PokehubService().update_model_from_file(self, hubfile, dest_path)


JsonDataset = PokehubDataset
