"""Experimental DNS-pinned HTTP transport.

This module is a prototype, not a production security certification.

The caller must resolve and validate the destination hostname before
creating a session. The transport connects to the supplied validated IP
while retaining the original hostname for HTTP and TLS identity.
"""

import ipaddress
import socket
import sys
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from requests.exceptions import InvalidURL, ProxyError

from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.exceptions import (
    ConnectTimeoutError,
    NameResolutionError,
    NewConnectionError,
)
from urllib3.poolmanager import (
    PoolKey,
    PoolManager,
    _default_key_normalizer,
)
from urllib3.util import connection as urllib3_connection


def _normalize_pool_key(request_context):
    """Normalize a pool key without its pin.

    Each experimental session is restricted to one origin and one pin,
    so a separate pool-key field is unnecessary.
    """
    context = dict(request_context)
    context.pop("pinned_ip", None)
    return _default_key_normalizer(PoolKey, context)


class _PinnedSocketMixin:
    """Connect to a literal validated IP instead of resolving the hostname."""

    def __init__(self, *args, pinned_ip, **kwargs):
        self.pinned_ip = str(ipaddress.ip_address(pinned_ip))
        super().__init__(*args, **kwargs)

    def _new_conn(self):
        try:
            # This receives a literal IP, not the original domain name.
            # urllib3 may call getaddrinfo internally, but only for this
            # literal address, not for the original hostname.
            sock = urllib3_connection.create_connection(
                (self.pinned_ip, self.port),
                self.timeout,
                source_address=self.source_address,
                socket_options=self.socket_options,
            )
        except socket.gaierror as exc:
            raise NameResolutionError(self.host, self, exc) from exc
        except socket.timeout as exc:
            raise ConnectTimeoutError(
                self,
                f"Connection to {self.host} timed out.",
            ) from exc
        except OSError as exc:
            raise NewConnectionError(
                self,
                f"Failed to connect to pinned address: {type(exc).__name__}",
            ) from exc

        sys.audit("http.client.connect", self, self.host, self.port)
        return sock


class DNSPinnedHTTPConnection(_PinnedSocketMixin, HTTPConnection):
    """HTTP connection using a validated IP address."""


class DNSPinnedHTTPSConnection(_PinnedSocketMixin, HTTPSConnection):
    """HTTPS connection preserving the original TLS hostname."""


class DNSPinnedHTTPConnectionPool(HTTPConnectionPool):
    ConnectionCls = DNSPinnedHTTPConnection


class DNSPinnedHTTPSConnectionPool(HTTPSConnectionPool):
    ConnectionCls = DNSPinnedHTTPSConnection


class DNSPinnedPoolManager(PoolManager):
    """Pool manager for an isolated, single-pin session."""

    pool_classes_by_scheme = {
        "http": DNSPinnedHTTPConnectionPool,
        "https": DNSPinnedHTTPSConnectionPool,
    }

    key_fn_by_scheme = {
        "http": _normalize_pool_key,
        "https": _normalize_pool_key,
    }


class DNSPinnedHTTPAdapter(HTTPAdapter):
    """Requests adapter restricted to one origin and one validated IP."""

    def __init__(self, pinned_ip, expected_scheme, expected_hostname,
                 expected_port):
        self.pinned_ip = str(ipaddress.ip_address(pinned_ip))

        if not ipaddress.ip_address(self.pinned_ip).is_global:
            raise ValueError("Pinned destination must be a public IP address.")

        self.expected_scheme = expected_scheme.lower()
        self.expected_hostname = expected_hostname.rstrip(".").lower()
        self.expected_port = expected_port

        if self.expected_scheme not in ("http", "https"):
            raise ValueError("Only HTTP and HTTPS are supported.")

        super().__init__(
            pool_connections=1,
            pool_maxsize=1,
            max_retries=0,
            pool_block=True,
        )

    def init_poolmanager(self, connections, maxsize, block=False, **pool_kwargs):
        self._pool_connections = connections
        self._pool_maxsize = maxsize
        self._pool_block = block

        self.poolmanager = DNSPinnedPoolManager(
            num_pools=1,
            maxsize=1,
            block=True,
            pinned_ip=self.pinned_ip,
            **pool_kwargs,
        )

    def get_connection_with_tls_context(
        self, request, verify, proxies=None, cert=None
    ):
        if proxies and any(proxies.values()):
            raise ProxyError("Proxies are not permitted by DNS-pinned transport.")

        parsed = urlsplit(request.url)
        hostname = (parsed.hostname or "").rstrip(".").lower()

        try:
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
        except ValueError as exc:
            raise InvalidURL("Invalid destination port.") from exc

        if (
            parsed.scheme.lower() != self.expected_scheme
            or hostname != self.expected_hostname
            or port != self.expected_port
        ):
            raise InvalidURL(
                "Request destination does not match the pinned origin."
            )

        if verify is not True:
            raise InvalidURL(
                "DNS-pinned transport requires TLS certificate verification."
            )

        return super().get_connection_with_tls_context(
            request,
            verify=True,
            proxies={},
            cert=cert,
        )


def create_pinned_session(url, pinned_ip):
    """Create a session restricted to one URL origin and one validated IP.

    The caller is responsible for validating the URL and resolving all
    DNS answers before selecting pinned_ip.

    Use allow_redirects=False and validate every redirect independently.
    Close the returned session after the request.
    """
    if not isinstance(url, str) or not url.strip():
        raise ValueError("A non-empty URL is required.")

    parsed = urlsplit(url.strip())

    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise ValueError("Only valid HTTP and HTTPS URLs are supported.")

    if parsed.username or parsed.password:
        raise ValueError("URL credentials are not permitted.")

    hostname = parsed.hostname.rstrip(".").lower()

    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise ValueError("Invalid destination port.") from exc

    adapter = DNSPinnedHTTPAdapter(
        pinned_ip=pinned_ip,
        expected_scheme=parsed.scheme,
        expected_hostname=hostname,
        expected_port=port,
    )

    session = requests.Session()
    session.trust_env = False
    session.verify = True
    session.max_redirects = 0

    # Both schemes use the same restrictive adapter. The adapter rejects
    # any request that does not match its expected origin.
    session.mount("http://", adapter)
    session.mount("https://", adapter)

    session.headers.update({
        "User-Agent": "NeurocorResearchBot/0.1 (+DNS-pinned transport)"
    })

    return session
