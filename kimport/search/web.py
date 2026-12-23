"""Requests to the web sites: HTTPS only, bounded in time and in size."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional, Sequence, Tuple, Union

from kimport import __version__
from kimport.search.found import SearchError

TIMEOUT = 20                            # seconds without an answer
MAX_BYTES = 20 * 1024 * 1024

Fields = Union[Dict[str, Any], Sequence[Tuple[str, Any]]]


def fetch(url: str, form: Optional[Fields] = None) -> bytes:
    """GET, or POST when there is a ``form``."""
    if not url.startswith("https://"):
        raise SearchError(f"not a secure address: {url}")
    host = urllib.parse.urlsplit(url).hostname
    data = urllib.parse.urlencode(form).encode("ascii") if form is not None else None
    request = urllib.request.Request(url, data, {"User-Agent": f"kimport/{__version__}",
                                                 "Accept": "application/json, */*"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as answer:
            if not answer.url.startswith("https://"):
                raise SearchError(f"{host} sent back an address that is not secure")
            body = answer.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        raise SearchError(f"{host} refused the request (error {e.code})") from e
    except (OSError, ValueError) as e:                     # URLError is an OSError
        raise SearchError(f"{host} cannot be reached: {getattr(e, 'reason', e)}") from e
    if len(body) > MAX_BYTES:
        raise SearchError(f"the answer of {host} is too large")
    return body


def fetch_json(url: str, form: Optional[Fields] = None) -> Any:
    try:
        return json.loads(fetch(url, form).decode("utf-8"))
    except ValueError as e:
        raise SearchError(f"unexpected answer from {urllib.parse.urlsplit(url).hostname}") from e
