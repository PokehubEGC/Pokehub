from unittest.mock import MagicMock, patch

import pytest

from app.features.elasticsearch.services import ElasticsearchService

pytestmark = pytest.mark.unit


class TestSearchFilters:
    """Tests for filter functionality in ElasticsearchService"""

    @staticmethod
    def _setup_service(mock_es_class):
        mock_es = MagicMock()
        mock_es_class.return_value = mock_es
        mock_es.search.return_value = {"hits": {"hits": [], "total": {"value": 0}}}
        return ElasticsearchService(), mock_es

    @staticmethod
    def _last_body(mock_es):
        assert mock_es.search.called
        return mock_es.search.call_args[1]["body"]

    @patch("app.features.elasticsearch.services.Elasticsearch")
    def test_search_with_features_min_filter(self, mock_es_class):
        """Test that features_min parameter adds correct range filter"""
        service, mock_es = self._setup_service(mock_es_class)
        service.search(query="", features_min=10)

        filters = self._last_body(mock_es)["query"]["bool"]["filter"]
        assert {"range": {"number_of_features": {"gte": 10}}} in filters

    @patch("app.features.elasticsearch.services.Elasticsearch")
    def test_search_with_features_max_filter(self, mock_es_class):
        """Test that features_max parameter adds correct range filter"""
        service, mock_es = self._setup_service(mock_es_class)
        service.search(query="", features_max=100)

        filters = self._last_body(mock_es)["query"]["bool"]["filter"]
        assert {"range": {"number_of_features": {"lte": 100}}} in filters

    @patch("app.features.elasticsearch.services.Elasticsearch")
    def test_search_with_models_filter(self, mock_es_class):
        """Test that models_min/max parameters add correct range filter"""
        service, mock_es = self._setup_service(mock_es_class)
        service.search(query="", models_min=1, models_max=5)

        filters = self._last_body(mock_es)["query"]["bool"]["filter"]
        assert {"range": {"number_of_models": {"gte": 1, "lte": 5}}} in filters

    @patch("app.features.elasticsearch.services.Elasticsearch")
    def test_search_with_year_filter(self, mock_es_class):
        """Test that year parameter adds correct date range filter"""
        service, mock_es = self._setup_service(mock_es_class)
        service.search(query="", year=2023)

        filters = self._last_body(mock_es)["query"]["bool"]["filter"]
        assert {"range": {"created_at": {"gte": "2023-01-01T00:00:00Z", "lte": "2023-12-31T23:59:59Z"}}} in filters

    @patch("app.features.elasticsearch.services.Elasticsearch")
    def test_search_with_date_range_filter(self, mock_es_class):
        """Test that date_from and date_to add correct created_at range filter"""
        service, mock_es = self._setup_service(mock_es_class)
        service.search(query="", date_from="2024-01-15", date_to="2024-06-30")

        filters = self._last_body(mock_es)["query"]["bool"]["filter"]
        assert {"range": {"created_at": {"gte": "2024-01-15T00:00:00Z", "lte": "2024-06-30T23:59:59Z"}}} in filters

    @patch("app.features.elasticsearch.services.Elasticsearch")
    def test_search_with_only_date_from_or_date_to(self, mock_es_class):
        """Test single-sided date range bounds"""
        service, mock_es = self._setup_service(mock_es_class)
        service.search(query="", date_from="2024-03-01")
        filters = self._last_body(mock_es)["query"]["bool"]["filter"]
        assert {"range": {"created_at": {"gte": "2024-03-01T00:00:00Z"}}} in filters

        service.search(query="", date_to="2024-03-31")
        filters = self._last_body(mock_es)["query"]["bool"]["filter"]
        assert {"range": {"created_at": {"lte": "2024-03-31T23:59:59Z"}}} in filters

    @patch("app.features.elasticsearch.services.Elasticsearch")
    def test_search_with_author_name_filter(self, mock_es_class):
        """Test that author filter builds nested query covering name, affiliation, and ORCID"""
        service, mock_es = self._setup_service(mock_es_class)
        service.search(query="", author="Jane Doe")

        filters = self._last_body(mock_es)["query"]["bool"]["filter"]
        nested_filters = [f["nested"] for f in filters if "nested" in f]
        assert len(nested_filters) == 1
        assert nested_filters[0]["path"] == "authors"
        should = nested_filters[0]["query"]["bool"]["should"]
        assert {"match": {"authors.name": {"query": "Jane Doe", "operator": "and", "fuzziness": "AUTO"}}} in should
        assert {
            "match": {"authors.affiliation": {"query": "Jane Doe", "operator": "and", "fuzziness": "AUTO"}}
        } in should
        assert {"term": {"authors.orcid": {"value": "Jane Doe", "case_insensitive": True}}} in should

    @patch("app.features.elasticsearch.services.Elasticsearch")
    def test_search_with_author_affiliation_filter(self, mock_es_class):
        """Test that author affiliation search produces nested author filter"""
        service, mock_es = self._setup_service(mock_es_class)
        service.search(query="", author="University of Seville")

        filters = self._last_body(mock_es)["query"]["bool"]["filter"]
        nested = next(f["nested"] for f in filters if "nested" in f)
        should = nested["query"]["bool"]["should"]
        assert {
            "match": {
                "authors.affiliation": {"query": "University of Seville", "operator": "and", "fuzziness": "AUTO"}
            }
        } in should

    @patch("app.features.elasticsearch.services.Elasticsearch")
    def test_search_with_author_orcid_url_filter(self, mock_es_class):
        """Test that ORCID URL prefix is normalized in author filter"""
        service, mock_es = self._setup_service(mock_es_class)
        service.search(query="", author="https://orcid.org/0000-0002-1825-0097")

        filters = self._last_body(mock_es)["query"]["bool"]["filter"]
        nested = next(f["nested"] for f in filters if "nested" in f)
        should = nested["query"]["bool"]["should"]
        assert {"term": {"authors.orcid": {"value": "0000-0002-1825-0097", "case_insensitive": True}}} in should
        assert {"wildcard": {"authors.orcid": {"value": "*0000-0002-1825-0097*", "case_insensitive": True}}} in should

    @patch("app.features.elasticsearch.services.Elasticsearch")
    def test_search_with_blank_author_ignored(self, mock_es_class):
        """Test that whitespace-only author does not add nested filter"""
        service, mock_es = self._setup_service(mock_es_class)
        service.search(query="", author="   ")

        filters = self._last_body(mock_es)["query"]["bool"]["filter"]
        assert not any("nested" in f for f in filters)

    @patch("app.features.elasticsearch.services.Elasticsearch")
    def test_search_with_single_and_multiple_tags_filter(self, mock_es_class):
        """Test that tags filter supports multiple tags case-insensitively"""
        service, mock_es = self._setup_service(mock_es_class)
        service.search(query="", tags=["uvl", "automotive"])

        filters = self._last_body(mock_es)["query"]["bool"]["filter"]
        assert {
            "bool": {
                "should": [
                    {"term": {"tags.keyword": {"value": "uvl", "case_insensitive": True}}},
                    {"term": {"tags.keyword": {"value": "automotive", "case_insensitive": True}}},
                ],
                "minimum_should_match": 1,
            }
        } in filters

    @patch("app.features.elasticsearch.services.Elasticsearch")
    def test_search_with_comma_separated_tags_string(self, mock_es_class):
        """Test that tags passed as comma-separated string are split properly"""
        service, mock_es = self._setup_service(mock_es_class)
        service.search(query="", tags="spl, iot , ")

        filters = self._last_body(mock_es)["query"]["bool"]["filter"]
        assert {
            "bool": {
                "should": [
                    {"term": {"tags.keyword": {"value": "spl", "case_insensitive": True}}},
                    {"term": {"tags.keyword": {"value": "iot", "case_insensitive": True}}},
                ],
                "minimum_should_match": 1,
            }
        } in filters

    @patch("app.features.elasticsearch.services.Elasticsearch")
    def test_search_with_publication_type_filter(self, mock_es_class):
        """Test that publication_type adds term filter"""
        service, mock_es = self._setup_service(mock_es_class)
        service.search(query="", publication_type="article")

        filters = self._last_body(mock_es)["query"]["bool"]["filter"]
        assert {"term": {"publication_type.keyword": "article"}} in filters

    @patch("app.features.elasticsearch.services.Elasticsearch")
    def test_search_with_only_with_authors_filter(self, mock_es_class):
        """Test that only_with_authors parameter adds correct term filter"""
        service, mock_es = self._setup_service(mock_es_class)
        service.search(query="", only_with_authors=True)

        filters = self._last_body(mock_es)["query"]["bool"]["filter"]
        assert {"term": {"authors_is_anonymous": False}} in filters

    @patch("app.features.elasticsearch.services.Elasticsearch")
    def test_search_sorting_options(self, mock_es_class):
        """Test newest, oldest, and most_liked sorting clauses"""
        service, mock_es = self._setup_service(mock_es_class)

        service.search(query="", sorting="newest")
        assert self._last_body(mock_es)["sort"] == [{"created_at": {"order": "desc"}}]

        service.search(query="", sorting="oldest")
        assert self._last_body(mock_es)["sort"] == [{"created_at": {"order": "asc"}}]

        service.search(query="", sorting="most_liked")
        assert self._last_body(mock_es)["sort"] == [
            {"net_likes": {"order": "desc", "missing": "_last"}},
            {"created_at": {"order": "desc"}},
        ]

    @patch("app.features.elasticsearch.services.Elasticsearch")
    def test_search_with_author_and_tags_combination(self, mock_es_class):
        """Test combining author filter with multiple tags"""
        service, mock_es = self._setup_service(mock_es_class)
        service.search(query="", author="Alice", tags=["uvl", "spl"])

        filters = self._last_body(mock_es)["query"]["bool"]["filter"]
        assert any("nested" in f and f["nested"]["path"] == "authors" for f in filters)
        assert any("bool" in f and "tags.keyword" in str(f) for f in filters)

    @patch("app.features.elasticsearch.services.Elasticsearch")
    def test_search_with_all_filters_combined(self, mock_es_class):
        """Test that all filters work together"""
        service, mock_es = self._setup_service(mock_es_class)
        service.search(
            query="test",
            publication_type="conferencepaper",
            sorting="oldest",
            tags=["uvl", "benchmark"],
            author="0000-0002-1825-0097",
            date_from="2023-01-01",
            date_to="2025-12-31",
            features_min=5,
            features_max=100,
            models_min=1,
            models_max=10,
            year=2023,
            only_with_authors=True,
        )

        body = self._last_body(mock_es)
        assert "query" in body
        assert "bool" in body["query"]
        assert body["query"]["bool"]["must"][0]["multi_match"]["query"] == "test"
        assert body["sort"] == [{"created_at": {"order": "asc"}}]

        filters = body["query"]["bool"]["filter"]
        filters_str = str(filters)
        assert "publication_type.keyword" in filters_str
        assert "tags.keyword" in filters_str
        assert "authors.orcid" in filters_str
        assert "number_of_features" in filters_str
        assert "number_of_models" in filters_str
        assert "created_at" in filters_str
        assert "authors_is_anonymous" in filters_str

    @patch("app.features.elasticsearch.services.Elasticsearch")
    def test_search_with_only_min_values(self, mock_es_class):
        """Test that only minimum values work correctly"""
        service, mock_es = self._setup_service(mock_es_class)
        service.search(query="", features_min=10, models_min=1)

        filters = self._last_body(mock_es)["query"]["bool"]["filter"]
        assert {"range": {"number_of_features": {"gte": 10}}} in filters
        assert {"range": {"number_of_models": {"gte": 1}}} in filters

    @patch("app.features.elasticsearch.services.Elasticsearch")
    def test_search_with_only_max_values(self, mock_es_class):
        """Test that only maximum values work correctly"""
        service, mock_es = self._setup_service(mock_es_class)
        service.search(query="", features_max=50, models_max=10)

        filters = self._last_body(mock_es)["query"]["bool"]["filter"]
        assert {"range": {"number_of_features": {"lte": 50}}} in filters
        assert {"range": {"number_of_models": {"lte": 10}}} in filters

    @patch("app.features.elasticsearch.services.Elasticsearch")
    def test_search_with_none_filters(self, mock_es_class):
        """Test that None filter values don't add unnecessary filters"""
        service, mock_es = self._setup_service(mock_es_class)
        service.search(
            query="",
            author=None,
            tags=None,
            date_from=None,
            date_to=None,
            features_min=None,
            features_max=None,
            models_min=None,
            models_max=None,
        )

        filters = self._last_body(mock_es)["query"]["bool"]["filter"]
        assert filters == []
