"""
Template and pattern selection for the real-estate scraper.

This module does not extract listings by itself. It identifies common real-estate
site shapes and recommends the best engine to use:
- patterns: fast HTML/JSON-LD parsing
- playwright: browser rendering for JS-heavy sites
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

from bs4 import BeautifulSoup


@dataclass(frozen=True)
class TemplateMatch:
    template_name: str
    confidence: float
    recommended_engine: str
    reason: str


class RealEstatePatternSelector:
    """Score a page against common real-estate template families."""

    TEMPLATE_RULES = [
        {
            "name": "json_ld_portal",
            "engine": "patterns",
            "signals": [
                "application/ld+json",
                "realestateagent",
                "singlefamilyresidence",
                "apartment",
                "house",
            ],
        },
        {
            "name": "wordpress_estate",
            "engine": "patterns",
            "signals": [
                "wp-content",
                "wp-property",
                "estate",
                "realty",
                "immobilier",
                "property-card",
            ],
        },
        {
            "name": "nestenn_like",
            "engine": "patterns",
            "signals": [
                "nestenn",
                "annonce",
                "listings",
                "bien",
                "mandat",
                "agence",
            ],
        },
        {
            "name": "orpi_like",
            "engine": "patterns",
            "signals": [
                "orpi",
                "transaction",
                "location",
                "acheter",
                "vendre",
                "annonce",
            ],
        },
        {
            "name": "js_app_shell",
            "engine": "playwright",
            "signals": [
                "__next_data__",
                "data-reactroot",
                "nuxt",
                "gatsby",
                "hydration",
                "app-root",
                "loading",
            ],
        },
    ]

    def detect(self, url: str, soup: BeautifulSoup) -> TemplateMatch:
        html = str(soup).lower()
        text = soup.get_text(" ", strip=True).lower()

        best = TemplateMatch(
            template_name="generic",
            confidence=0.35,
            recommended_engine="patterns",
            reason="default heuristic",
        )

        for rule in self.TEMPLATE_RULES:
            score = self._score_rule(rule["signals"], html, text)
            if score > best.confidence:
                best = TemplateMatch(
                    template_name=rule["name"],
                    confidence=score,
                    recommended_engine=rule["engine"],
                    reason=f"matched {rule['name']} signals",
                )

        if self._looks_js_heavy(html, text) and best.recommended_engine != "playwright":
            if best.confidence < 0.7:
                best = TemplateMatch(
                    template_name=best.template_name,
                    confidence=best.confidence,
                    recommended_engine="playwright",
                    reason="js-heavy page shell",
                )

        return best

    def needs_playwright(self, url: str, soup: BeautifulSoup) -> bool:
        return self.detect(url, soup).recommended_engine == "playwright"

    def profile_candidates(self, soup: BeautifulSoup) -> List[str]:
        html = str(soup).lower()
        profiles: List[str] = []
        if "application/ld+json" in html:
            profiles.append("json_ld_portal")
        if any(token in html for token in ("wp-content", "wp-property", "property-card")):
            profiles.append("wordpress_estate")
        if any(token in html for token in ("nestenn", "orpi", "annonce", "immobilier")):
            profiles.append("french_agency")
        if self._looks_js_heavy(html, soup.get_text(" ", strip=True).lower()):
            profiles.append("js_app_shell")
        if not profiles:
            profiles.append("generic")
        return profiles

    @staticmethod
    def _score_rule(signals: List[str], html: str, text: str) -> float:
        matched = 0
        for signal in signals:
            if signal in html or signal in text:
                matched += 1
        return min(0.95, 0.35 + matched * 0.15)

    @staticmethod
    def _looks_js_heavy(html: str, text: str) -> bool:
        js_tokens = ("__next_data__", "data-reactroot", "nuxt", "gatsby", "hydration", "app-root")
        if any(token in html for token in js_tokens):
            return True
        if len(text.split()) < 40 and ("script" in html or "loading" in html):
            return True
        return False
