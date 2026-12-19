"""Opt-in Chromium transport for a small approved inventory."""

import base64
import json
import os
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit

from protego import Protego

from app.crawl import AGENT, CrawlError, Manifest, Response, canonical_url, public_ip

_BROWSER_ENV = (
    "PATH", "SystemRoot", "SystemDrive", "WINDIR", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
    "PROGRAMFILES", "PROGRAMFILES(X86)", "TEMP", "TMP", "TMPDIR", "HOME", "LANG", "LC_ALL",
    "PLAYWRIGHT_BROWSERS_PATH", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR",
)


class ChromiumTransport:
    def __init__(self, manifest: Manifest, *, enabled: bool):
        if not enabled or manifest.corpus != "approved":
            raise CrawlError("live Chromium crawling is disabled")
        if (len(manifest.domains) != 1 or manifest.workers != 1 or manifest.retries != 0
                or manifest.requests_per_second > .5):
            raise CrawlError("Chromium requires one approved host, one worker, zero retries and at most 0.5 requests/sec")
        if any(rule.prefix for rule in (*manifest.document_rules, *manifest.sitemap_rules)):
            raise CrawlError("Chromium canaries require exact approved URLs")
        self.manifest = manifest
        self.host = manifest.domains[0]
        self.robots = None
        self.stopped = False
        self.attempts = 0
        self.next_start = 0.0
        self.runner = Path(__file__).resolve().parents[2] / "frontend" / "scripts" / "crawl-page.cjs"

    def __call__(self, url: str) -> Response:
        if self.stopped or self.attempts >= 10:
            raise CrawlError("Chromium canary stopped or request ceiling reached")
        url = canonical_url(url)
        if urlsplit(url).hostname != self.host or any(rule.matches(url) for rule in self.manifest.exclusions):
            raise CrawlError("URL excluded by Chromium policy")
        robots_url = f"https://{self.host}/robots.txt"
        resources = []
        spacing = 1 / self.manifest.requests_per_second
        if url != robots_url:
            if not self.robots or not self.robots.can_fetch(url, AGENT):
                raise CrawlError("robots policy unavailable or disallows Chromium request")
            permitted = []
            for kind in ("sitemap", "document"):
                try:
                    permitted.append(self.manifest.permit(url, kind))
                except CrawlError:
                    pass
            if not permitted:
                raise CrawlError("URL outside approved Chromium scope")
            rate = self.robots.request_rate(AGENT)
            spacing = max(spacing, self.robots.crawl_delay(AGENT) or 0,
                          rate.seconds / rate.requests if rate and rate.requests else 0)
            if spacing > 60:
                raise CrawlError("robots request interval exceeds configured support")
            # Optional same-origin script files must be exact, explicitly approved and robots-allowed.
            if any(rule.matches(url) for rule in self.manifest.document_rules):
                resources = [rule.url for rule in self.manifest.document_rules if not rule.prefix
                             and urlsplit(rule.url).path.endswith((".js", ".mjs"))
                             and self.robots.can_fetch(rule.url, AGENT)
                             and not any(skip.matches(rule.url) for skip in self.manifest.exclusions)]
        if not self.runner.is_file():
            raise CrawlError("Chromium runner missing; use a checkout with the locked frontend dependencies")
        time.sleep(max(0, self.next_start - time.monotonic()))
        payload = {
            "url": url, "host": self.host, "ip": public_ip(self.host), "agent": AGENT,
            "timeout_ms": int(self.manifest.timeout_seconds * 1000), "maximum": self.manifest.max_bytes,
            "spacing_ms": int(spacing * 1000), "remaining": 10 - self.attempts, "resources": resources,
            "chrome": os.getenv("COMPASS_CHROMIUM_CHANNEL") == "chrome",
        }
        try:
            run = subprocess.run(["node", str(self.runner)], input=json.dumps(payload), encoding="utf-8",
                                 capture_output=True, timeout=self.manifest.timeout_seconds + 8, check=True,
                                 env={name: os.environ[name] for name in _BROWSER_ENV if name in os.environ})
            reply = json.loads(run.stdout)
        except (OSError, subprocess.SubprocessError, ValueError):
            self.stopped = True
            raise CrawlError("Chromium unavailable or timed out; canary stopped") from None
        finally:
            self.next_start = time.monotonic() + spacing
        self.attempts += reply["requests"]
        self.stopped = reply.get("stop", False)
        if "error" in reply:
            raise CrawlError(reply["error"])
        response = Response(reply["status"], reply["headers"], base64.b64decode(reply["body"]))
        if url == robots_url:
            if response.status == 200 and response.headers.get("content-type", "").split(";")[0] == "text/plain":
                self.robots = Protego.parse(response.body.decode("utf-8-sig"))
            elif response.status in {404, 410}:
                self.robots = Protego.parse("")
            else:
                self.stopped = True
        return response
