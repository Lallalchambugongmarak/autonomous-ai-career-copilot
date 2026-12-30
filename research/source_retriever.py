"""Bounded HTML source retrieval for the research platform.

Retrieved content is untrusted evidence, not verified fact.
This module does not perform independent factual verification.
"""

from __future__ import annotations

import ipaddress
import math
import socket
from dataclasses import asdict, dataclass
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup


DEFAULT_TIMEOUT = (5, 15)
DEFAULT_MAX_BYTES = 1_000_000
DEFAULT_MAX_REDIRECTS = 3


@dataclass
class SourceRetrievalResult:
    source_url: str
    final_url: str | None
    retrieval_status: str
    title: str
    content: str
    content_type: str
    error: str | None
    independently_verified: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def _validate_public_url(url: str) -> tuple[bool, str | None]:
    """Perform preliminary URL and public-address validation."""
    try:
        parsed = urlparse(url)

        if parsed.scheme not in ("http", "https"):
            return False, "Only HTTP and HTTPS URLs are allowed."

        if not parsed.hostname:
            return False, "URL must contain a hostname."

        if parsed.username or parsed.password:
            return False, "URLs containing credentials are not allowed."

        hostname = parsed.hostname.rstrip(".").lower()

        if hostname == "localhost" or hostname.endswith(".localhost"):
            return False, "Localhost destinations are not allowed."

        try:
            literal_ip = ipaddress.ip_address(hostname)
            addresses = [literal_ip]
        except ValueError:
            try:
                records = socket.getaddrinfo(
                    hostname,
                    parsed.port or (443 if parsed.scheme == "https" else 80),
                    type=socket.SOCK_STREAM,
                )
                addresses = [
                    ipaddress.ip_address(record[4][0])
                    for record in records
                ]
            except (OSError, ValueError):
                return False, "Hostname could not be resolved safely."

        if not addresses:
            return False, "Hostname did not resolve to an address."

        if any(not address.is_global for address in addresses):
            return False, "Non-public network destinations are not allowed."

        return True, None

    except (TypeError, ValueError):
        return False, "Invalid URL."


def _failure(
    source_url: str,
    status: str,
    error: str,
    final_url: str | None = None,
    content_type: str = "",
) -> SourceRetrievalResult:
    return SourceRetrievalResult(
        source_url=source_url,
        final_url=final_url,
        retrieval_status=status,
        title="",
        content="",
        content_type=content_type,
        error=error,
        independently_verified=False,
    )


def retrieve_source(
    url: str,
    *,
    timeout: tuple[int, int] = DEFAULT_TIMEOUT,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_redirects: int = DEFAULT_MAX_REDIRECTS,
) -> SourceRetrievalResult:
    """Retrieve and extract a bounded public HTML page.

    Network access is performed only when this function is called.
    Redirect destinations are validated before each subsequent request.
    """

    if not isinstance(url, str) or not url.strip():
        return _failure(str(url), "invalid_input", "A non-empty URL is required.")

    # Validate response-size configuration.
    if (
        isinstance(max_bytes, bool)
        or not isinstance(max_bytes, int)
        or max_bytes <= 0
    ):
        return _failure(
            url,
            "invalid_input",
            "max_bytes must be a positive integer.",
        )

    # Validate redirect configuration.
    if (
        isinstance(max_redirects, bool)
        or not isinstance(max_redirects, int)
        or max_redirects < 0
    ):
        return _failure(
            url,
            "invalid_input",
            "max_redirects must be a non-negative integer.",
        )

    # Validate the connect/read timeout tuple before network access.
    if (
        not isinstance(timeout, tuple)
        or len(timeout) != 2
        or any(
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or value <= 0
            for value in timeout
        )
    ):
        return _failure(
            url,
            "invalid_input",
            "timeout must contain two finite positive numbers.",
        )

    current_url = url.strip()
    session = None

    try:
        for redirect_count in range(max_redirects + 1):
            # Validate the destination before creating a session or
            # performing any network request.
            valid, reason = _validate_public_url(current_url)
            if not valid:
                return _failure(
                    url, "blocked_url", reason or "URL validation failed.",
                    final_url=current_url,
                )

            # Create the session only after the first URL is validated.
            if session is None:
                session = requests.Session()

                # Do not inherit environment proxy or authentication settings.
                # Keep TLS certificate verification enabled.
                session.trust_env = False
                session.verify = True

                session.headers.update({
                    "User-Agent": "NeurocorResearchBot/0.1 (+source retrieval)"
                })

            try:
                response = session.get(
                    current_url,
                    timeout=timeout,
                    stream=True,
                    allow_redirects=False,
                )
            except requests.Timeout:
                return _failure(
                    url, "timeout", "The source request timed out.",
                    final_url=current_url,
                )
            except requests.RequestException as exc:
                return _failure(
                    url, "request_error",
                    f"Source request failed: {type(exc).__name__}.",
                    final_url=current_url,
                )

            with response:
                if response.status_code in (301, 302, 303, 307, 308):
                    location = response.headers.get("Location")
                    if not location:
                        return _failure(
                            url, "invalid_redirect",
                            "Redirect response did not contain a Location header.",
                            final_url=current_url,
                        )

                    if redirect_count >= max_redirects:
                        return _failure(
                            url, "redirect_limit",
                            "Maximum redirect count exceeded.",
                            final_url=current_url,
                        )

                    current_url = urljoin(current_url, location)
                    continue

                if response.status_code < 200 or response.status_code >= 300:
                    return _failure(
                        url, "http_error",
                        f"Source returned HTTP {response.status_code}.",
                        final_url=current_url,
                    )

                content_type = response.headers.get("Content-Type", "")
                media_type = content_type.split(";", 1)[0].strip().lower()

                if media_type not in ("text/html", "application/xhtml+xml"):
                    return _failure(
                        url, "unsupported_content_type",
                        "Only HTML and XHTML responses are supported.",
                        final_url=current_url,
                        content_type=content_type,
                    )

                declared_size = response.headers.get("Content-Length")
                if declared_size:
                    try:
                        if int(declared_size) > max_bytes:
                            return _failure(
                                url, "response_too_large",
                                "Declared response size exceeds the configured limit.",
                                final_url=current_url,
                                content_type=content_type,
                            )
                    except ValueError:
                        pass

                body = bytearray()
                try:
                    for chunk in response.iter_content(chunk_size=8192):
                        if not chunk:
                            continue
                        body.extend(chunk)
                        if len(body) > max_bytes:
                            return _failure(
                                url, "response_too_large",
                                "Response exceeded the configured size limit.",
                                final_url=current_url,
                                content_type=content_type,
                            )
                except requests.RequestException:
                    return _failure(
                        url, "request_error",
                        "The response stream could not be read completely.",
                        final_url=current_url,
                        content_type=content_type,
                    )

                soup = BeautifulSoup(bytes(body), "html.parser")

                for element in soup(
                    ["script", "style", "noscript", "svg", "iframe"]
                ):
                    element.decompose()

                title = (
                    soup.title.get_text(" ", strip=True)
                    if soup.title else ""
                )

                content = soup.get_text(" ", strip=True)

                return SourceRetrievalResult(
                    source_url=url,
                    final_url=current_url,
                    retrieval_status="retrieved",
                    title=title,
                    content=content,
                    content_type=content_type,
                    error=None,
                    independently_verified=False,
                )

        return _failure(
            url, "redirect_limit", "Maximum redirect count exceeded.",
            final_url=current_url,
        )

    finally:
        if session is not None:
            session.close()
