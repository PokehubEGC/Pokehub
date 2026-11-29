from unittest.mock import patch

import pytest

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def mock_elasticsearch(mocker):
    """/api/v1/search talks to a real Elasticsearch cluster via ElasticsearchService,
    and CI has no Elasticsearch service configured. Mock the low-level client the
    same way app/features/elasticsearch/tests/test_search_filters.py does, so these
    tests exercise routing/parameter handling without a live cluster."""
    mock_es_class = mocker.patch("app.features.elasticsearch.services.Elasticsearch")
    mock_es = mocker.MagicMock()
    mock_es_class.return_value = mock_es
    mock_es.search.return_value = {"hits": {"hits": [], "total": {"value": 0}}}
    return mock_es


class TestExploreRoutes:
    """Tests for explore routes and parameter handling"""

    def test_api_search_returns_json(self, test_client):
        """Test that /api/v1/search returns valid JSON"""
        response = test_client.get("/api/v1/search")
        assert response.status_code == 200
        assert response.content_type == "application/json"

    def test_api_search_returns_required_fields(self, test_client):
        """Test that response contains required fields"""
        response = test_client.get("/api/v1/search")
        data = response.get_json()
        assert "results" in data
        assert "total" in data
        assert "page" in data
        assert "size" in data

    def test_author_parameter_forwarded(self, test_client):
        """Test that author parameter is parsed and forwarded to search service"""
        with patch("app.features.elasticsearch.services.ElasticsearchService.search", return_value=([], 0)) as spy:
            response = test_client.get("/api/v1/search?author=Jane+Doe")
        assert response.status_code == 200
        assert spy.call_args.kwargs["author"] == "Jane Doe"

    def test_tags_parameter_supports_comma_and_repeated_params(self, test_client):
        """Test that tags parameter supports both comma-separated and repeated query params"""
        with patch("app.features.elasticsearch.services.ElasticsearchService.search", return_value=([], 0)) as spy:
            response = test_client.get("/api/v1/search?tags=uvl,spl&tags=iot")
        assert response.status_code == 200
        assert spy.call_args.kwargs["tags"] == ["uvl", "spl", "iot"]

    def test_date_range_parameters_forwarded(self, test_client):
        """Test that date_from and date_to parameters are forwarded"""
        with patch("app.features.elasticsearch.services.ElasticsearchService.search", return_value=([], 0)) as spy:
            response = test_client.get("/api/v1/search?date_from=2024-01-01&date_to=2024-12-31")
        assert response.status_code == 200
        assert spy.call_args.kwargs["date_from"] == "2024-01-01"
        assert spy.call_args.kwargs["date_to"] == "2024-12-31"

    def test_publication_type_parameter_forwarded(self, test_client):
        """Test that publication_type parameter is forwarded"""
        with patch("app.features.elasticsearch.services.ElasticsearchService.search", return_value=([], 0)) as spy:
            response = test_client.get("/api/v1/search?publication_type=conferencepaper")
        assert response.status_code == 200
        assert spy.call_args.kwargs["publication_type"] == "conferencepaper"

    def test_features_min_parameter_accepted(self, test_client):
        """Test that features_min parameter is accepted without error"""
        response = test_client.get("/api/v1/search?features_min=10")
        assert response.status_code == 200

    def test_features_max_parameter_accepted(self, test_client):
        """Test that features_max parameter is accepted without error"""
        response = test_client.get("/api/v1/search?features_max=100")
        assert response.status_code == 200

    def test_models_min_parameter_accepted(self, test_client):
        """Test that models_min parameter is accepted without error"""
        response = test_client.get("/api/v1/search?models_min=1")
        assert response.status_code == 200

    def test_models_max_parameter_accepted(self, test_client):
        """Test that models_max parameter is accepted without error"""
        response = test_client.get("/api/v1/search?models_max=20")
        assert response.status_code == 200

    def test_year_parameter_accepted(self, test_client):
        """Test that year parameter is accepted"""
        response = test_client.get("/api/v1/search?year=2023")
        assert response.status_code == 200

    def test_only_with_authors_true_accepted(self, test_client):
        """Test that only_with_authors=true is accepted"""
        response = test_client.get("/api/v1/search?only_with_authors=true")
        assert response.status_code == 200

    def test_only_with_authors_false_accepted(self, test_client):
        """Test that only_with_authors=false is accepted"""
        response = test_client.get("/api/v1/search?only_with_authors=false")
        assert response.status_code == 200

    def test_combined_filters(self, test_client):
        """Test that multiple filters work together and are forwarded accurately"""
        with patch("app.features.elasticsearch.services.ElasticsearchService.search", return_value=([], 0)) as spy:
            response = test_client.get(
                "/api/v1/search?q=spl&author=Seville&tags=uvl,iot&date_from=2024-01-01&date_to=2025-01-01"
                "&publication_type=article&features_min=5&features_max=50&models_min=1&models_max=10"
                "&year=2024&only_with_authors=true&sorting=oldest"
            )
        assert response.status_code == 200
        data = response.get_json()
        assert isinstance(data["results"], list)
        assert spy.call_args.kwargs == {
            "query": "spl",
            "publication_type": "article",
            "sorting": "oldest",
            "tags": ["uvl", "iot"],
            "author": "Seville",
            "date_from": "2024-01-01",
            "date_to": "2025-01-01",
            "features_min": 5,
            "features_max": 50,
            "models_min": 1,
            "models_max": 10,
            "year": 2024,
            "only_with_authors": True,
            "page": 1,
            "size": 10,
        }

    def test_multiple_filters_simultaneously(self, test_client):
        """Test that multiple filters can be used together"""
        response = test_client.get("/api/v1/search?features_min=1&models_max=20&year=2023")
        assert response.status_code == 200

    def test_pagination_with_filters(self, test_client):
        """Test that pagination works with filters"""
        response = test_client.get("/api/v1/search?page=1&size=10&features_min=1")
        assert response.status_code == 200
        data = response.get_json()
        assert data["page"] == 1
        assert data["size"] == 10

    def test_sorting_with_filters(self, test_client):
        """Test that sorting parameter works with filters"""
        response = test_client.get("/api/v1/search?sorting=newest&features_min=1")
        assert response.status_code == 200

    def test_query_text_with_filters(self, test_client):
        """Test that text search works combined with filters"""
        response = test_client.get("/api/v1/search?q=test&features_min=1&features_max=100")
        assert response.status_code == 200


class TestInvalidRanges:
    def test_features_min_greater_than_max_is_rejected(self, test_client):
        response = test_client.get("/api/v1/search?features_min=10&features_max=5")
        assert response.status_code == 400
        assert "features" in response.get_json()["error"]

    def test_models_min_greater_than_max_is_rejected(self, test_client):
        response = test_client.get("/api/v1/search?models_min=10&models_max=5")
        assert response.status_code == 400
