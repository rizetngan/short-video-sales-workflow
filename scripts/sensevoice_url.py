"""Canonical SenseVoice base URL validation shared by probes and media calls."""

from __future__ import annotations

import argparse
import json
from urllib.parse import unquote, urlsplit, urlunsplit


def normalize_url(value: str) -> str:
    raw = value.strip().rstrip("/")
    parts = urlsplit(raw)
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        raise ValueError("SenseVoice URL must be an absolute HTTP(S) URL")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("SenseVoice URL must not contain credentials, query, or fragment")
    try:
        port = parts.port
    except ValueError as error:
        raise ValueError("SenseVoice URL contains an invalid port") from error
    decoded_segments = [unquote(segment) for segment in parts.path.split("/")]
    if any(segment in {".", ".."} for segment in decoded_segments):
        raise ValueError("SenseVoice URL path must not contain dot segments")
    host = parts.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    default_port = 443 if parts.scheme.lower() == "https" else 80
    authority = host if port in {None, default_port} else f"{host}:{port}"
    return urlunsplit((parts.scheme.lower(), authority, parts.path.rstrip("/"), "", ""))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    args = parser.parse_args()
    try:
        result = {"status": "passed", "url": normalize_url(args.url)}
        exit_code = 0
    except Exception as error:
        result = {"status": "failed", "error": f"{type(error).__name__}:{error}"}
        exit_code = 1
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
