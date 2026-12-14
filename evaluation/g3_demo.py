"""Exercise the isolated G3 Compose stack with an administrator token supplied in the environment."""

import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor
from statistics import median
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:58003")
    parser.add_argument(
        "--keep-updated",
        action="store_true",
        help="Leave the updated release active for browser capture",
    )
    parser.add_argument(
        "--removal-only",
        action="store_true",
        help="Verify removal after browser capture",
    )
    args = parser.parse_args()
    token = os.environ["COMPASS_ADMIN_TOKEN"]
    observations = {}

    def request(
        path, body=None, *, authorized=True, expected=200, media="application/json"
    ):
        headers = {"Content-Type": media}
        if authorized:
            headers["Authorization"] = "Bearer " + token
        payload = (
            body
            if isinstance(body, bytes)
            else json.dumps(body).encode()
            if body is not None
            else None
        )
        query = Request(args.base + "/api/v1" + path, data=payload, headers=headers)
        try:
            result = urlopen(query, timeout=15)
        except HTTPError as error:
            result = error
        with result:
            raw = json.load(result)
            if result.status != expected:
                raise AssertionError(
                    f"{path} returned {result.status} instead of {expected}"
                )
            return raw

    def status():
        return request("/admin/status")

    def wait(job_id=None):
        deadline = monotonic() + 25
        while monotonic() < deadline:
            jobs = status()["jobs"]
            job = (
                next((item for item in jobs if item["id"] == job_id), None)
                if job_id
                else next(
                    (item for item in jobs if item["trigger"] == "scheduled"), None
                )
            )
            if job and job["state"] in {"complete", "failed"}:
                return job
            sleep(0.25)
        raise AssertionError("refresh worker did not finish")

    def enqueue(scenario):
        return request("/admin/refresh", {"scenario": scenario}, expected=202)["job_id"]

    def refresh(scenario):
        return wait(enqueue(scenario))

    def state(release):
        return next(
            item for item in status()["releases"] if item["release_id"] == release
        )

    def approve(candidate):
        items = state(candidate)["required_reviews"]
        for item in items:
            request(
                f"/admin/releases/{candidate}/review",
                {
                    "item_id": item,
                    "decision": "approved",
                    "rationale": "Reviewed explicit synthetic scenario and regression gate",
                },
            )
        return items

    def switch(candidate, action="activate", expected=200):
        return request(f"/admin/releases/{candidate}/{action}", {}, expected=expected)

    def ask(product="Juniper", *, question=None, **extra):
        return request(
            "/query",
            {
                "query": question
                or f"What is the monthly minimum balance for {product} Savings?",
                **extra,
            },
            authorized=False,
        )

    def amount(payload, expected):
        assert (
            payload["status"] == "answered"
            and f"INR {expected}." in payload["answer"]
            and payload["citations"]
        )

    def elapsed(job):
        from datetime import datetime

        return round(
            (
                datetime.fromisoformat(job["finished_at"])
                - datetime.fromisoformat(job["started_at"])
            ).total_seconds()
            * 1000
        )

    def show_removed():
        updated = status()["active"]
        removed = refresh("removed")
        assert removed["state"] == "complete" and any(
            change["kind"] == "removed" for change in removed["impact"]["changes"]
        )
        assert ask()["status"] == "abstained"
        amount(ask("Maple"), 1200)
        assert (
            removed["candidate"]
            and state(removed["candidate"])["required_reviews"] == []
        )
        switch(removed["candidate"])
        switch(updated, "rollback", expected=409)
        observations["confirmed_removal"] = {
            "candidate": removed["candidate"],
            "ms": elapsed(removed),
            "juniper": ask()["status"],
            "maple": ask("Maple")["status"],
        }

    if args.removal_only:
        show_removed()
        print(json.dumps(observations, indent=2))
        return

    request("/admin/status", authorized=False, expected=401)
    request("/admin/refresh", {"scenario": "updated"}, authorized=False, expected=401)
    request(
        "/admin/releases/untrusted/review",
        {"item_id": "0" * 64, "decision": "approved", "rationale": "test"},
        authorized=False,
        expected=401,
    )
    scheduled = wait()
    assert scheduled["state"] == "complete"
    original = status()["active"]
    identical = [refresh("original"), refresh("original")]
    assert status()["active"] == original and all(
        job["candidate"] is None for job in identical
    )
    assert all(not job["impact"]["changes"] for job in identical)
    observations["unchanged"] = {
        "scheduled": scheduled["id"],
        "manual_runs": [job["id"] for job in identical],
        "ms": [elapsed(job) for job in identical],
        "active": original,
    }

    baseline_id = enqueue("baseline")
    request("/admin/refresh", {"scenario": "baseline"}, expected=409)
    baseline = wait(baseline_id)
    if not baseline["candidate"]:
        raise AssertionError(
            f"Baseline staging failed: {baseline['state']} ({baseline['fatal_reason']})"
        )
    baseline_release = baseline["candidate"]
    switch(baseline_release, expected=409)
    previous_items = approve(baseline_release)
    assert previous_items
    switch(baseline_release)
    before = [ask() for _ in range(5)]
    for result in before:
        amount(result, 5000)

    for scenario in ("temporary", "timeout"):
        job = refresh(scenario)
        assert (
            job["state"] == "failed"
            and not job["candidate"]
            and not job["impact"]["quarantined_versions"]
        )
        amount(ask(), 5000)
        observed_reasons = {row["reason"] for row in status()["attempts"]}
        assert (
            "HTTP 503" if scenario == "temporary" else "request timed out"
        ) in observed_reasons
        observations[scenario] = {"job": job["id"], "ms": elapsed(job)}

    invalid = refresh("invalid")
    assert (
        invalid["candidate"] and state(invalid["candidate"])["state"] == "quarantined"
    )
    assert any(not check["passed"] for check in state(invalid["candidate"])["checks"])
    switch(invalid["candidate"], expected=409)
    assert ask()["status"] == "abstained"
    assert (
        ask(question="Compare Juniper Savings and Maple Savings")["status"]
        == "abstained"
    )
    assert ask(question="Am I eligible for Juniper Savings?")["status"] == "abstained"
    unaffected = [ask("Maple") for _ in range(3)]
    for result in unaffected:
        amount(result, 1200)
    observations["invalid"] = {
        "job": invalid["id"],
        "candidate": invalid["candidate"],
        "ms": elapsed(invalid),
        "affected": len(invalid["impact"]["affected"]),
        "unaffected_available": len(unaffected),
    }

    changed = refresh("updated")
    candidate = changed["candidate"]
    assert candidate and state(candidate)["state"] == "pending_approval"
    assert changed["impact"]["affected"] and all(
        check["passed"] for check in state(candidate)["checks"]
    )
    assert ask()["status"] == "abstained"
    request(
        f"/admin/releases/{candidate}/review",
        {
            "item_id": previous_items[0],
            "decision": "approved",
            "rationale": "Replay obsolete review",
        },
        expected=409,
    )
    switch(candidate, expected=409)
    reviewed = approve(candidate)
    assert reviewed and not set(reviewed).intersection(previous_items)

    def samples():
        return [ask() for _ in range(6)]

    started = monotonic()
    with ThreadPoolExecutor(max_workers=3) as pool:
        readers = [pool.submit(samples) for _ in range(3)]
        switch(candidate)
        concurrent = [row for reader in readers for row in reader.result()]
    after = [ask() for _ in range(5)]
    propagation_ms = round((monotonic() - started) * 1000)
    for row in after:
        amount(row, 10000)
    for row in concurrent:
        if row["status"] == "answered":
            amount(row, 10000)
            assert row["knowledge_release"] == candidate
        else:
            assert row["status"] == "abstained" and not row["citations"]
    switch(baseline_release, "rollback", expected=409)
    formatted = refresh("formatting")
    assert not formatted["candidate"] and all(
        item["kind"] == "formatting" for item in formatted["impact"]["changes"]
    )
    amount(ask(), 10000)
    observations["material"] = {
        "job": changed["id"],
        "candidate": candidate,
        "ms": elapsed(changed),
        "affected": len(changed["impact"]["affected"]),
        "reviews": len(reviewed),
        "checks": state(candidate)["checks"],
        "before_samples": len(before),
        "after_samples": len(after),
        "before_median_ms": median(row["latency_ms"] for row in before),
        "after_median_ms": median(row["latency_ms"] for row in after),
        "post_activation_sample_window_ms": propagation_ms,
        "concurrent_total": len(concurrent),
        "concurrent_new": sum(row["status"] == "answered" for row in concurrent),
        "unsafe_rollback_status": 409,
        "formatting_release_created": bool(formatted["candidate"]),
    }
    alder = ask(question="What is the eligibility for Alder Savings?")
    assert alder["citations"]
    followup = ask(question="Can I apply jointly?", session_id=alder["session_id"])
    assert followup["status"] == "answered" and "unavailable" in followup["answer"]
    isolated = ask(question="Can I apply jointly?")
    assert not isolated["citations"] and isolated["session_id"] != alder["session_id"]
    locale = ask(question="Alder Savings संयुक्त आवेदन", language="hi")
    assert (
        locale["language"] == "hi"
        and locale["citations"][0]["id"] == followup["citations"][0]["id"]
    )
    request("/voice", b"invalid", authorized=False, media="audio/webm", expected=422)
    request(
        "/voice",
        b"\x1a\x45\xdf\xa3" + b"0" * 1_000_000,
        authorized=False,
        media="audio/webm",
        expected=413,
    )
    request(
        "/voice",
        b"\x1a\x45\xdf\xa3demo",
        authorized=False,
        media="audio/webm",
        expected=503,
    )
    request(
        "/query",
        {"query": "My account number is 900001223456"},
        authorized=False,
        expected=422,
    )
    observations["experience"] = {
        "followup": followup["request_id"],
        "isolation": isolated["status"],
        "language": locale["language"],
        "voice_statuses": [422, 413, 503],
    }
    if not args.keep_updated:
        show_removed()
    print(json.dumps(observations, indent=2))


if __name__ == "__main__":
    main()
