"""
Optional Playwright support for the real-estate scraper.

This module stays side by side with the pattern selector module. The main
scraper can choose between them in auto mode, or the CLI can force one.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib.util import find_spec
from typing import Optional


@dataclass(frozen=True)
class PlaywrightRenderResult:
    html: str
    final_url: str
    status: str


class PlaywrightRenderer:
    """Render a page with Playwright when a site needs browser execution."""

    def __init__(self, timeout_ms: int = 30000, wait_until: str = "networkidle"):
        self.timeout_ms = timeout_ms
        self.wait_until = wait_until

    @staticmethod
    def available() -> bool:
        return find_spec("playwright") is not None

    def render(self, url: str) -> Optional[PlaywrightRenderResult]:
        try:
            from playwright.sync_api import sync_playwright  # type: ignore[reportMissingImports]
        except Exception:
            return None

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                page = browser.new_page(viewport={"width": 1440, "height": 2200})
                page.goto(url, wait_until=self.wait_until, timeout=self.timeout_ms)
                page.wait_for_timeout(1000)
                html = page.content()
                final_url = page.url
                browser.close()
                return PlaywrightRenderResult(html=html, final_url=final_url, status="ok")
        except Exception:
            return None
