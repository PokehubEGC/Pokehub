"""Unit tests for secure GitHub repository archive import (fully mocked, no network)."""

import io
import json
import shutil
import zipfile
from unittest.mock import patch

import pytest
import requests

from app.features.hubfile.github_importer import (
    GitHubImportError,
    GitHubImportLimits,
    build_zipball_url,
    import_github_archive,
    parse_github_url,
)
from app.features.hubfile.import_service import ModelImportService
from app.features.hubfile.zip_processor import ZipImportError, ZipLimits
from app.features.pokehub.validators import validate_json

pytestmark = pytest.mark.unit


def _valid_team_json(nombre: str = "Incineroar", reglamento: str = "VGC 2024 Reg G") -> bytes:
    payload = {
        "tags": {
            "reglamento": reglamento,
            "generacion": 9,
            "monotype": False,
            "modalidad": "Dobles",
        },
        "equipo": [
            {
                "nombre": nombre,
                "mote": "Tigre",
                "tipo1": "Fuego",
                "tipo2": "Siniestro",
                "genero": True,
                "naturaleza": "Firme",
                "habilidad": "Intimidación",
                "nivel": 50,
                "movimientos": ["Sorpresa", "Envite Ígneo"],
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
    return json.dumps(payload).encode("utf-8")


def _build_zip_bytes(entries: dict[str, bytes | str | None]) -> bytes:
    """Create an in-memory ZIP. A value of None creates an explicit directory entry."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in entries.items():
            if content is None:
                dir_name = name if name.endswith("/") else f"{name}/"
                zf.writestr(dir_name, b"")
            elif isinstance(content, str):
                zf.writestr(name, content.encode("utf-8"))
            else:
                zf.writestr(name, content)
    return buf.getvalue()


class _FakeStreamResponse:
    def __init__(
        self,
        status_code: int = 200,
        body: bytes = b"",
        headers: dict[str, str] | None = None,
        text: str = "",
        json_data=None,
        chunks: list[bytes] | None = None,
        stream_exc: Exception | None = None,
    ):
        self.status_code = status_code
        self._body = body
        self.headers = headers or {}
        self.text = text
        self._json_data = json_data
        self._chunks = chunks
        self._stream_exc = stream_exc
        self.closed = False
        self.chunks_yielded = 0

    def json(self):
        if self._json_data is not None:
            return self._json_data
        return json.loads(self.text)

    def iter_content(self, chunk_size: int = 65536):
        if self._chunks is not None:
            for chunk in self._chunks:
                self.chunks_yielded += 1
                yield chunk
            if self._stream_exc is not None:
                raise self._stream_exc
            return

        for offset in range(0, len(self._body), chunk_size):
            self.chunks_yielded += 1
            yield self._body[offset : offset + chunk_size]
        if self._stream_exc is not None:
            raise self._stream_exc

    def close(self):
        self.closed = True


def _public_repo_resp() -> _FakeStreamResponse:
    return _FakeStreamResponse(status_code=200, json_data={"private": False, "visibility": "public"})


# ---------- URL validation & anti-SSRF ----------


@pytest.mark.parametrize(
    "url,branch,folder,expected",
    [
        ("https://github.com/PokehubEGC/Pokehub", None, None, ("PokehubEGC", "Pokehub", None, None)),
        ("https://github.com/PokehubEGC/Pokehub/", None, None, ("PokehubEGC", "Pokehub", None, None)),
        ("https://github.com/PokehubEGC/Pokehub.git", None, None, ("PokehubEGC", "Pokehub", None, None)),
        (
            "https://www.github.com/PokehubEGC/Pokehub",
            "dev",
            "teams/vgc",
            ("PokehubEGC", "Pokehub", "dev", "teams/vgc"),
        ),
        (
            "https://github.com/PokehubEGC/Pokehub/tree/main/app/examples",
            None,
            None,
            ("PokehubEGC", "Pokehub", "main", "app/examples"),
        ),
        (
            "https://github.com/PokehubEGC/Pokehub/tree/main/old",
            "feature-1",
            "/new/path/",
            ("PokehubEGC", "Pokehub", "feature-1", "new/path"),
        ),
    ],
)
def test_parse_github_url_accepts_valid_forms(url, branch, folder, expected):
    ref = parse_github_url(url, branch=branch, folder=folder)
    assert (ref.owner, ref.repo, ref.branch, ref.folder) == expected


@pytest.mark.parametrize(
    "bad_url,expected_code",
    [
        ("", "invalid_url"),
        ("   ", "invalid_url"),
        ("file:///etc/passwd", "invalid_url"),
        ("ftp://github.com/owner/repo", "invalid_url"),
        ("gopher://github.com/owner/repo", "invalid_url"),
        ("javascript:alert(1)", "invalid_url"),
        ("https://gitlab.com/owner/repo", "invalid_host"),
        ("https://github.com.evil.com/owner/repo", "invalid_host"),
        ("https://evil-github.com/owner/repo", "invalid_host"),
        ("http://127.0.0.1/owner/repo", "invalid_host"),
        ("http://169.254.169.254/latest/meta-data", "invalid_host"),
        ("http://10.0.0.1/owner/repo", "invalid_host"),
        ("http://[::1]/owner/repo", "invalid_host"),
        ("http://localhost/owner/repo", "invalid_host"),
        ("https://user:pass@github.com/owner/repo", "invalid_url"),
        ("https://github.com:8443/owner/repo", "invalid_url"),
        ("https://github.com:443/owner/repo", "invalid_url"),
        ("https://github.com/only-owner", "invalid_url"),
        ("https://github.com/owner/repo?token=123", "invalid_url"),
        ("https://github.com/owner/repo#readme", "invalid_url"),
        ("https://github.com/owner/repo/issues/12", "invalid_url"),
        ("https://github.com/owner/../etc/passwd", "invalid_url"),
        ("https://github.com/-badowner/repo", "invalid_url"),
    ],
)
def test_parse_github_url_rejects_invalid_and_ssrf_urls(bad_url, expected_code):
    with pytest.raises(GitHubImportError) as exc_info:
        parse_github_url(bad_url)
    assert exc_info.value.code == expected_code
    assert exc_info.value.status_code == 400


def test_parse_github_url_rejects_invalid_branch_and_folder():
    with pytest.raises(GitHubImportError) as exc_branch:
        parse_github_url("https://github.com/owner/repo", branch="../bad")
    assert exc_branch.value.code == "invalid_branch"

    with pytest.raises(GitHubImportError) as exc_folder:
        parse_github_url("https://github.com/owner/repo", folder="../../secret")
    assert exc_folder.value.code == "invalid_folder"


def test_build_zipball_url_default_and_branch():
    ref_default = parse_github_url("https://github.com/PokehubEGC/Pokehub")
    assert build_zipball_url(ref_default) == "https://api.github.com/repos/PokehubEGC/Pokehub/zipball"

    ref_branch = parse_github_url("https://github.com/PokehubEGC/Pokehub", branch="feature/v2")
    assert build_zipball_url(ref_branch) == "https://api.github.com/repos/PokehubEGC/Pokehub/zipball/feature/v2"


# ---------- Public repository enforcement ----------


@pytest.mark.parametrize(
    "metadata_payload",
    [
        {"private": True, "visibility": "private"},
        {"private": False, "visibility": "internal"},
        {"visibility": "public"},  # missing explicit private: False
    ],
)
def test_import_from_github_rejects_private_repo_even_with_github_token(monkeypatch, metadata_payload):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_token_with_private_access")
    meta_resp = _FakeStreamResponse(status_code=200, json_data=metadata_payload)

    with patch("app.features.hubfile.github_importer.requests.get", return_value=meta_resp) as mock_get:
        with pytest.raises(GitHubImportError) as exc_info:
            ModelImportService().import_from_github(
                "https://github.com/org/private-repo",
                dataset_kind="pokehub",
            )

    assert exc_info.value.code == "repo_inaccessible"
    assert exc_info.value.status_code == 403
    # Zipball must never be requested after metadata reveals non-public visibility.
    assert mock_get.call_count == 1
    assert mock_get.call_args[0][0] == "https://api.github.com/repos/org/private-repo"
    assert mock_get.call_args.kwargs["headers"].get("Authorization") == "Bearer ghp_token_with_private_access"
    assert meta_resp.closed


# ---------- Download, redirect, token handling, branch/folder & mixed batch ----------


def test_import_from_github_default_branch_and_redirect(tmp_path):
    zip_bytes = _build_zip_bytes(
        {
            "Pokehub-main/team1.json": _valid_team_json("Incineroar"),
            "Pokehub-main/README.md": "# Pokehub",
        }
    )
    meta_resp = _public_repo_resp()
    redirect_resp = _FakeStreamResponse(
        status_code=302,
        headers={"Location": "https://codeload.github.com/PokehubEGC/Pokehub/legacy.zip/refs/heads/main"},
    )
    download_resp = _FakeStreamResponse(
        status_code=200, body=zip_bytes, headers={"Content-Length": str(len(zip_bytes))}
    )

    with patch(
        "app.features.hubfile.github_importer.requests.get",
        side_effect=[meta_resp, redirect_resp, download_resp],
    ) as mock_get:
        result = ModelImportService().import_from_github(
            "https://github.com/PokehubEGC/Pokehub",
            dataset_kind="pokehub",
            dest_dir=tmp_path,
            preserve_tree=True,
        )

    assert mock_get.call_count == 3
    assert mock_get.call_args_list[0][0][0] == "https://api.github.com/repos/PokehubEGC/Pokehub"
    assert mock_get.call_args_list[1][0][0] == "https://api.github.com/repos/PokehubEGC/Pokehub/zipball"
    assert len(result.imported) == 1
    assert result.imported[0].relative_path == "team1.json"
    assert (tmp_path / "team1.json").is_file()
    assert len(result.rejected) == 0
    assert len(result.skipped) == 1
    assert result.skipped[0].code == "extension_not_selected"
    assert meta_resp.closed
    assert download_resp.closed


def test_import_from_github_sends_token_only_to_api_github_and_strips_on_redirect(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_secret_test_token")
    zip_bytes = _build_zip_bytes({"Pokehub-main/team1.json": _valid_team_json("Incineroar")})
    meta_resp = _public_repo_resp()
    redirect_resp = _FakeStreamResponse(
        status_code=302,
        headers={"Location": "https://codeload.github.com/PokehubEGC/Pokehub/legacy.zip/refs/heads/main"},
    )
    download_resp = _FakeStreamResponse(status_code=200, body=zip_bytes)

    with patch(
        "app.features.hubfile.github_importer.requests.get",
        side_effect=[meta_resp, redirect_resp, download_resp],
    ) as mock_get:
        result = ModelImportService().import_from_github(
            "https://github.com/PokehubEGC/Pokehub",
            dataset_kind="pokehub",
        )

    assert len(result.imported) == 1
    meta_headers = mock_get.call_args_list[0].kwargs["headers"]
    zipball_headers = mock_get.call_args_list[1].kwargs["headers"]
    redirect_headers = mock_get.call_args_list[2].kwargs["headers"]
    assert meta_headers.get("Authorization") == "Bearer ghp_secret_test_token"
    assert zipball_headers.get("Authorization") == "Bearer ghp_secret_test_token"
    assert "Authorization" not in redirect_headers


def test_import_from_github_omits_authorization_when_no_token(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    zip_bytes = _build_zip_bytes({"Pokehub-main/team1.json": _valid_team_json("Incineroar")})
    download_resp = _FakeStreamResponse(status_code=200, body=zip_bytes)

    with patch(
        "app.features.hubfile.github_importer.requests.get",
        side_effect=[_public_repo_resp(), download_resp],
    ) as mock_get:
        result = ModelImportService().import_from_github(
            "https://github.com/PokehubEGC/Pokehub",
            dataset_kind="pokehub",
        )

    assert len(result.imported) == 1
    assert "Authorization" not in mock_get.call_args_list[0].kwargs["headers"]
    assert "Authorization" not in mock_get.call_args_list[1].kwargs["headers"]


@pytest.mark.parametrize(
    "redirect_location",
    [
        "http://127.0.0.1:8080/internal.zip",
        "https://evil.example.com/archive.zip",
        "https://user:pass@codeload.github.com/PokehubEGC/Pokehub/legacy.zip/main",
        "https://user@objects.githubusercontent.com/archive.zip",
        "https://codeload.github.com:8443/PokehubEGC/Pokehub/legacy.zip/main",
        "https://codeload.github.com:443/PokehubEGC/Pokehub/legacy.zip/main",
        "https://objects.githubusercontent.com:8080/archive.zip",
        "https://codeload.github.com:/PokehubEGC/Pokehub/legacy.zip/main",
    ],
)
def test_import_from_github_blocks_unsafe_redirect(redirect_location):
    evil_redirect = _FakeStreamResponse(status_code=302, headers={"Location": redirect_location})

    with patch(
        "app.features.hubfile.github_importer.requests.get",
        side_effect=[_public_repo_resp(), evil_redirect],
    ):
        with pytest.raises(GitHubImportError) as exc_info:
            ModelImportService().import_from_github("https://github.com/PokehubEGC/Pokehub", dataset_kind="pokehub")

    assert exc_info.value.code == "unsafe_redirect"
    assert exc_info.value.status_code == 400
    assert evil_redirect.closed


def test_import_from_github_with_branch_nested_folder_and_mixed_batch(tmp_path):
    zip_bytes = _build_zip_bytes(
        {
            "Pokehub-dev/teams/vgc/good1.json": _valid_team_json("Flutter Mane"),
            "Pokehub-dev/teams/vgc/nested/good2.json": _valid_team_json("Urshifu"),
            "Pokehub-dev/teams/vgc/broken_syntax.json": "{not valid json",
            "Pokehub-dev/teams/vgc/bad_schema.json": json.dumps({"tags": {}, "equipo": []}),
            "Pokehub-dev/teams/vgc/notes.txt": "ignored text",
            "Pokehub-dev/other/outside.json": _valid_team_json("Pikachu"),
        }
    )
    resp = _FakeStreamResponse(status_code=200, body=zip_bytes)

    with patch(
        "app.features.hubfile.github_importer.requests.get",
        side_effect=[_public_repo_resp(), resp],
    ) as mock_get:
        result = ModelImportService().import_from_github(
            "https://github.com/PokehubEGC/Pokehub",
            dataset_kind="pokehub",
            branch="dev",
            folder="teams/vgc",
            dest_dir=tmp_path,
            preserve_tree=True,
        )

    assert mock_get.call_args_list[1][0][0] == "https://api.github.com/repos/PokehubEGC/Pokehub/zipball/dev"
    imported_paths = sorted(item.relative_path for item in result.imported)
    assert imported_paths == ["good1.json", "nested/good2.json"]
    assert (tmp_path / "good1.json").is_file()
    assert (tmp_path / "nested" / "good2.json").is_file()

    rejected_by_rel = {item.relative_path: item for item in result.rejected}
    assert set(rejected_by_rel.keys()) == {"broken_syntax.json", "bad_schema.json"}
    assert rejected_by_rel["broken_syntax.json"].diagnostics[0]["code"] == "json_syntax"
    assert rejected_by_rel["bad_schema.json"].diagnostics[0]["code"] == "json_schema"
    assert rejected_by_rel["bad_schema.json"].reason

    skipped_by_path = {item.original_path: item for item in result.skipped}
    assert skipped_by_path["Pokehub-dev/teams/vgc/notes.txt"].code == "extension_not_selected"
    assert skipped_by_path["Pokehub-dev/other/outside.json"].code == "outside_selected_folder"

    as_dict = result.to_dict()
    assert as_dict["summary"] == {"imported_count": 2, "rejected_count": 2, "skipped_count": 2}
    assert as_dict["branch"] == "dev"
    assert as_dict["folder"] == "teams/vgc"


# ---------- Controlled error scenarios & global timeout ----------


@pytest.mark.parametrize("status_code", [401, 403])
def test_import_from_github_private_or_inaccessible_repo(status_code):
    resp = _FakeStreamResponse(status_code=status_code, text="Forbidden")
    with patch("app.features.hubfile.github_importer.requests.get", return_value=resp):
        with pytest.raises(GitHubImportError) as exc_info:
            ModelImportService().import_from_github("https://github.com/org/private-repo", dataset_kind="pokehub")
    assert exc_info.value.code == "repo_inaccessible"
    assert exc_info.value.status_code == 403


def test_import_from_github_repo_not_found():
    resp = _FakeStreamResponse(status_code=404, text='{"message": "Not Found"}')
    with patch("app.features.hubfile.github_importer.requests.get", return_value=resp):
        with pytest.raises(GitHubImportError) as exc_info:
            ModelImportService().import_from_github("https://github.com/org/missing-repo", dataset_kind="pokehub")
    assert exc_info.value.code == "repo_not_found"
    assert exc_info.value.status_code == 404


def test_import_from_github_branch_not_found():
    zipball_404 = _FakeStreamResponse(status_code=404, text='{"message": "Not Found"}')

    with patch(
        "app.features.hubfile.github_importer.requests.get",
        side_effect=[_public_repo_resp(), zipball_404],
    ):
        with pytest.raises(GitHubImportError) as exc_info:
            ModelImportService().import_from_github(
                "https://github.com/org/existing-repo",
                dataset_kind="pokehub",
                branch="nonexistent-branch",
            )
    assert exc_info.value.code == "branch_not_found"
    assert exc_info.value.status_code == 404


def test_import_from_github_folder_not_found():
    zip_bytes = _build_zip_bytes({"repo-main/other/team1.json": _valid_team_json()})
    resp = _FakeStreamResponse(status_code=200, body=zip_bytes)

    with patch("app.features.hubfile.github_importer.requests.get", side_effect=[_public_repo_resp(), resp]):
        with pytest.raises(GitHubImportError) as exc_info:
            ModelImportService().import_from_github(
                "https://github.com/org/repo",
                dataset_kind="pokehub",
                folder="missing/folder",
            )
    assert exc_info.value.code == "folder_not_found"
    assert exc_info.value.status_code == 404


def test_import_from_github_empty_folder():
    zip_bytes = _build_zip_bytes(
        {
            "repo-main/empty_dir/": None,
            "repo-main/other/team1.json": _valid_team_json(),
        }
    )
    resp = _FakeStreamResponse(status_code=200, body=zip_bytes)

    with patch("app.features.hubfile.github_importer.requests.get", side_effect=[_public_repo_resp(), resp]):
        with pytest.raises(GitHubImportError) as exc_info:
            ModelImportService().import_from_github(
                "https://github.com/org/repo",
                dataset_kind="pokehub",
                folder="empty_dir",
            )
    assert exc_info.value.code == "empty_folder"
    assert exc_info.value.status_code == 404


def test_import_from_github_aborts_when_content_length_exceeds_limit():
    limits = GitHubImportLimits(max_download_bytes=1024)
    resp = _FakeStreamResponse(status_code=200, headers={"Content-Length": "4096"}, chunks=[b"x" * 4096])

    with patch("app.features.hubfile.github_importer.requests.get", side_effect=[_public_repo_resp(), resp]):
        with pytest.raises(GitHubImportError) as exc_info:
            ModelImportService().import_from_github(
                "https://github.com/org/huge-repo",
                dataset_kind="pokehub",
                limits=limits,
            )
    assert exc_info.value.code == "download_size_limit"
    assert exc_info.value.status_code == 413
    assert resp.chunks_yielded == 0
    assert resp.closed


def test_import_from_github_aborts_streaming_when_chunks_exceed_limit():
    limits = GitHubImportLimits(max_download_bytes=1024, chunk_size=512)
    resp = _FakeStreamResponse(status_code=200, chunks=[b"a" * 512, b"b" * 512, b"c" * 512, b"d" * 512])

    with patch("app.features.hubfile.github_importer.requests.get", side_effect=[_public_repo_resp(), resp]):
        with pytest.raises(GitHubImportError) as exc_info:
            ModelImportService().import_from_github(
                "https://github.com/org/stream-huge-repo",
                dataset_kind="pokehub",
                limits=limits,
            )
    assert exc_info.value.code == "download_size_limit"
    assert exc_info.value.status_code == 413
    assert resp.chunks_yielded == 3
    assert resp.closed


def test_import_from_github_aborts_on_total_timeout_during_streaming(monkeypatch):
    # Clock calls:
    # 1) deadline = start(100.0) + total_timeout(5.0) = 105.0
    # 2) metadata request timeout check -> 101.0 (4s left)
    # 3) zipball request timeout check -> 102.0 (3s left)
    # 4) chunk 1 check -> 103.0 (2s left)
    # 5) chunk 2 check -> 106.0 (exceeded!)
    ticks = iter([100.0, 101.0, 102.0, 103.0, 106.0])
    monkeypatch.setattr("app.features.hubfile.github_importer.time.monotonic", lambda: next(ticks))

    limits = GitHubImportLimits(total_timeout=5.0, chunk_size=128)
    slow_resp = _FakeStreamResponse(status_code=200, chunks=[b"a" * 64, b"b" * 64, b"c" * 64])

    with patch("app.features.hubfile.github_importer.requests.get", side_effect=[_public_repo_resp(), slow_resp]):
        with pytest.raises(GitHubImportError) as exc_info:
            ModelImportService().import_from_github(
                "https://github.com/org/slow-drip-repo",
                dataset_kind="pokehub",
                limits=limits,
            )

    assert exc_info.value.code == "network_timeout"
    assert exc_info.value.status_code == 504
    assert slow_resp.chunks_yielded == 2
    assert slow_resp.closed


def test_import_from_github_aborts_on_total_timeout_across_redirects(monkeypatch):
    # 1) deadline = 10.0 + 3.0 = 13.0
    # 2) metadata request -> 10.5
    # 3) zipball hop 1 -> 11.5 (returns 302)
    # 4) zipball hop 2 -> 14.0 (exceeded!)
    ticks = iter([10.0, 10.5, 11.5, 14.0])
    monkeypatch.setattr("app.features.hubfile.github_importer.time.monotonic", lambda: next(ticks))

    limits = GitHubImportLimits(total_timeout=3.0)
    redirect_resp = _FakeStreamResponse(
        status_code=302,
        headers={"Location": "https://codeload.github.com/org/repo/legacy.zip/main"},
    )

    with patch(
        "app.features.hubfile.github_importer.requests.get",
        side_effect=[_public_repo_resp(), redirect_resp],
    ):
        with pytest.raises(GitHubImportError) as exc_info:
            ModelImportService().import_from_github(
                "https://github.com/org/slow-redirect-repo",
                dataset_kind="pokehub",
                limits=limits,
            )

    assert exc_info.value.code == "network_timeout"
    assert exc_info.value.status_code == 504
    assert redirect_resp.closed


@pytest.mark.parametrize(
    "status_code,headers,text",
    [
        (429, {}, "Too Many Requests"),
        (403, {"X-RateLimit-Remaining": "0"}, "API rate limit exceeded"),
    ],
)
def test_import_from_github_rate_limit(status_code, headers, text):
    resp = _FakeStreamResponse(status_code=status_code, headers=headers, text=text)
    with patch("app.features.hubfile.github_importer.requests.get", return_value=resp):
        with pytest.raises(GitHubImportError) as exc_info:
            ModelImportService().import_from_github("https://github.com/org/repo", dataset_kind="pokehub")
    assert exc_info.value.code == "rate_limit"
    assert exc_info.value.status_code == 429


def test_import_from_github_timeout_and_connection_errors():
    with patch(
        "app.features.hubfile.github_importer.requests.get",
        side_effect=requests.exceptions.Timeout("connect timed out"),
    ):
        with pytest.raises(GitHubImportError) as exc_timeout:
            ModelImportService().import_from_github("https://github.com/org/repo", dataset_kind="pokehub")
    assert exc_timeout.value.code == "network_timeout"
    assert exc_timeout.value.status_code == 504

    with patch(
        "app.features.hubfile.github_importer.requests.get",
        side_effect=requests.exceptions.ConnectionError("dns failure"),
    ):
        with pytest.raises(GitHubImportError) as exc_conn:
            ModelImportService().import_from_github("https://github.com/org/repo", dataset_kind="pokehub")
    assert exc_conn.value.code == "network_error"
    assert exc_conn.value.status_code == 502


# ---------- Staging cleanup on copy failure ----------


def test_staging_cleans_up_partial_and_previous_files_on_copy_error(tmp_path, monkeypatch):
    zip_bytes = _build_zip_bytes(
        {
            "repo-main/a.json": _valid_team_json("Incineroar"),
            "repo-main/b.json": _valid_team_json("Urshifu"),
        }
    )
    dest_dir = tmp_path / "user_temp"
    dest_dir.mkdir()

    real_copyfileobj = shutil.copyfileobj
    call_count = 0

    def failing_copyfileobj(src, dst, *args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return real_copyfileobj(src, dst, *args, **kwargs)
        # Simulate partial write before disk failure on the 2nd file
        dst.write(b'{"partial": true')
        dst.flush()
        raise OSError("Simulated disk full during copy")

    monkeypatch.setattr("app.features.hubfile.import_service.shutil.copyfileobj", failing_copyfileobj)

    with patch(
        "app.features.hubfile.github_importer.requests.get",
        side_effect=[_public_repo_resp(), _FakeStreamResponse(status_code=200, body=zip_bytes)],
    ):
        with pytest.raises(OSError, match="Simulated disk full"):
            ModelImportService().import_from_github(
                "https://github.com/org/repo",
                dataset_kind="pokehub",
                dest_dir=dest_dir,
            )

    assert call_count == 2
    assert list(dest_dir.iterdir()) == []


# ---------- Security: malicious ZIPs blocked by zip_processor ----------


def test_import_from_github_blocks_zip_slip_via_zip_processor(tmp_path):
    malicious_zip = _build_zip_bytes({"repo-main/../../evil.json": _valid_team_json()})
    resp = _FakeStreamResponse(status_code=200, body=malicious_zip)

    with patch("app.features.hubfile.github_importer.requests.get", side_effect=[_public_repo_resp(), resp]):
        with pytest.raises(ZipImportError) as exc_info:
            with import_github_archive(
                "https://github.com/org/evil-repo",
                extensions={".json"},
                validator=validate_json,
            ):
                pytest.fail("Zip slip archive should never yield results")

    assert exc_info.value.code == "unsafe_path"
    assert list(tmp_path.iterdir()) == []


def test_import_from_github_blocks_zip_bomb_via_zip_processor():
    bomb_zip = _build_zip_bytes({"repo-main/bomb.json": b" " * (64 * 1024)})
    assert len(bomb_zip) < 2048
    limits = GitHubImportLimits(
        max_download_bytes=10 * 1024,
        zip_limits=ZipLimits(compressed_bytes=10 * 1024, expanded_bytes=4 * 1024, entries=100),
    )
    resp = _FakeStreamResponse(status_code=200, body=bomb_zip)

    with patch("app.features.hubfile.github_importer.requests.get", side_effect=[_public_repo_resp(), resp]):
        with pytest.raises(ZipImportError) as exc_info:
            ModelImportService().import_from_github(
                "https://github.com/org/bomb-repo",
                dataset_kind="pokehub",
                limits=limits,
            )

    assert exc_info.value.code == "expanded_size_limit"


def test_import_from_github_rejects_corrupt_zip():
    resp = _FakeStreamResponse(status_code=200, body=b"not a valid zip archive")
    with patch("app.features.hubfile.github_importer.requests.get", side_effect=[_public_repo_resp(), resp]):
        with pytest.raises(ZipImportError) as exc_info:
            ModelImportService().import_from_github("https://github.com/org/corrupt", dataset_kind="pokehub")
    assert exc_info.value.code == "invalid_zip"
