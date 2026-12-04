"""Keeps RPC URLs out of logs, error messages and the meta file.

Keyed endpoints (Infura, Alchemy) carry the API key in the URL path, and
HTTP errors from the requests library quote the full URL ("403 Client
Error ... for url: https://mainnet.infura.io/v3/<key>"). Every URL from
.env is registered here, and everything the fetcher logs passes through
redact(), so a key never reaches the console, a log file or a commit.
"""

import logging
from urllib.parse import urlsplit

# Secret text -> what to print instead. Filled once at start-up.
_replacements: dict[str, str] = {}


def mask_url(url: str) -> str:
    """Scheme and host only: enough to tell endpoints apart, no path or key."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}/***"


def register_url(url: str) -> None:
    """Mask this URL from now on. Its path is registered on its own as well,
    because some errors quote only the path."""
    masked = mask_url(url)
    _replacements[url] = masked
    path = urlsplit(url).path
    if len(path) > 1:
        _replacements[path] = "/***"


def redact(text: str) -> str:
    # Longest first, so the full URL is replaced before its bare path.
    for secret in sorted(_replacements, key=len, reverse=True):
        text = text.replace(secret, _replacements[secret])
    return text


class RedactFilter(logging.Filter):
    """Logging filter that redacts each record's final message text."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = ()
        return True


def install_log_redaction() -> None:
    """Attach the filter to every root handler (call after basicConfig)."""
    for handler in logging.getLogger().handlers:
        handler.addFilter(RedactFilter())
