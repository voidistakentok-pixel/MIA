"""Call every GET endpoint in the API's OpenAPI schema and report the status codes.

Usage: MIA_API_KEY=... python scripts/smoke_endpoints.py https://host [--json out.json]

A 2xx/3xx/4xx answer passes (a 404 for an unknown ticker is valid); a 5xx, a timeout or a connection
error fails. Path parameters get sample values, and required query parameters get their schema
default or a sample. The API key is read from the environment and never printed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

SAMPLE_STRING = "AAPL"
SAMPLE_INT = 1
TIMEOUT = 60
# Cloudflare rejects the default Python-urllib agent with 403, so send a descriptive one.
USER_AGENT = "mia-smoke-test/1.0"


def sample_value(schema: dict, name: str) -> str:
    if "default" in schema and schema["default"] is not None:
        return (
            str(schema["default"]).lower()
            if isinstance(schema["default"], bool)
            else str(schema["default"])
        )
    kind = schema.get("type")
    if kind in ("integer", "number"):
        return str(SAMPLE_INT)
    if kind == "boolean":
        return "false"
    if schema.get("enum"):
        return str(schema["enum"][0])
    if "date" in name:
        return "2025-01-02"
    return SAMPLE_STRING


def build_url(base: str, path: str, operation: dict, components: dict) -> str:
    url = base.rstrip("/") + path
    query: dict[str, str] = {}
    for param in operation.get("parameters", []):
        schema = param.get("schema", {})
        if "$ref" in schema:
            schema = components.get(schema["$ref"].rsplit("/", 1)[-1], {})
        if param.get("in") == "path":
            url = url.replace(
                "{" + param["name"] + "}", urllib.parse.quote(sample_value(schema, param["name"]))
            )
        elif param.get("in") == "query" and param.get("required"):
            query[param["name"]] = sample_value(schema, param["name"])
    if query:
        url += "?" + urllib.parse.urlencode(query)
    return url


def call(url: str, api_key: str | None) -> tuple[int, float, str]:
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    if api_key:
        headers["X-API-Key"] = api_key
    req = urllib.request.Request(url, headers=headers)
    started = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as res:
            status, body = res.status, res.read(200).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        status, body = exc.code, exc.read(200).decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return 0, time.monotonic() - started, str(exc)[:200]
    return status, time.monotonic() - started, body.replace("\n", " ")[:200]


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("base", help="API origin, e.g. https://mia.example.com")
    parser.add_argument("--json", dest="json_out", help="also write the results to this file")
    args = parser.parse_args()
    api_key = os.environ.get("MIA_API_KEY") or None

    spec = json.loads(call_raw(args.base.rstrip("/") + "/openapi.json", api_key))
    components = spec.get("components", {}).get("schemas", {})
    results = []
    for path, methods in sorted(spec.get("paths", {}).items()):
        operation = methods.get("get")
        if not operation:
            continue
        url = build_url(args.base, path, operation, components)
        status, seconds, body = call(url, api_key)
        results.append(
            {"path": path, "url": url, "status": status, "seconds": round(seconds, 2), "body": body}
        )

    failed = [r for r in results if r["status"] == 0 or r["status"] >= 500]
    for r in results:
        mark = "FAIL" if r in failed else "ok  "
        print(f"{mark} {r['status']:>3} {r['seconds']:>6}s  {r['path']}")
    ok = len(results) - len(failed)
    print(f"\n{ok}/{len(results)} GET endpoints answered without a server error")
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump(results, fh, indent=2)
    return 1 if failed else 0


def call_raw(url: str, api_key: str | None) -> str:
    req = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": USER_AGENT}
        | ({"X-API-Key": api_key} if api_key else {}),
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT) as res:
        return res.read().decode("utf-8")


if __name__ == "__main__":
    sys.exit(main())
