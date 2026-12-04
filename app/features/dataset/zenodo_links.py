import os
from urllib.parse import urlparse


def zenodo_record_url(deposition_id: int | None) -> str | None:
    if deposition_id is None:
        return None

    api_url = os.getenv("ZENODO_API_URL", "").strip()

    if "fakenodo" in api_url:
        parsed = urlparse(api_url)
        if parsed.hostname and parsed.hostname not in ("localhost", "127.0.0.1"):
            base_path = parsed.path.rstrip("/") or "/fakenodo"
            return f"{base_path}/{deposition_id}"
        return f"{api_url.rstrip('/')}/{deposition_id}"

    if "zenodo.org" in api_url and "sandbox" not in api_url:
        return f"https://zenodo.org/record/{deposition_id}"

    return f"https://sandbox.zenodo.org/record/{deposition_id}"
