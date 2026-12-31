from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def normalize_asyncpg_url(database_url: str) -> str:
    """Convert standard Postgres URLs (e.g. from Neon/Render) into asyncpg-compatible URLs."""
    url = database_url.strip()
    if url.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://") :]

    parts = urlsplit(url)
    if not parts.query:
        return url

    params: list[tuple[str, str]] = []
    for key, val in parse_qsl(parts.query, keep_blank_values=True):
        k_low = key.lower()
        if k_low == "channel_binding":
            # asyncpg does not accept libpq's channel_binding query parameter
            continue
        if k_low == "sslmode":
            if val.lower() in {"require", "verify-ca", "verify-full"}:
                params.append(("ssl", "require"))
            continue
        params.append((key, val))

    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(params), parts.fragment))
