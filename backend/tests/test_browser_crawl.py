import base64
import json
from types import SimpleNamespace

import pytest

from app.crawl import CrawlError, Crawler, Manifest, approved_transport
from app.extraction import parse_html


BASE = "https://banking.example.invalid"
ROBOTS = BASE + "/robots.txt"
PAGE = BASE + "/approved"
DENIED = BASE + "/denied"
EXCLUDED = BASE + "/blocked-by-robots"


def scope(**overrides):
    return Manifest.model_validate({
        "corpus": "approved", "approval_reference": "offline browser regression",
        "domains": ["banking.example.invalid"], "document_seeds": [PAGE, DENIED, EXCLUDED],
        "document_rules": [{"url": url} for url in (PAGE, DENIED, EXCLUDED)],
        "workers": 1, "requests_per_second": .5, "retries": 0, **overrides,
    })


def test_browser_transport_reuses_crawl_rules_and_stops_after_denial(monkeypatch):
    monkeypatch.setattr("app.browser_crawl.public_ip", lambda _: "192.0.2.1")
    monkeypatch.setattr("app.browser_crawl.time.sleep", lambda _: None)
    requests = []
    robot_text = b"User-agent: *\nDisallow: /blocked-by-robots\n"
    rendered = b"<html><title>Example Terms</title><main><h1>Terms</h1><p>Paper statements are available on request.</p></main></html>"

    def run(_args, *, input, env, **_kwargs):
        args = json.loads(input)
        url = args["url"]
        requests.append(url)
        assert "OPENAI_API_KEY" not in env and args["remaining"] == 11 - len(requests)
        if url == ROBOTS:
            status, media, body = 200, "text/plain", robot_text
        elif url == PAGE:
            status, media, body = 200, "text/html", rendered
        else:
            assert url == DENIED
            status, media, body = 403, "text/html", b""
        return SimpleNamespace(stdout=json.dumps({
            "status": status, "headers": {"content-type": media}, "body": base64.b64encode(body).decode(),
            "requests": 1, "stop": status == 403,
        }))

    monkeypatch.setattr("app.browser_crawl.subprocess.run", run)
    manifest = scope()
    transport = approved_transport(manifest, enabled=True, chromium=True)
    crawler = Crawler(manifest, transport)
    crawler.prepare_robots()
    assert crawler.fetch(EXCLUDED, "document").status == "excluded"
    good = crawler.fetch(PAGE, "document")
    assert good.status == "discovered" and good.canonical == PAGE and good.retrieved_at is not None
    document = parse_html(good.body, good.canonical)
    assert any("Paper statements" in section.excerpt for section in document.sections)
    assert crawler.fetch(DENIED, "document").reason == "HTTP 403"
    assert crawler.fetch(PAGE, "document").status == "failed"
    assert requests == [ROBOTS, PAGE, DENIED]


@pytest.mark.parametrize("settings", [{"workers": 2}, {"retries": 1}, {"requests_per_second": 1}])
def test_browser_transport_rejects_unbounded_crawl_configuration(settings):
    with pytest.raises(CrawlError):
        approved_transport(scope(**settings), enabled=True, chromium=True)
    with pytest.raises(CrawlError):
        approved_transport(scope(), enabled=False, chromium=True)
