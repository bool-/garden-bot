"""Checks and lookups for the remote control API settings (no Qt, no network)."""

import ipaddress
from typing import Optional

MIN_TOKEN_LENGTH = 16


def classify_bind(bind) -> str:
    """'loopback', 'private', 'all' (every interface), 'public' or 'unknown'
    (a host name, which could resolve to anything)."""
    host = str(bind or "").strip().strip("[]")
    if not host:
        return "all"  # an empty host means every interface
    if host.lower() == "localhost":
        return "loopback"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "unknown"
    ip = getattr(ip, "ipv4_mapped", None) or ip
    if ip.is_unspecified:
        return "all"
    if ip.is_loopback:
        return "loopback"
    # "not is_global" also covers the shared range (RFC 6598) that mesh VPNs
    # use, which is_private leaves out.
    if not ip.is_multicast and (ip.is_private or not ip.is_global):
        return "private"
    return "public"


def bind_warning(bind) -> Optional[str]:
    """Why this bind address is risky, or None if it is loopback/private."""
    kind = classify_bind(bind)
    if kind in ("loopback", "private"):
        return None
    reason = {
        "all": "listens on EVERY network interface",
        "public": "is a PUBLIC address",
        "unknown": "is a host name, not a known loopback or private address",
    }[kind]
    return (f"remote.bind {str(bind)!r} {reason}. The control API is plain HTTP: "
            "bind it to loopback or a private network address instead.")


def token_problem(token) -> Optional[str]:
    """Why a configured token is unusable, or None. An empty token is fine
    here: one is generated on first start."""
    if not token:
        return None
    if not isinstance(token, str):
        return "remote.token must be a string"
    if len(token) < MIN_TOKEN_LENGTH:
        return (f"remote.token is shorter than {MIN_TOKEN_LENGTH} characters. Use a longer one, "
                "or remove it and a random token is created on the next start")
    return None


def resolve_remote_url(arg: str, env: Optional[str], configured) -> str:
    """The URL for --remote: the argument, then the environment, then the
    config's remote_url. Empty string if none is set."""
    for value in (arg, env, configured):
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""
