"""Secure import of model archives from public GitHub repositories."""

import ipaddress
import os
import re
import tempfile
import time
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Callable, Iterable, Iterator
from urllib.parse import ParseResult, quote, unquote, urlparse

import requests

from app.features.hubfile.zip_processor import (
    MIB,
    FileValidationResult,
    ProcessedZip,
    ZipBudget,
    ZipLimits,
    process_zip,
)

GITHUB_ALLOWED_HOSTS = frozenset({"github.com", "www.github.com"})
GITHUB_DOWNLOAD_ALLOWED_HOSTS = frozenset(
    {
        "github.com",
        "www.github.com",
        "api.github.com",
        "codeload.github.com",
        "objects.githubusercontent.com",
        "raw.githubusercontent.com",
    }
)
OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
REPO_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9._/-]{1,200}$")
MAX_REDIRECTS = 5


class GitHubImportError(ValueError):
    """Controlled error raised during GitHub URL validation or archive download."""

    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


@dataclass(frozen=True)
class GitHubRepoRef:
    owner: str
    repo: str
    branch: str | None = None
    folder: str | None = None

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.repo}"

    @property
    def canonical_url(self) -> str:
        return f"https://github.com/{self.owner}/{self.repo}"


@dataclass(frozen=True)
class GitHubImportLimits:
    max_download_bytes: int = 20 * MIB
    connect_timeout: float = 10.0
    read_timeout: float = 30.0
    total_timeout: float = 60.0
    chunk_size: int = 64 * 1024
    zip_limits: ZipLimits = ZipLimits()


