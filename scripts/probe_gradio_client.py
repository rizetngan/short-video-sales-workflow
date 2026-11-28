"""Verify that the pinned gradio_client can inspect SenseVoice without media."""

from __future__ import annotations

import argparse
import json


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--api-name", default="/transcribe")
    args = parser.parse_args()
    try:
        from gradio_client import Client

        client = Client(args.url, verbose=False)
        api = client.view_api(print_info=False, return_format="dict")
        endpoint = (api or {}).get("named_endpoints", {}).get(args.api_name)
        if not isinstance(endpoint, dict):
            raise RuntimeError(f"missing endpoint in gradio_client view_api: {args.api_name}")
        result = {
            "schema_version": "1.0",
            "status": "passed",
            "api_url": args.url,
            "api_name": args.api_name,
            "parameter_count": len(endpoint.get("parameters") or []),
            "return_count": len(endpoint.get("returns") or []),
        }
        exit_code = 0
    except Exception as error:
        result = {
            "schema_version": "1.0",
            "status": "failed",
            "api_url": args.url,
            "api_name": args.api_name,
            "error": f"{type(error).__name__}:{error}",
        }
        exit_code = 1
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
