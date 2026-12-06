"""Validate the embedded model and daemon address before any request."""

import httpx


def embedding_url(host: str, model: str) -> httpx.URL:
    try:
        url = httpx.URL(host)
    except httpx.InvalidURL:
        raise ValueError("The Ollama embedding client requires a loopback HTTP URL") from None
    if (
        url.scheme != "http"
        or url.host not in {"localhost", "127.0.0.1", "::1"}
        or url.userinfo
        or url.raw_path not in {b"", b"/"}
        or url.fragment
    ):
        raise ValueError("The Ollama embedding client requires a loopback HTTP URL")
    if any(marker in model.lower() for marker in (":cloud", "-cloud")):
        raise ValueError("Ollama embeddings require a local model")
    # Use a literal address so localhost does not depend on DNS.
    return url.copy_with(host="127.0.0.1" if url.host == "localhost" else url.host)