def _is_ip_address(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def _validate_no_credentials_or_port(parsed: ParseResult, *, error_code: str, context: str) -> None:
    """Reject URLs containing embedded credentials or an explicit port."""
    netloc = parsed.netloc or ""
    if parsed.username or parsed.password or "@" in netloc:
        raise GitHubImportError(error_code, f"{context} must not include credentials.", status_code=400)

    try:
        port = parsed.port
    except ValueError as exc:
        raise GitHubImportError(error_code, f"{context} must not specify a custom port.", status_code=400) from exc

    host_part = netloc.rsplit("]", 1)[-1]
    if port is not None or ":" in host_part:
        raise GitHubImportError(error_code, f"{context} must not specify a custom port.", status_code=400)


def _validate_branch(branch: str | None) -> str | None:
    if branch is None:
        return None
    cleaned = branch.strip()
    if not cleaned:
        return None
    if (
        cleaned.startswith("/")
        or cleaned.endswith("/")
        or ".." in cleaned
        or "//" in cleaned
        or not BRANCH_RE.match(cleaned)
    ):
        raise GitHubImportError("invalid_branch", "The GitHub branch name is invalid.", status_code=400)
    return cleaned


def _validate_folder(folder: str | None) -> str | None:
    if folder is None:
        return None
    cleaned = folder.strip().replace("\\", "/")
    cleaned = cleaned.strip("/")
    if not cleaned:
        return None
    parts = cleaned.split("/")
    for part in parts:
        if not part or part in {".", ".."} or any(ord(ch) < 32 for ch in part):
            raise GitHubImportError("invalid_folder", "The GitHub folder path is invalid.", status_code=400)
    return "/".join(parts)


def parse_github_url(
    repo_url: str,
    *,
    branch: str | None = None,
    folder: str | None = None,
) -> GitHubRepoRef:
    """Strictly validate a public GitHub repository URL and optional branch/folder.

    Accepts ``https://github.com/<owner>/<repo>`` (with optional ``.git``, trailing slash,
    or ``/tree/<branch>[/<folder>]``). Rejects non-GitHub hosts, IP literals, credentials,
    explicit ports, unsafe schemes, and malformed paths.
    """
    raw = (repo_url or "").strip()
    if not raw:
        raise GitHubImportError("invalid_url", "GitHub repository URL is required.", status_code=400)

    if any(ch.isspace() or ord(ch) < 32 for ch in raw):
        raise GitHubImportError("invalid_url", "GitHub repository URL contains invalid characters.", status_code=400)

    parsed = urlparse(raw)
    if parsed.scheme.lower() not in {"https", "http"}:
        raise GitHubImportError(
            "invalid_url", "Invalid URL scheme. Only https://github.com URLs are allowed.", status_code=400
        )

    _validate_no_credentials_or_port(parsed, error_code="invalid_url", context="GitHub repository URL")

    hostname = (parsed.hostname or "").lower()
    if not hostname or _is_ip_address(hostname) or hostname not in GITHUB_ALLOWED_HOSTS:
        raise GitHubImportError(
            "invalid_host", "Only public repositories hosted on github.com are supported.", status_code=400
        )

    if parsed.query or parsed.fragment:
        raise GitHubImportError(
            "invalid_url", "GitHub repository URL must not include query parameters or fragments.", status_code=400
        )

    decoded_path = unquote(parsed.path)
    if "\\" in decoded_path or ".." in decoded_path.split("/"):
        raise GitHubImportError("invalid_url", "GitHub repository URL path is malformed.", status_code=400)

    segments = [seg for seg in decoded_path.split("/") if seg]
    if len(segments) < 2:
        raise GitHubImportError(
            "invalid_url",
            "GitHub repository URL must have the format https://github.com/<owner>/<repo>.",
            status_code=400,
        )

    owner = segments[0]
    repo = segments[1]
    if repo.endswith(".git"):
        repo = repo[:-4]

    if not OWNER_RE.match(owner) or not repo or repo in {".", ".."} or not REPO_RE.match(repo):
        raise GitHubImportError("invalid_url", "Invalid GitHub owner or repository name.", status_code=400)

    url_branch: str | None = None
    url_folder: str | None = None
    extra = segments[2:]
    if extra:
        if extra[0].lower() == "tree" and len(extra) >= 2:
            url_branch = extra[1]
            if len(extra) > 2:
                url_folder = "/".join(extra[2:])
        else:
            raise GitHubImportError(
                "invalid_url",
                "Unsupported GitHub URL path. Use https://github.com/<owner>/<repo> or .../tree/<branch>/<folder>.",
                status_code=400,
            )

    resolved_branch = _validate_branch(branch if branch is not None and branch.strip() else url_branch)
    resolved_folder = _validate_folder(folder if folder is not None and folder.strip() else url_folder)
    return GitHubRepoRef(owner=owner, repo=repo, branch=resolved_branch, folder=resolved_folder)


def build_repo_metadata_url(ref: GitHubRepoRef) -> str:
    """Build the GitHub API repository metadata URL for ``ref``."""
    return f"https://api.github.com/repos/{ref.owner}/{ref.repo}"


def build_zipball_url(ref: GitHubRepoRef) -> str:
    """Build the GitHub API zipball download URL for ``ref``."""
    base = f"https://api.github.com/repos/{ref.owner}/{ref.repo}/zipball"
    if ref.branch:
        return f"{base}/{quote(ref.branch, safe='/')}"
    return base


def _validate_download_target(url: str) -> None:
    if not url or any(ch.isspace() or ord(ch) < 32 for ch in url):
        raise GitHubImportError("unsafe_redirect", "GitHub redirect URL contains invalid characters.", status_code=400)

    parsed = urlparse(url)
    _validate_no_credentials_or_port(parsed, error_code="unsafe_redirect", context="GitHub redirect URL")

    host = (parsed.hostname or "").lower()
    if (
        parsed.scheme.lower() != "https"
        or not host
        or _is_ip_address(host)
        or host not in GITHUB_DOWNLOAD_ALLOWED_HOSTS
    ):
        raise GitHubImportError(
            "unsafe_redirect",
            "GitHub download redirected to an unauthorized host.",
            status_code=400,
        )


def _is_rate_limit_response(response: requests.Response) -> bool:
    if response.status_code == 429:
        return True
    if response.status_code == 403:
        remaining = response.headers.get("X-RateLimit-Remaining")
        if remaining == "0":
            return True
        try:
            body_text = (response.text or "").lower()
        except Exception:
            body_text = ""
        if "rate limit" in body_text:
            return True
    return False


def _headers_for_url(url: str) -> dict[str, str]:
    """Build request headers; attach Authorization only for api.github.com when GITHUB_TOKEN is set."""
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "Pokehub-GitHub-Importer",
    }
    token = (os.getenv("GITHUB_TOKEN") or "").strip()
    if token and (urlparse(url).hostname or "").lower() == "api.github.com":
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _remaining_seconds(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise GitHubImportError(
            "network_timeout",
            "GitHub download exceeded the maximum allowed total time.",
            status_code=504,
        )
    return remaining


def _request_timeout(deadline: float, limits: GitHubImportLimits) -> tuple[float, float]:
    remaining = _remaining_seconds(deadline)
    return (min(limits.connect_timeout, remaining), min(limits.read_timeout, remaining))


def _request_with_safe_redirects(
    url: str,
    *,
    limits: GitHubImportLimits,
    deadline: float,
    stream: bool,
) -> requests.Response:
    """Issue a GET request following up to ``MAX_REDIRECTS`` validated HTTPS GitHub redirects."""
    current_url = url
    response: requests.Response | None = None

    try:
        for _ in range(MAX_REDIRECTS + 1):
            _validate_download_target(current_url)
            timeout = _request_timeout(deadline, limits)
            response = requests.get(
                current_url,
                headers=_headers_for_url(current_url),
                timeout=timeout,
                stream=stream,
                allow_redirects=False,
            )
            if response.status_code in {301, 302, 303, 307, 308}:
                location = response.headers.get("Location")
                response.close()
                if not location:
                    raise GitHubImportError("network_error", "GitHub returned an empty redirect.", status_code=502)
                current_url = location
                continue
            return response
        raise GitHubImportError("network_error", "Too many redirects while downloading from GitHub.", status_code=502)
    except GitHubImportError:
        raise
    except requests.exceptions.Timeout as exc:
        raise GitHubImportError(
            "network_timeout",
            "Connection to GitHub timed out while downloading the repository archive.",
            status_code=504,
        ) from exc
    except requests.exceptions.RequestException as exc:
        raise GitHubImportError(
            "network_error",
            "Could not connect to GitHub to download the repository archive.",
            status_code=502,
        ) from exc


def _raise_for_common_github_status(response: requests.Response, ref: GitHubRepoRef) -> None:
    status = response.status_code
    if status == 200:
        return

    if _is_rate_limit_response(response):
        raise GitHubImportError(
            "rate_limit",
            "GitHub API rate limit exceeded. Please wait and try again later.",
            status_code=429,
        )

    if status in {401, 403}:
        raise GitHubImportError(
            "repo_inaccessible",
            f"Repository '{ref.full_name}' is private or inaccessible.",
            status_code=403,
        )

    if status >= 500:
        raise GitHubImportError(
            "github_unavailable",
            f"GitHub returned a server error (HTTP {status}).",
            status_code=502,
        )


def _verify_public_repository(ref: GitHubRepoRef, *, limits: GitHubImportLimits, deadline: float) -> None:
    """Confirm via GitHub API metadata that ``ref`` exists and is explicitly public."""
    response = _request_with_safe_redirects(
        build_repo_metadata_url(ref),
        limits=limits,
        deadline=deadline,
        stream=False,
    )
    try:
        if response.status_code == 404:
            raise GitHubImportError(
                "repo_not_found",
                f"Repository '{ref.full_name}' was not found or is private.",
                status_code=404,
            )
        _raise_for_common_github_status(response, ref)
        if response.status_code != 200:
            raise GitHubImportError(
                "github_http_error",
                f"Unexpected response from GitHub (HTTP {response.status_code}).",
                status_code=502,
            )

        try:
            metadata = response.json()
        except Exception as exc:
            raise GitHubImportError(
                "github_http_error",
                "GitHub returned invalid repository metadata.",
                status_code=502,
            ) from exc

        if not isinstance(metadata, dict):
            raise GitHubImportError(
                "github_http_error",
                "GitHub returned invalid repository metadata.",
                status_code=502,
            )

        is_private = metadata.get("private")
        visibility = metadata.get("visibility")
        if is_private is not False or (visibility is not None and str(visibility).lower() != "public"):
            raise GitHubImportError(
                "repo_inaccessible",
                f"Repository '{ref.full_name}' is private. Only public repositories can be imported.",
                status_code=403,
            )
    finally:
        response.close()


def _raise_for_zipball_status(response: requests.Response, ref: GitHubRepoRef) -> None:
    status = response.status_code
    if status == 200:
        return

    _raise_for_common_github_status(response, ref)

    if status == 404:
        if ref.branch:
            raise GitHubImportError(
                "branch_not_found",
                f"Branch '{ref.branch}' was not found in repository '{ref.full_name}'.",
                status_code=404,
            )
        raise GitHubImportError(
            "repo_not_found",
            f"Repository '{ref.full_name}' archive was not found.",
            status_code=404,
        )

    raise GitHubImportError(
        "github_http_error",
        f"Unexpected response from GitHub (HTTP {status}).",
        status_code=502,
    )


def _format_size_limit(limit_bytes: int) -> str:
    if limit_bytes >= MIB and limit_bytes % MIB == 0:
        return f"{limit_bytes // MIB} MiB"
    return f"{limit_bytes} bytes"


def download_github_zip(
    ref: GitHubRepoRef,
    destination: BinaryIO,
    *,
    limits: GitHubImportLimits = GitHubImportLimits(),
) -> int:
    """Verify repository visibility and stream its ZIP archive into ``destination``."""
    deadline = time.monotonic() + limits.total_timeout

    _verify_public_repository(ref, limits=limits, deadline=deadline)

    response = _request_with_safe_redirects(
        build_zipball_url(ref),
        limits=limits,
        deadline=deadline,
        stream=True,
    )
    try:
        _raise_for_zipball_status(response, ref)

        content_length = response.headers.get("Content-Length")
        if content_length is not None:
            try:
                declared_size = int(content_length)
            except ValueError:
                declared_size = None
            if declared_size is not None and declared_size > limits.max_download_bytes:
                raise GitHubImportError(
                    "download_size_limit",
                    (
                        "Repository archive exceeds the maximum download size of "
                        f"{_format_size_limit(limits.max_download_bytes)}."
                    ),
                    status_code=413,
                )

        downloaded = 0
        try:
            for chunk in response.iter_content(chunk_size=limits.chunk_size):
                _remaining_seconds(deadline)
                if not chunk:
                    continue
                downloaded += len(chunk)
                if downloaded > limits.max_download_bytes:
                    raise GitHubImportError(
                        "download_size_limit",
                        (
                            "Repository archive exceeds the maximum download size of "
                            f"{_format_size_limit(limits.max_download_bytes)}."
                        ),
                        status_code=413,
                    )
                destination.write(chunk)
        except GitHubImportError:
            raise
        except requests.exceptions.Timeout as exc:
            raise GitHubImportError(
                "network_timeout",
                "Reading the repository archive from GitHub timed out.",
                status_code=504,
            ) from exc
        except requests.exceptions.RequestException as exc:
            raise GitHubImportError(
                "network_error",
                "Network error interrupted the GitHub archive download.",
                status_code=502,
            ) from exc

        destination.seek(0)
        return downloaded
    finally:
        response.close()


def _verify_selected_folder_exists(stream: BinaryIO, folder: str) -> None:
    """Inspect an already security-verified ZIP stream to confirm ``folder`` exists and is non-empty."""
    folder_parts = PurePosixPath(folder).parts
    stream.seek(0)
    with zipfile.ZipFile(stream, "r") as archive:
        entries = [PurePosixPath(name.rstrip("/")) for name in archive.namelist() if name.strip("/")]
        file_entries = [PurePosixPath(name) for name in archive.namelist() if not name.endswith("/")]

    if not entries:
        raise GitHubImportError("folder_not_found", f"Folder '{folder}' was not found in the repository.", 404)

    roots = {entry.parts[0] for entry in entries if entry.parts}
    has_wrapper = len(roots) == 1

    def strip_root(path: PurePosixPath) -> tuple[str, ...]:
        parts = path.parts
        return parts[1:] if (has_wrapper and len(parts) > 1) else parts

    folder_present = any(strip_root(entry)[: len(folder_parts)] == folder_parts for entry in entries)
    if not folder_present:
        raise GitHubImportError(
            "folder_not_found",
            f"Folder '{folder}' was not found in the repository.",
            status_code=404,
        )

    files_in_folder = [
        f
        for f in file_entries
        if strip_root(f)[: len(folder_parts)] == folder_parts and len(strip_root(f)) > len(folder_parts)
    ]
    if not files_in_folder:
        raise GitHubImportError(
            "empty_folder",
            f"Folder '{folder}' exists in the repository but contains no files.",
            status_code=404,
        )


@contextmanager
def import_github_archive(
    repo_url: str,
    *,
    extensions: Iterable[str],
    validator: Callable[[Path], FileValidationResult],
    branch: str | None = None,
    folder: str | None = None,
    limits: GitHubImportLimits = GitHubImportLimits(),
    budget: ZipBudget | None = None,
) -> Iterator[tuple[GitHubRepoRef, ProcessedZip]]:
    """Download a public GitHub repo ZIP and process it with ``zip_processor.process_zip``.

    Candidate ``local_path`` files are valid only while inside this context manager.
    """
    ref = parse_github_url(repo_url, branch=branch, folder=folder)

    with tempfile.TemporaryFile(mode="w+b") as archive_stream:
        download_github_zip(ref, archive_stream, limits=limits)

        with process_zip(
            archive_stream,
            extensions=extensions,
            validator=validator,
            folder=ref.folder,
            strip_wrapper=True,
            limits=limits.zip_limits,
            budget=budget,
        ) as processed:
            if ref.folder and not processed.accepted and not processed.rejected:
                _verify_selected_folder_exists(archive_stream, ref.folder)
            yield ref, processed
