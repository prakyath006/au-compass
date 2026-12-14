"""Bounded fixture-only load rehearsal for an isolated loopback release stack."""

import argparse
import json
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection, HTTPException
from math import ceil
from threading import Barrier
from time import perf_counter
from urllib.parse import urlsplit
from uuid import uuid4

MIXED_CASES = [
    {
        "name": "balance",
        "body": {"query": "What is the monthly minimum balance for Maple Savings?"},
        "check": lambda d: d.get("status") == "answered"
        and "INR 1200" in d.get("answer", "")
        and bool(d.get("citations")),
    },
    {
        "name": "comparison",
        "body": {"query": "Compare the monthly minimum balances of Juniper Savings and Maple Savings"},
        "check": lambda d: d.get("status") == "answered"
        and "INR 1200" in d.get("answer", "")
        and len(d.get("citations", [])) >= 2,
    },
    {
        "name": "eligibility",
        "body": {
            "query": "Am I eligible for Juniper Savings?",
            "assessment": {
                "branch": "urban",
                "channel": "online",
                "customer_category": "standard",
                "age": 18,
                "existing_customer": True,
                "monthly_balance": "5000",
            },
        },
        "check": lambda d: d.get("status") == "answered"
        and bool(d.get("execution_traces"))
        and d["execution_traces"][0].get("outcome") == "TRUE"
        and bool(d.get("citations")),
    },
    {
        "name": "fee",
        "body": {
            "query": "Calculate the monthly fee for Juniper Savings",
            "assessment": {
                "branch": "urban",
                "channel": "online",
                "customer_category": "standard",
                "monthly_balance": "0",
            },
        },
        "check": lambda d: d.get("status") == "answered"
        and "INR 80.00" in d.get("answer", "")
        and bool(d.get("execution_traces"))
        and bool(d.get("citations")),
    },
    {
        "name": "permission",
        "body": {"query": "Does Alder Savings allow joint applications?"},
        "check": lambda d: d.get("status") == "answered"
        and "Joint applications are unavailable." in d.get("answer", "")
        and bool(d.get("citations")),
    },
    {
        "name": "abstain",
        "body": {"query": "What is the overdraft interest rate for Juniper Savings?"},
        "check": lambda d: d.get("status") == "abstained" and len(d.get("citations", [])) == 0,
    },
]


def percentile(values: list[float], fraction: float) -> float | None:
    ordered = sorted(values)
    if not ordered:
        return None
    return round(ordered[ceil(len(ordered) * fraction) - 1], 2)


def _send_query(
    host: str,
    port: int,
    release: str,
    idx: int,
    *,
    workload: str,
    distinct_ips: bool,
    timeout: float = 12.0,
) -> tuple[str, float, float | None, bool, str | None]:
    case = MIXED_CASES[0] if workload == "single" else MIXED_CASES[idx % len(MIXED_CASES)]
    body_obj = dict(case["body"])
    body_obj["session_id"] = str(uuid4())
    body = json.dumps(body_obj)
    headers = {"Content-Type": "application/json"}
    if distinct_ips:
        ip = f"198.51.100.{(idx % 200) + 1}"
        headers["X-Real-IP"] = ip
        headers["X-Forwarded-For"] = ip
    started = perf_counter()
    client = HTTPConnection(host, port, timeout=timeout)
    try:
        client.request("POST", "/api/v1/query", body, headers)
        reply = client.getresponse()
        raw = reply.read()
        elapsed_ms = (perf_counter() - started) * 1000
        try:
            payload = json.loads(raw)
        except ValueError:
            payload = {}
        ok = (
            reply.status == 200
            and payload.get("knowledge_release") == release
            and case["check"](payload)
        )
        err = (
            payload.get("error", {}).get("code") or f"non_json_http_{reply.status}"
            if reply.status != 200
            else None
        )
        return str(reply.status), elapsed_ms, payload.get("latency_ms"), ok, err
    except (OSError, HTTPException, ValueError) as exc:
        return "transport_error", (perf_counter() - started) * 1000, None, False, type(exc).__name__
    finally:
        client.close()


