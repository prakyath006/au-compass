"""Bounded fixture-only load rehearsal for an isolated loopback release stack."""

import argparse
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection, HTTPException
from math import ceil
from threading import Barrier
from time import perf_counter
from urllib.parse import urlsplit


def percentile(values, fraction):
    ordered = sorted(values)
    if not ordered:
        return None
    return round(ordered[ceil(len(ordered) * fraction) - 1], 2)


def exercise(host, port, levels):
    probe = HTTPConnection(host, port, timeout=8)
    try:
        probe.request("GET", "/readyz")
        response = probe.getresponse()
        if response.status != 200:
            raise ValueError("Local release must report ready")
        info = json.loads(response.read())
        if info.get("mode") != "fixture" or not info.get(
            "knowledge_release", ""
        ).startswith("local-"):
            raise ValueError("Only the isolated synthetic release may be measured")
    finally:
        probe.close()
    results = []
    body = json.dumps(
        {"query": "What is the monthly minimum balance for Maple Savings?"}
    )
    for users in levels:
        gate = Barrier(users)

        def query(_, ready=gate):
            ready.wait(timeout=15)
            started = perf_counter()
            client = HTTPConnection(host, port, timeout=8)
            try:
                client.request(
                    "POST", "/api/v1/query", body, {"Content-Type": "application/json"}
                )
                reply = client.getresponse()
                payload = json.loads(reply.read())
                return (
                    str(reply.status),
                    (perf_counter() - started) * 1000,
                    payload.get("latency_ms"),
                    reply.status == 200
                    and payload.get("status") == "answered"
                    and payload.get("knowledge_release") == info["knowledge_release"]
                    and "INR 1200" in payload.get("answer", "")
                    and bool(payload.get("citations")),
                )
            except (OSError, HTTPException, ValueError):
                return "transport_error", (perf_counter() - started) * 1000, None, False
            finally:
                client.close()

        started = perf_counter()
        with ThreadPoolExecutor(max_workers=users) as pool:
            records = list(pool.map(query, range(users)))
        seconds = perf_counter() - started
        codes = Counter(row[0] for row in records)
        correct = sum(row[3] for row in records)
        result = {
            "users": users,
            "requests": len(records),
            "status": dict(codes),
            "expected_answers": correct,
            "p50_ms_all": percentile([row[1] for row in records], 0.50),
            "p95_ms_all": percentile([row[1] for row in records], 0.95),
            "api_p95_ms": percentile(
                [row[2] for row in records if row[2] is not None], 0.95
            ),
            "burst_requests_per_second": round(len(records) / seconds, 2),
            "stop": correct != len(records),
        }
        results.append(result)
        if result["stop"]:
            break
    return {
        "mode": info["mode"],
        "release": info["knowledge_release"],
        "bursts": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", default="http://127.0.0.1:55181")
    parser.add_argument("--levels", type=int, nargs="+", default=[1, 10, 25, 50, 100])
    args = parser.parse_args()
    origin = urlsplit(args.origin)
    if (
        origin.scheme != "http"
        or origin.hostname not in {"127.0.0.1", "::1"}
        or not origin.port
        or origin.username
        or origin.password
        or origin.query
        or origin.fragment
        or origin.path not in {"", "/"}
    ):
        parser.error("Use an explicit isolated HTTP loopback origin and port")
    if (
        args.levels[0] != 1
        or sorted(set(args.levels)) != args.levels
        or args.levels[-1] > 100
        or sum(args.levels) > 186
    ):
        parser.error("Start at one request and use increasing bounded bursts up to 100")
    print(json.dumps(exercise(origin.hostname, origin.port, args.levels), indent=2))


if __name__ == "__main__":
    main()
