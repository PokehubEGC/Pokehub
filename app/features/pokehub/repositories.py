from splent_framework.repositories.BaseRepository import BaseRepository

from app.features.pokehub.models import PokehubDataset, PokehubModel


class PokehubModelRepository(BaseRepository):
    def __init__(self):
        super().__init__(PokehubModel)

    def count_pokehub_models(self) -> int:
        return self.model.query.count()

    def get_by_hubfile_id(self, hubfile_id: int) -> PokehubModel | None:
        return self.model.query.filter_by(hubfile_id=hubfile_id).first()


class PokehubDatasetRepository(BaseRepository):
    def __init__(self):
        super().__init__(PokehubDataset)

    def count_pokehub_datasets(self) -> int:
        return self.model.query.filter_by(dataset_kind="pokehub").count()


PokehubRepository = PokehubModelRepository