def _summarize(records, seconds: float, extra: dict) -> dict:
    codes = Counter(row[0] for row in records)
    errors = Counter(row[4] for row in records if row[4])
    ok_rows = [row for row in records if row[0] == "200"]
    all_ms = [row[1] for row in records]
    ok_ms = [row[1] for row in ok_rows]
    api_ms = [row[2] for row in ok_rows if row[2] is not None]
    correct = sum(1 for row in records if row[3])
    summary = {
        "requests": len(records),
        "status": dict(codes),
        "error_codes": dict(errors),
        "expected_answers": correct,
        "p50_ms_all": percentile(all_ms, 0.50),
        "p95_ms_all": percentile(all_ms, 0.95),
        "p99_ms_all": percentile(all_ms, 0.99),
        "p50_ms_200": percentile(ok_ms, 0.50),
        "p95_ms_200": percentile(ok_ms, 0.95),
        "p99_ms_200": percentile(ok_ms, 0.99),
        "api_p95_ms": percentile(api_ms, 0.95),
        "burst_requests_per_second": round(len(records) / seconds, 2) if seconds > 0 else 0,
        "success_requests_per_second": round(len(ok_rows) / seconds, 2) if seconds > 0 else 0,
    }
    summary.update(extra)
    return summary


def exercise(
    host: str,
    port: int,
    levels: list[int],
    *,
    continue_on_error: bool = False,
    workload: str = "single",
    distinct_ips: bool = False,
    sustained_rps: int = 0,
    sustained_seconds: int = 0,
):
    probe = HTTPConnection(host, port, timeout=8)
    try:
        probe.request("GET", "/readyz")
        response = probe.getresponse()
        if response.status != 200:
            raise ValueError("Local release must report ready")
        info = json.loads(response.read())
        if info.get("mode") != "fixture" or not info.get("knowledge_release", "").startswith("local-"):
            raise ValueError("Only the isolated synthetic release may be measured")
    finally:
        probe.close()

    release = info["knowledge_release"]
    results = []
    for users in levels:
        gate = Barrier(users)

        def query(idx: int, ready=gate):
            ready.wait(timeout=20)
            return _send_query(
                host,
                port,
                release,
                idx,
                workload=workload,
                distinct_ips=distinct_ips,
            )

        started = perf_counter()
        with ThreadPoolExecutor(max_workers=users) as pool:
            records = list(pool.map(query, range(users)))
        seconds = perf_counter() - started
        correct = sum(1 for row in records if row[3])
        stop = correct != len(records)
        results.append(_summarize(records, seconds, {"users": users, "stop": stop}))
        if stop and not continue_on_error:
            break

    sustained = None
    if sustained_rps > 0 and sustained_seconds > 0:
        total = sustained_rps * sustained_seconds
        started = perf_counter()
        futures = []
        with ThreadPoolExecutor(max_workers=max(16, sustained_rps * 2)) as pool:
            for idx in range(total):
                target = started + (idx / sustained_rps)
                now = perf_counter()
                if target > now:
                    time.sleep(target - now)
                futures.append(
                    pool.submit(
                        _send_query,
                        host,
                        port,
                        release,
                        idx,
                        workload=workload,
                        distinct_ips=distinct_ips,
                    )
                )
            records = [f.result() for f in futures]
        seconds = perf_counter() - started
        sustained = _summarize(
            records,
            seconds,
            {"target_rps": sustained_rps, "duration_s": sustained_seconds},
        )

    return {
        "mode": info["mode"],
        "release": release,
        "workload": workload,
        "bursts": results,
        "sustained": sustained,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", default="http://127.0.0.1:55181")
    parser.add_argument("--levels", type=int, nargs="+", default=[1, 10, 25, 50, 100])
    parser.add_argument("--continue-on-error", action="store_true")
    parser.add_argument("--workload", choices=["single", "mixed"], default="single")
    parser.add_argument("--distinct-ips", action="store_true")
    parser.add_argument("--sustained-rps", type=int, default=0)
    parser.add_argument("--sustained-seconds", type=int, default=0)
    parser.add_argument("--allow-docker-service", action="store_true")
    args = parser.parse_args()
    origin = urlsplit(args.origin)
    allowed_hosts = {"127.0.0.1", "::1"} | ({"backend", "frontend"} if args.allow_docker_service else set())
    if (
        origin.scheme != "http"
        or origin.hostname not in allowed_hosts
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
        or args.levels[-1] > 250
        or sum(args.levels) > 500
    ):
        parser.error("Start at one request and use increasing bounded bursts up to 250")
    print(
        json.dumps(
            exercise(
                origin.hostname,
                origin.port,
                args.levels,
                continue_on_error=args.continue_on_error,
                workload=args.workload,
                distinct_ips=args.distinct_ips,
                sustained_rps=args.sustained_rps,
                sustained_seconds=args.sustained_seconds,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
