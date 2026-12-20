"""URL normalization shared by live validation and web search citations.

Keeping one rule for article URLs and cited URLs lets the live validation
runner compare them directly: both sides strip fragments and tracking query
parameters, lowercase the scheme and host, and drop a default port.
"""

from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# Tracking query parameters removed by :func:`normalize_url`. ``utm_*`` is
# matched by prefix; the rest are exact names (case-insensitive).
TRACKING_QUERY_PREFIXES: tuple[str, ...] = ("utm_",)
TRACKING_QUERY_PARAMS: frozenset[str] = frozenset(
    {
        "_ga",
        "_gl",
        "_hsenc",
        "_hsmi",
        "fbclid",
        "gclid",
        "gbraid",
        "igshid",
        "li_fat_id",
        "mc_cid",
        "mc_eid",
        "msclkid",
        "mkt_tok",
        "twclid",
        "wbraid",
        "yclid",
    }
)


def is_tracking_param(name: str) -> bool:
    """Return True for a tracking query parameter name (case-insensitive)."""
    lowered = name.lower()
    if lowered in TRACKING_QUERY_PARAMS:
        return True
    return any(lowered.startswith(prefix) for prefix in TRACKING_QUERY_PREFIXES)


def normalize_url(url: str) -> str:
    """Return ``url`` without tracking parameters and fragments.

    The scheme is lowercased but otherwise preserved (``https`` is kept), the
    host is lowercased, a default port for the scheme is dropped, and query
    parameters are kept in their original order unless their name is a
    tracking parameter (:data:`TRACKING_QUERY_PREFIXES`,
    :data:`TRACKING_QUERY_PARAMS`). Path case and a trailing slash are kept.

    Raises:
        ValueError: If ``url`` is not an absolute http(s) URL.
    """
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError(f"not an absolute http(s) URL: {url!r}")

    userinfo = ""
    if parts.username is not None:
        userinfo = parts.username
        if parts.password is not None:
            userinfo = f"{userinfo}:{parts.password}"
        userinfo = f"{userinfo}@"

    port = ""
    if parts.port is not None:
        default_port = 443 if scheme == "https" else 80
        if parts.port != default_port:
            port = f":{parts.port}"

    query = urlencode(
        [
            (name, value)
            for name, value in parse_qsl(parts.query, keep_blank_values=True)
            if not is_tracking_param(name)
        ]
    )
    return urlunsplit((scheme, f"{userinfo}{parts.hostname.lower()}{port}", parts.path, query, ""))


__all__ = [
    "TRACKING_QUERY_PARAMS",
    "TRACKING_QUERY_PREFIXES",
    "is_tracking_param",
    "normalize_url",
]
