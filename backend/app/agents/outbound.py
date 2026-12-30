"""Safe HTTP calls to addresses that somebody else chose.

A user's URL must not reach ProofLoop's own network. Each address is resolved once, checked,
and then connected to directly, so that a second DNS answer cannot redirect the request.
"""

import ipaddress
import socket
import ssl
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import urlsplit, urlunsplit

import httpx

MAX_RESPONSE_BYTES = 1_048_576


class UnsafeAddressError(ValueError):
    """The URL is not one that ProofLoop is willing to call."""


class ResponseTooLargeError(ValueError):
    """The other side sent more than ProofLoop reads."""


@dataclass(frozen=True, slots=True)
class Target:
    """A checked URL and the address it resolved to."""

    url: str
    host: str
    address: str


def check_url(url: str, *, allowed_hosts: list[str]) -> Target:
    """Accept public HTTPS addresses, plus any host that the operator listed."""
    try:
        parts = urlsplit(url.strip())
        host, port = parts.hostname, parts.port
    except ValueError as exc:
        raise UnsafeAddressError("This is not a valid URL.") from exc
    if parts.scheme not in ("https", "http") or not host:
        raise UnsafeAddressError("The URL must start with https://.")
    if parts.username or parts.password:
        raise UnsafeAddressError("The URL must not contain a user name or password.")
    trusted = host in {h.lower() for h in allowed_hosts}
    if parts.scheme != "https" and not trusted:
        raise UnsafeAddressError("The URL must use https.")
    try:
        found = socket.getaddrinfo(host, port or 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise UnsafeAddressError(f"The host '{host}' could not be found.") from exc
    addresses = [str(entry[4][0]) for entry in found]
    if not trusted and not all(ipaddress.ip_address(a).is_global for a in addresses):
        raise UnsafeAddressError(f"The host '{host}' points to a private or reserved address.")
    return Target(url=urlunsplit(parts), host=host, address=addresses[0])


@lru_cache
def _tls() -> ssl.SSLContext:
    """Loading the certificate store is slow, so it happens once."""
    return httpx.create_ssl_context(trust_env=False)


def post(target: Target, *, body: bytes, headers: dict[str, str], timeout: float) -> bytes:
    """Send one request to the checked address. Redirects are errors."""
    parts = urlsplit(target.url)
    address = f"[{target.address}]" if ":" in target.address else target.address
    netloc = f"{address}:{parts.port}" if parts.port else address
    host = f"{target.host}:{parts.port}" if parts.port else target.host
    with (
        httpx.Client(
            timeout=timeout, follow_redirects=False, trust_env=False, verify=_tls()
        ) as client,
        client.stream(
            "POST",
            urlunsplit(parts._replace(netloc=netloc)),
            content=body,
            headers={**headers, "Host": host},
            extensions={"sni_hostname": target.host},
        ) as response,
    ):
        if not 200 <= response.status_code < 300:
            raise httpx.HTTPStatusError(
                f"The server answered {response.status_code}.",
                request=response.request,
                response=response,
            )
        received = bytearray()
        for chunk in response.iter_bytes():
            received += chunk
            if len(received) > MAX_RESPONSE_BYTES:
                raise ResponseTooLargeError("The answer was too large.")
    return bytes(received)
