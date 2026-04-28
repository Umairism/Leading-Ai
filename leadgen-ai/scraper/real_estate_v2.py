"""
Version 2 real-estate scraper.

This module is CSV-driven and domain-oriented:
- reads agency domains from a CSV
- discovers likely listing pages on each site
- extracts structured property listings
- writes a listings CSV and an error CSV

The implementation is intentionally heuristic-driven so it can reuse patterns
across many similar real-estate sites instead of hard-coding one parser per site.
"""

from __future__ import annotations

import csv
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup

from scraper.base_scraper import BaseScraper
from scraper.real_estate_patterns import RealEstatePatternSelector, TemplateMatch
from scraper.real_estate_playwright import PlaywrightRenderer

logger = logging.getLogger(__name__)


LISTING_OUTPUT_FIELDS = [
    "reference_id",
    "price",
    "property_type",
    "location",
    "surface_area",
    "rooms",
    "bedrooms",
    "agency_name",
    "agent_name",
    "phone_number",
    "email",
    "coordinates",
    "dpe_rating",
    "source_url",
    "source_domain",
]

ERROR_OUTPUT_FIELDS = ["domain", "status", "reason"]

LISTING_URL_HINTS = (
    "property",
    "properties",
    "listing",
    "listings",
    "estate",
    "real-estate",
    "immobilier",
    "annonce",
    "annonces",
    "vente",
    "buy",
    "rent",
    "forsale",
    "for-sale",
    "programme",
)

BLOCKED_PATTERNS = (
    "access denied",
    "forbidden",
    "captcha",
    "cloudflare",
    "attention required",
    "robot check",
    "enable javascript",
    "javascript required",
)

JS_REQUIRED_PATTERNS = (
    "__next_data__",
    "data-reactroot",
    "nuxt",
    "gatsby",
    "app-root",
    "hydration",
)


@dataclass(frozen=True)
class DomainTask:
    domain: str
    source_row: Dict[str, str]


class RealEstateV2Scraper(BaseScraper):
    """Heuristic scraper for real-estate agency websites."""

    def __init__(self, timeout_seconds: int = 15, max_pages_per_site: int = 8, strategy: str = "auto"):
        super().__init__()
        self.timeout_seconds = timeout_seconds
        self.max_pages_per_site = max_pages_per_site
        self.listing_fields = LISTING_OUTPUT_FIELDS
        self.strategy = (strategy or "auto").lower()
        self.pattern_selector = RealEstatePatternSelector()
        self.playwright_renderer = PlaywrightRenderer(timeout_ms=max(self.timeout_seconds * 1000, 30000))

    def get_source_name(self) -> str:
        return "real_estate_v2"

    def scrape(self, limit: int = None) -> List[Dict]:
        """BaseScraper interface implementation.

        The v2 scraper is CSV-driven, so the legacy list-returning scrape()
        entrypoint is intentionally not used.
        """
        raise NotImplementedError("Use scrape_domains_csv(...) for the real-estate v2 scraper")

    @staticmethod
    def load_domain_tasks(csv_path: str, domain_column: Optional[str] = None) -> List[DomainTask]:
        path = Path(csv_path)
        if not path.exists():
            raise FileNotFoundError(f"Input CSV not found: {csv_path}")

        tasks: List[DomainTask] = []
        with open(path, newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames is None:
                return []

            for raw_row in reader:
                row = {str(key).strip().lower(): (value.strip() if value else "") for key, value in raw_row.items() if key is not None}

                resolved_domain = RealEstateV2Scraper._resolve_domain_from_row(row, domain_column=domain_column)
                if not resolved_domain:
                    continue

                tasks.append(DomainTask(domain=resolved_domain, source_row=row))

        return tasks

    @staticmethod
    def _resolve_domain_from_row(row: Dict[str, str], domain_column: Optional[str] = None) -> str:
        candidate_columns = []
        if domain_column:
            candidate_columns.append(domain_column.lower())
        candidate_columns.extend([
            "website",
            "domain",
            "url",
            "website_url",
            "source_url",
        ])

        for column in candidate_columns:
            value = row.get(column, "").strip()
            if value:
                return RealEstateV2Scraper._normalize_url(value)

        return ""

    @staticmethod
    def _normalize_url(value: str) -> str:
        value = value.strip()
        if not value:
            return ""
        if not value.startswith(("http://", "https://")):
            value = f"https://{value}"

        parsed = urlparse(value)
        netloc = parsed.netloc.lower()
        path = parsed.path or ""
        if path not in ("", "/") and path.endswith("/"):
            path = path[:-1]

        return urlunparse((parsed.scheme or "https", netloc, path, parsed.params, parsed.query, ""))

    def scrape_domains_csv(
        self,
        input_csv: str,
        listings_csv: Optional[str] = None,
        errors_csv: Optional[str] = None,
        domain_column: Optional[str] = None,
        max_workers: int = 8,
        strategy: str = "auto",
    ) -> Dict[str, int]:
        """Process a domain CSV and write listings + error logs."""

        output_dir = Path(__file__).resolve().parent.parent / "output"
        listings_csv = listings_csv or str(output_dir / "real_estate_listings.csv")
        errors_csv = errors_csv or str(output_dir / "real_estate_errors.csv")

        self.strategy = (strategy or self.strategy or "auto").lower()

        tasks = self.load_domain_tasks(input_csv, domain_column=domain_column)
        if not tasks:
            logger.info("No valid domain rows found in %s", input_csv)
            self._write_csv(listings_csv, LISTING_OUTPUT_FIELDS, [])
            self._write_csv(errors_csv, ERROR_OUTPUT_FIELDS, [])
            return {"domains": 0, "listings": 0, "errors": 0}

        logger.info("Loaded %s domain rows from %s", len(tasks), input_csv)
        logger.info("Processing %s domains with up to %s workers using strategy=%s", len(tasks), max_workers, self.strategy)

        listings: List[Dict[str, str]] = []
        errors: List[Dict[str, str]] = []

        worker_count = max(1, min(max_workers, len(tasks)))
        with ThreadPoolExecutor(max_workers=worker_count) as executor:
            futures = [executor.submit(self._scrape_domain, task) for task in tasks]
            for future in as_completed(futures):
                domain_listings, domain_errors = future.result()
                listings.extend(domain_listings)
                errors.extend(domain_errors)

        self._write_csv(listings_csv, LISTING_OUTPUT_FIELDS, listings)
        self._write_csv(errors_csv, ERROR_OUTPUT_FIELDS, errors)

        summary = {
            "domains": len(tasks),
            "listings": len(listings),
            "errors": len(errors),
        }
        logger.info("Real-estate scrape complete: %s", summary)
        logger.info("Listings written to %s", listings_csv)
        logger.info("Errors written to %s", errors_csv)
        return summary

    def _scrape_domain(self, task: DomainTask) -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]:
        domain = task.domain
        domain_key = self._domain_key(domain)
        listings: List[Dict[str, str]] = []
        errors: List[Dict[str, str]] = []
        seen_keys: Set[str] = set()

        logger.info("[DOMAIN] start domain=%s source_row=%s", domain_key, {k: task.source_row.get(k, "") for k in sorted(task.source_row.keys()) if k in {"company_name", "website", "city", "postalcode", "phone_1"}})

        try:
            homepage = self._fetch_page(domain)
        except requests.RequestException as exc:
            status, reason = self._classify_request_error(exc)
            errors.append({"domain": domain_key, "status": status, "reason": reason})
            logger.info("[DOMAIN] fetch failed domain=%s status=%s reason=%s", domain_key, status, reason)
            return listings, errors
        except Exception as exc:
            errors.append({"domain": domain_key, "status": "parsing_failed", "reason": str(exc)[:250]})
            logger.info("[DOMAIN] unexpected failure domain=%s reason=%s", domain_key, str(exc)[:250])
            return listings, errors

        if homepage is None:
            errors.append({"domain": domain_key, "status": "site_not_reachable", "reason": "homepage_fetch_failed"})
            logger.info("[DOMAIN] homepage missing domain=%s status=site_not_reachable", domain_key)
            return listings, errors

        decision = self._select_engine(domain, homepage)
        use_playwright = decision.recommended_engine == "playwright"
        if self.strategy == "playwright":
            use_playwright = True
        elif self.strategy == "patterns":
            use_playwright = False

        logger.info(
            "[DOMAIN] engine selected domain=%s template=%s confidence=%.2f engine=%s reason=%s",
            domain_key,
            decision.template_name,
            decision.confidence,
            "playwright" if use_playwright else "patterns",
            decision.reason,
        )

        if self._looks_blocked(homepage):
            if use_playwright:
                logger.info("[DOMAIN] blocked homepage detected domain=%s, retrying with playwright", domain_key)
                homepage = self._fetch_page(domain, use_playwright=True)
            else:
                errors.append({"domain": domain_key, "status": "blocked_403", "reason": "anti_bot_or_access_block"})
                logger.info("[DOMAIN] blocked homepage domain=%s status=blocked_403", domain_key)
                return listings, errors

        if self._looks_dynamic_only(homepage) and not use_playwright:
            if self.strategy == "auto" and self.playwright_renderer.available():
                use_playwright = True
                logger.info("[DOMAIN] switching to playwright domain=%s reason=dynamic_js_required", domain_key)
            else:
                errors.append({"domain": domain_key, "status": "dynamic_js_required", "reason": "homepage_requires_client_side_rendering"})
                logger.info("[DOMAIN] dynamic JS required domain=%s status=dynamic_js_required", domain_key)
                return listings, errors

        candidate_urls = self._discover_candidate_urls(domain, homepage)
        if not candidate_urls:
            candidate_urls = [domain]

        logger.info("[DOMAIN] candidate urls domain=%s count=%s", domain_key, len(candidate_urls))
        for index, candidate_url in enumerate(candidate_urls[: self.max_pages_per_site], start=1):
            logger.info("[PAGE] domain=%s index=%s url=%s engine=%s", domain_key, index, candidate_url, "playwright" if use_playwright else "patterns")

            try:
                page = self._fetch_page(candidate_url, use_playwright=use_playwright)
            except requests.RequestException as exc:
                status, reason = self._classify_request_error(exc)
                errors.append({"domain": domain_key, "status": status, "reason": reason})
                logger.info("[PAGE] fetch failed domain=%s url=%s status=%s reason=%s", domain_key, candidate_url, status, reason)
                continue
            except Exception as exc:
                errors.append({"domain": domain_key, "status": "parsing_failed", "reason": str(exc)[:250]})
                logger.info("[PAGE] unexpected failure domain=%s url=%s reason=%s", domain_key, candidate_url, str(exc)[:250])
                continue

            if page is None:
                logger.info("[PAGE] empty render domain=%s url=%s", domain_key, candidate_url)
                continue

            if self._looks_blocked(page):
                errors.append({"domain": domain_key, "status": "blocked_403", "reason": f"blocked at {candidate_url}"})
                logger.info("[PAGE] blocked domain=%s url=%s", domain_key, candidate_url)
                continue

            page_listings = self._extract_listings_from_page(candidate_url, page, domain_key)
            logger.info("[PAGE] extracted domain=%s url=%s listings=%s", domain_key, candidate_url, len(page_listings))
            if not page_listings:
                continue

            for listing in page_listings:
                key = self._listing_dedupe_key(listing)
                if key in seen_keys:
                    logger.info("[LISTING] deduped domain=%s reference_id=%s source_url=%s", domain_key, listing.get("reference_id", ""), listing.get("source_url", ""))
                    continue
                seen_keys.add(key)
                listings.append(listing)
                logger.info("[LISTING] added domain=%s reference_id=%s price=%s location=%s source_url=%s", domain_key, listing.get("reference_id", ""), listing.get("price", ""), listing.get("location", ""), listing.get("source_url", ""))

        if not listings:
            reason = "no_listing_patterns_found"
            if self._looks_dynamic_only(homepage):
                status = "dynamic_js_required"
                reason = "homepage_and_candidate_pages_look_js_rendered"
            elif candidate_urls == [domain]:
                status = "no_listings_found"
                reason = "no_candidate_listing_urls_discovered"
            else:
                status = "no_listings_found"
            errors.append({"domain": domain_key, "status": status, "reason": reason})
            logger.info("[DOMAIN] no listings domain=%s status=%s reason=%s", domain_key, status, reason)
        else:
            logger.info("[DOMAIN] complete domain=%s listings=%s", domain_key, len(listings))

        return listings, errors

    def _fetch_page(self, url: str, use_playwright: bool = False) -> Optional[BeautifulSoup]:
        if use_playwright:
            rendered = self.playwright_renderer.render(url)
            if rendered and rendered.html:
                return BeautifulSoup(rendered.html, "lxml")

        response = self.session.get(url, timeout=self.timeout_seconds, allow_redirects=True)
        if response.status_code == 403:
            response.raise_for_status()
        if response.status_code >= 400:
            response.raise_for_status()
        return BeautifulSoup(response.text, "lxml")

    def _select_engine(self, url: str, soup: BeautifulSoup) -> TemplateMatch:
        profile = self.pattern_selector.detect(url, soup)
        if self.strategy == "playwright":
            return TemplateMatch(profile.template_name, profile.confidence, "playwright", profile.reason)
        if self.strategy == "patterns":
            return TemplateMatch(profile.template_name, profile.confidence, "patterns", profile.reason)

        if profile.recommended_engine == "playwright" and self.playwright_renderer.available():
            return profile

        if profile.confidence < 0.5 and self.playwright_renderer.available() and self._looks_dynamic_only(soup):
            return TemplateMatch(profile.template_name, profile.confidence, "playwright", "auto-selected due to low-confidence JS-heavy page")

        return TemplateMatch(profile.template_name, profile.confidence, "patterns", profile.reason)

    def _classify_request_error(self, exc: requests.RequestException) -> Tuple[str, str]:
        response = getattr(exc, "response", None)
        if response is not None and response.status_code == 403:
            return "blocked_403", "http_403"
        if isinstance(exc, requests.exceptions.Timeout):
            return "site_not_reachable", "timeout"
        return "site_not_reachable", str(exc)[:250]

    def _discover_candidate_urls(self, base_url: str, soup: BeautifulSoup) -> List[str]:
        discovered: List[str] = []
        seen: Set[str] = set()

        def add_url(value: str):
            normalized = self._normalize_url(value)
            if not normalized:
                return
            if self._same_site(base_url, normalized) and normalized not in seen:
                seen.add(normalized)
                discovered.append(normalized)

        add_url(base_url)

        for link in soup.find_all("a", href=True):
            href = str(link.get("href", "")).strip()
            if not href or href.startswith(("mailto:", "tel:", "javascript:", "#")):
                continue

            text = f"{link.get_text(' ', strip=True)} {href}".lower()
            if not any(hint in text for hint in LISTING_URL_HINTS):
                continue

            add_url(urljoin(base_url, href))

        sitemap_urls = self._discover_from_sitemap(base_url)
        for url in sitemap_urls:
            if any(hint in url.lower() for hint in LISTING_URL_HINTS):
                add_url(url)

        ranked = sorted(discovered, key=lambda url: self._candidate_url_score(url), reverse=True)
        return ranked[: max(20, self.max_pages_per_site * 5)]

    @staticmethod
    def _candidate_url_score(url: str) -> int:
        lowered = url.lower()
        score = 0
        for hint in LISTING_URL_HINTS:
            if hint in lowered:
                score += 3
        if lowered.endswith(('.html', '.htm')):
            score += 2
        if any(token in lowered for token in ('/annonce/', '/annonces/', '/vente/', '/buy/', '/rent/')):
            score += 4
        if lowered.count('/') <= 3:
            score -= 2
        return score

    def _discover_from_sitemap(self, base_url: str) -> List[str]:
        sitemap_urls: List[str] = []
        for sitemap_path in ("/sitemap.xml", "/sitemap_index.xml"):
            try:
                sitemap = self._fetch_page(urljoin(base_url, sitemap_path))
            except Exception:
                continue
            if not sitemap:
                continue
            for loc in sitemap.find_all("loc"):
                url = loc.get_text(strip=True)
                if url:
                    sitemap_urls.append(url)
        return sitemap_urls

    def _extract_listings_from_page(self, page_url: str, soup: BeautifulSoup, source_domain: str) -> List[Dict[str, str]]:
        listings: List[Dict[str, str]] = []

        for data in self._extract_from_json_ld(page_url, soup, source_domain):
            listings.append(data)

        for card in self._extract_from_dom_cards(page_url, soup, source_domain):
            listings.append(card)

        return listings

    def _extract_from_json_ld(self, page_url: str, soup: BeautifulSoup, source_domain: str) -> List[Dict[str, str]]:
        extracted: List[Dict[str, str]] = []
        for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
            raw = script.string or script.get_text(strip=True)
            if not raw:
                continue
            try:
                payload = json.loads(raw)
            except Exception:
                continue

            for item in self._iterate_json_ld_items(payload):
                if not self._is_listing_schema(item):
                    continue
                listing = self._build_listing_from_schema(item, page_url, source_domain, soup)
                if listing:
                    extracted.append(listing)
                    logger.info("[LISTING-SCHEMA] source_url=%s reference_id=%s price=%s property_type=%s", page_url, listing.get("reference_id", ""), listing.get("price", ""), listing.get("property_type", ""))
        return extracted

    def _iterate_json_ld_items(self, payload: object) -> Iterable[Dict]:
        if isinstance(payload, list):
            for item in payload:
                yield from self._iterate_json_ld_items(item)
        elif isinstance(payload, dict):
            if "@graph" in payload and isinstance(payload["@graph"], list):
                for item in payload["@graph"]:
                    yield from self._iterate_json_ld_items(item)
            else:
                yield payload

    def _is_listing_schema(self, item: Dict) -> bool:
        schema_type = item.get("@type")
        if isinstance(schema_type, list):
            schema_type = " ".join(str(value) for value in schema_type)
        schema_type = str(schema_type or "").lower()
        return any(token in schema_type for token in ("realestat", "property", "offer", "apartment", "house", "residence", "product"))

    def _build_listing_from_schema(self, item: Dict, page_url: str, source_domain: str, soup: BeautifulSoup) -> Optional[Dict[str, str]]:
        offers = item.get("offers") or {}
        if isinstance(offers, list):
            offers = offers[0] if offers else {}

        address = item.get("address") or {}
        geo = item.get("geo") or {}
        seller = item.get("seller") or item.get("provider") or {}

        price = self._first_non_empty(
            self._as_text(offers.get("price")),
            self._as_text(item.get("price")),
        )

        area_value = self._first_non_empty(
            self._as_text(item.get("floorSize") if isinstance(item.get("floorSize"), dict) else item.get("surface_area")),
            self._as_text(item.get("area")),
        )

        listing = {
            "reference_id": self._first_non_empty(
                self._as_text(item.get("sku")),
                self._as_text(item.get("identifier")),
                self._as_text(item.get("@id")),
                self._slug_from_url(page_url),
            ),
            "price": price,
            "property_type": self._first_non_empty(
                self._as_text(item.get("name")),
                self._as_text(item.get("category")),
                self._as_text(item.get("@type")),
            ),
            "location": self._format_address(address),
            "surface_area": self._extract_area_from_schema(item, area_value),
            "rooms": self._extract_rooms_from_schema(item),
            "bedrooms": self._extract_bedrooms_from_schema(item),
            "agency_name": self._first_non_empty(
                self._as_text(item.get("brand")),
                self._as_text(item.get("publisher")),
                self._as_text(item.get("seller")),
                self._as_text(seller.get("name") if isinstance(seller, dict) else seller),
                self._agency_name_from_page(soup),
            ),
            "agent_name": self._extract_agent_name(item, soup),
            "phone_number": self._extract_phone(item, soup),
            "email": self._extract_email(item, soup),
            "coordinates": self._format_coordinates(geo),
            "dpe_rating": self._extract_dpe(item, soup),
            "source_url": self._canonicalize_source_url(page_url),
            "source_domain": source_domain,
        }

        listing = self._clean_listing_row(listing)
        if not listing["reference_id"] and not listing["price"] and not listing["location"]:
            return None
        return listing

    def _extract_from_dom_cards(self, page_url: str, soup: BeautifulSoup, source_domain: str) -> List[Dict[str, str]]:
        extracted: List[Dict[str, str]] = []
        card_selectors = [
            "article",
            "li",
            "div.card",
            "div.property",
            "div.listing",
            "div.annonce",
            "div.result",
            "div.item",
        ]

        candidates: List[object] = []
        for selector in card_selectors:
            candidates.extend(soup.select(selector))

        unique_candidates = self._dedupe_elements(candidates)
        for element in unique_candidates:
            text = element.get_text(" ", strip=True)
            if not text:
                continue

            if not self._looks_like_listing_card(element, text):
                continue

            listing = self._build_listing_from_card(element, page_url, source_domain)
            if listing:
                extracted.append(listing)
                logger.info("[LISTING-CARD] source_url=%s reference_id=%s price=%s property_type=%s", page_url, listing.get("reference_id", ""), listing.get("price", ""), listing.get("property_type", ""))

        return extracted

    def _looks_like_listing_card(self, element, text: str) -> bool:
        haystack = f"{text} {self._join_classes(element)}".lower()
        if any(token in haystack for token in ("price", "€", "$", "bedroom", "room", "sqm", "m²", "surface", "dpe", "agency", "agency", "immobilier", "annonce", "property")):
            return True
        return bool(re.search(r"\b\d{2,4}\s?(m²|sqm|sqft|sq\.? m|m2)\b", haystack))

    def _build_listing_from_card(self, element, page_url: str, source_domain: str) -> Optional[Dict[str, str]]:
        text = element.get_text(" ", strip=True)
        href = self._first_href(element, page_url)
        reference = self._first_non_empty(
            self._extract_reference_id(element),
            self._slug_from_url(href or page_url),
        )

        listing = {
            "reference_id": reference,
            "price": self._extract_price(text),
            "property_type": self._extract_property_type(text),
            "location": self._extract_location_text(element, text),
            "surface_area": self._extract_surface_area(text),
            "rooms": self._extract_rooms(text),
            "bedrooms": self._extract_bedrooms(text),
            "agency_name": self._agency_name_from_page(element),
            "agent_name": self._extract_contact_name(element, text),
            "phone_number": self._extract_phone({}, element),
            "email": self._extract_email({}, element),
            "coordinates": self._extract_coordinates_text(text),
            "dpe_rating": self._extract_dpe_text(text),
            "source_url": self._canonicalize_source_url(href or page_url),
            "source_domain": source_domain,
        }

        listing = self._clean_listing_row(listing)
        if not listing["reference_id"] and not listing["price"] and not listing["location"]:
            return None
        return listing

    def _build_listing_from_schema(self, item: Dict, page_url: str, source_domain: str, soup: BeautifulSoup) -> Optional[Dict[str, str]]:
        offers = item.get("offers") or {}
        if isinstance(offers, list):
            offers = offers[0] if offers else {}

        address = item.get("address") or {}
        geo = item.get("geo") or {}
        seller = item.get("seller") or item.get("provider") or {}

        listing = {
            "reference_id": self._first_non_empty(
                self._as_text(item.get("sku")),
                self._as_text(item.get("identifier")),
                self._as_text(item.get("@id")),
                self._slug_from_url(page_url),
            ),
            "price": self._first_non_empty(self._as_text(offers.get("price")), self._as_text(item.get("price"))),
            "property_type": self._first_non_empty(
                self._as_text(item.get("name")),
                self._as_text(item.get("category")),
                self._as_text(item.get("@type")),
            ),
            "location": self._format_address(address),
            "surface_area": self._extract_area_from_schema(item, self._as_text(item.get("floorSize") if isinstance(item.get("floorSize"), dict) else item.get("surface_area"))),
            "rooms": self._extract_rooms_from_schema(item),
            "bedrooms": self._extract_bedrooms_from_schema(item),
            "agency_name": self._first_non_empty(
                self._as_text(item.get("brand")),
                self._as_text(item.get("publisher")),
                self._as_text(item.get("seller")),
                self._as_text(seller.get("name") if isinstance(seller, dict) else seller),
                self._agency_name_from_page(soup),
            ),
            "agent_name": self._extract_agent_name(item, soup),
            "phone_number": self._extract_phone(item, soup),
            "email": self._extract_email(item, soup),
            "coordinates": self._format_coordinates(geo),
            "dpe_rating": self._extract_dpe(item, soup),
            "source_url": self._canonicalize_source_url(page_url),
            "source_domain": source_domain,
        }

        listing = self._clean_listing_row(listing)
        if not listing["reference_id"] and not listing["price"] and not listing["location"]:
            return None
        return listing

    def _dedupe_elements(self, elements: Sequence[object]) -> List[object]:
        deduped = []
        seen = set()
        for element in elements:
            key = (element.name, self._join_classes(element), element.get_text(" ", strip=True)[:100])
            if key in seen:
                continue
            seen.add(key)
            deduped.append(element)
        return deduped

    def _looks_blocked(self, soup: BeautifulSoup) -> bool:
        text = soup.get_text(" ", strip=True).lower()
        return any(pattern in text for pattern in BLOCKED_PATTERNS)

    def _looks_dynamic_only(self, soup: BeautifulSoup) -> bool:
        text = soup.get_text(" ", strip=True).lower()
        html = str(soup).lower()
        if any(pattern in html for pattern in JS_REQUIRED_PATTERNS):
            return True
        visible_words = len(text.split())
        if visible_words < 40 and ("script" in html or "loading" in html):
            return True
        return False

    def _listing_dedupe_key(self, row: Dict[str, str]) -> str:
        return "|".join(
            self._normalize_token(row.get(field, ""))
            for field in ("source_domain", "reference_id", "price", "location", "property_type", "surface_area", "bedrooms")
        )

    def _clean_listing_row(self, row: Dict[str, str]) -> Dict[str, str]:
        cleaned = {field: self._clean_value(row.get(field, "")) for field in LISTING_OUTPUT_FIELDS}
        cleaned["source_domain"] = self._domain_key(cleaned["source_domain"] or row.get("source_domain", ""))
        cleaned["source_url"] = self._canonicalize_source_url(cleaned["source_url"] or row.get("source_url", ""))
        return cleaned

    @staticmethod
    def _clean_value(value: object) -> str:
        if value is None:
            return ""
        if isinstance(value, (int, float)):
            if float(value).is_integer():
                return str(int(value))
            return str(value)
        value = str(value).strip()
        value = re.sub(r"\s+", " ", value)
        return value

    @staticmethod
    def _write_csv(path: str, fieldnames: List[str], rows: List[Dict[str, str]]) -> None:
        output = Path(path)
        output.parent.mkdir(parents=True, exist_ok=True)
        with open(output, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()
            for row in rows:
                writer.writerow({field: row.get(field, "") for field in fieldnames})

    @staticmethod
    def _domain_key(url: str) -> str:
        parsed = urlparse(url if url.startswith(("http://", "https://")) else f"https://{url}")
        return parsed.netloc.lower().replace("www.", "")

    @staticmethod
    def _same_site(base_url: str, other_url: str) -> bool:
        return RealEstateV2Scraper._domain_key(base_url) == RealEstateV2Scraper._domain_key(other_url)

    @staticmethod
    def _canonicalize_source_url(url: str) -> str:
        if not url:
            return ""
        if not url.startswith(("http://", "https://")):
            url = f"https://{url}"
        parsed = urlparse(url)
        return urlunparse((parsed.scheme, parsed.netloc.lower(), parsed.path or "", "", parsed.query or "", ""))

    @staticmethod
    def _slug_from_url(url: str) -> str:
        parsed = urlparse(url if url.startswith(("http://", "https://")) else f"https://{url}")
        slug = f"{parsed.netloc}{parsed.path}"
        slug = slug.strip("/") or parsed.netloc
        slug = re.sub(r"[^a-zA-Z0-9]+", "-", slug).strip("-")
        return slug.lower()

    @staticmethod
    def _normalize_token(value: str) -> str:
        return re.sub(r"[^a-z0-9]+", "", (value or "").lower())

    @staticmethod
    def _first_non_empty(*values: object) -> str:
        for value in values:
            text = RealEstateV2Scraper._clean_value(value)
            if text:
                return text
        return ""

    @staticmethod
    def _as_text(value: object) -> str:
        return RealEstateV2Scraper._clean_value(value)

    @staticmethod
    def _join_classes(element) -> str:
        classes = element.get("class", []) if hasattr(element, "get") else []
        if isinstance(classes, str):
            return classes
        return " ".join(classes)

    @staticmethod
    def _first_href(element, base_url: str) -> str:
        anchor = element.find("a", href=True) if hasattr(element, "find") else None
        if not anchor:
            return ""
        href = str(anchor.get("href", "")).strip()
        if not href:
            return ""
        return urljoin(base_url, href)

    @staticmethod
    def _extract_reference_id(element) -> str:
        attrs = []
        if hasattr(element, "attrs"):
            attrs = [str(element.get(attr, "")) for attr in ("data-id", "data-reference", "data-ref", "id")]
        for attr in attrs:
            value = attr.strip()
            if value:
                return value
        return ""

    @staticmethod
    def _extract_price(text: str) -> str:
        match = re.search(r"(?:€|£|\$)\s?([0-9][0-9\s.,]{1,12})", text)
        if match:
            return match.group(0).strip()
        match = re.search(r"\b([0-9][0-9\s.,]{2,12})\s?(?:€|eur|euro|k€)\b", text, re.IGNORECASE)
        return match.group(0).strip() if match else ""

    @staticmethod
    def _extract_property_type(text: str) -> str:
        lowered = text.lower()
        patterns = [
            (r"\bhouse\b", "house"),
            (r"\bapartment\b", "apartment"),
            (r"\bflat\b", "flat"),
            (r"\bvilla\b", "villa"),
            (r"\bland\b", "land"),
            (r"\bcommercial\b", "commercial"),
            (r"\boffice\b", "office"),
            (r"\bterrain\b", "terrain"),
            (r"\bmaison\b", "maison"),
            (r"\bappartement\b", "appartement"),
            (r"\bstudio\b", "studio"),
        ]
        for pattern, label in patterns:
            if re.search(pattern, lowered):
                return label
        return ""

    @staticmethod
    def _extract_location_text(element, text: str) -> str:
        patterns = [
            r"\b\d{5}\b[^\n|,;]{0,60}",
            r"\b[A-ZÀ-Ü][A-Za-zÀ-ÿ\-\' ]{2,},\s*[A-ZÀ-Ü][A-Za-zÀ-ÿ\-\' ]{2,}",
        ]
        for pattern in patterns:
            match = re.search(pattern, text)
            if match:
                return match.group(0).strip(" ,;|")

        if hasattr(element, "find"):
            location_markers = ["address", "city", "locality", "location", "postal", "zipcode"]
            for marker in location_markers:
                nested = element.find(attrs={"class": re.compile(marker, re.I)})
                if nested:
                    candidate = nested.get_text(" ", strip=True)
                    if candidate:
                        return candidate
        return ""

    @staticmethod
    def _extract_surface_area(text: str) -> str:
        match = re.search(r"\b\d+[\d\s.,]*\s?(?:m²|m2|sqm|sq m|square meters?)\b", text, re.IGNORECASE)
        return match.group(0).strip() if match else ""

    @staticmethod
    def _extract_rooms(text: str) -> str:
        match = re.search(r"\b\d+\s?(?:rooms?|pièces?|pieces?)\b", text, re.IGNORECASE)
        return match.group(0).strip() if match else ""

    @staticmethod
    def _extract_bedrooms(text: str) -> str:
        match = re.search(r"\b\d+\s?(?:bedrooms?|beds?|chambres?)\b", text, re.IGNORECASE)
        return match.group(0).strip() if match else ""

    @staticmethod
    def _extract_coordinates_text(text: str) -> str:
        match = re.search(r"\b(-?\d{1,3}\.\d+)[,\s]+(-?\d{1,3}\.\d+)\b", text)
        if match:
            return f"{match.group(1)},{match.group(2)}"
        return ""

    @staticmethod
    def _extract_dpe_text(text: str) -> str:
        match = re.search(r"\bDPE\s*[:\-]?\s*([A-G])\b", text, re.IGNORECASE)
        return match.group(1).upper() if match else ""

    @staticmethod
    def _agency_name_from_page(element) -> str:
        if hasattr(element, "find"):
            for selector in ("[class*=agency]", "[class*=brand]", "[class*=office]", "[class*=broker]", "[itemprop=name]"):
                nested = element.select_one(selector)
                if nested:
                    candidate = nested.get_text(" ", strip=True)
                    if candidate:
                        return candidate
        return ""

    @staticmethod
    def _extract_contact_name(element, text: str) -> str:
        if hasattr(element, "find"):
            person = element.select_one("[itemprop=agent], [class*=agent], [class*=contact], [class*=advisor], [class*=negotiator]")
            if person:
                candidate = person.get_text(" ", strip=True)
                if candidate:
                    return candidate
        match = re.search(r"(?:agent|contact|advisor|negotiator)[:\-]\s*([A-ZÀ-Ü][A-Za-zÀ-ÿ'\- ]{2,})", text, re.IGNORECASE)
        return match.group(1).strip() if match else ""

    @staticmethod
    def _extract_phone(item: Dict, element) -> str:
        if isinstance(item, dict):
            phone_fields = [item.get("telephone"), item.get("phone"), item.get("contactPoint", {}).get("telephone") if isinstance(item.get("contactPoint"), dict) else None]
            for value in phone_fields:
                cleaned = RealEstateV2Scraper._clean_phone(value)
                if cleaned:
                    return cleaned

        if hasattr(element, "find"):
            phone_link = element.find("a", href=re.compile(r"^tel:", re.I))
            if phone_link:
                cleaned = RealEstateV2Scraper._clean_phone(phone_link.get_text(" ", strip=True) or phone_link.get("href", "").replace("tel:", ""))
                if cleaned:
                    return cleaned

        text = element.get_text(" ", strip=True) if hasattr(element, "get_text") else ""
        return RealEstateV2Scraper._clean_phone(text)

    @staticmethod
    def _extract_email(item: Dict, element) -> str:
        if isinstance(item, dict):
            candidate = item.get("email")
            cleaned = RealEstateV2Scraper._clean_email(candidate)
            if cleaned:
                return cleaned

        if hasattr(element, "find"):
            mail = element.find("a", href=re.compile(r"^mailto:", re.I))
            if mail:
                cleaned = RealEstateV2Scraper._clean_email(mail.get("href", "").replace("mailto:", "") or mail.get_text(" ", strip=True))
                if cleaned:
                    return cleaned

        text = element.get_text(" ", strip=True) if hasattr(element, "get_text") else ""
        return RealEstateV2Scraper._clean_email(text)

    @staticmethod
    def _extract_dpe(item: Dict, element) -> str:
        if isinstance(item, dict):
            for key in ("energyClass", "energyEfficiencyCategory", "dpe", "dpeRating"):
                value = item.get(key)
                if value:
                    return str(value).strip()
        text = element.get_text(" ", strip=True) if hasattr(element, "get_text") else ""
        return RealEstateV2Scraper._extract_dpe_text(text)

    @staticmethod
    def _format_address(address: object) -> str:
        if isinstance(address, dict):
            parts = [
                address.get("streetAddress"),
                address.get("postalCode"),
                address.get("addressLocality"),
                address.get("addressRegion"),
                address.get("addressCountry"),
            ]
            cleaned = [str(part).strip() for part in parts if part]
            return ", ".join(cleaned)
        if isinstance(address, str):
            return address.strip()
        return ""

    @staticmethod
    def _format_coordinates(geo: object) -> str:
        if isinstance(geo, dict):
            lat = geo.get("latitude") or geo.get("lat")
            lon = geo.get("longitude") or geo.get("lng") or geo.get("lon")
            if lat is not None and lon is not None:
                return f"{lat},{lon}"
        return ""

    @staticmethod
    def _extract_area_from_schema(item: Dict, fallback: str) -> str:
        if fallback:
            return fallback
        floor = item.get("floorSize")
        if isinstance(floor, dict):
            value = floor.get("value") or floor.get("minValue") or floor.get("maxValue")
            unit = floor.get("unitText") or floor.get("unitCode") or ""
            if value:
                return f"{value} {unit}".strip()
        return ""

    @staticmethod
    def _extract_rooms_from_schema(item: Dict) -> str:
        for key in ("numberOfRooms", "rooms", "roomCount"):
            value = item.get(key)
            if value:
                return str(value).strip()
        return ""

    @staticmethod
    def _extract_bedrooms_from_schema(item: Dict) -> str:
        for key in ("numberOfBedrooms", "bedrooms", "bedroomCount"):
            value = item.get(key)
            if value:
                return str(value).strip()
        return ""

    @staticmethod
    def _clean_phone(value: object) -> str:
        if not value:
            return ""
        text = str(value)
        match = re.search(r"\+?\d[\d\s().\-]{6,}\d", text)
        return match.group(0).strip() if match else ""

    @staticmethod
    def _clean_email(value: object) -> str:
        if not value:
            return ""
        text = str(value)
        match = re.search(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", text)
        if match:
            return match.group(0).lower()
        return ""

    @staticmethod
    def _format_address_from_page(element) -> str:
        if hasattr(element, "select_one"):
            address = element.select_one("[itemprop=address], [class*=address], [class*=location]")
            if address:
                text = address.get_text(" ", strip=True)
                if text:
                    return text
        return ""

    @staticmethod
    def _extract_agent_name(item: Dict, soup: BeautifulSoup) -> str:
        agent = item.get("employee") or item.get("agent") or item.get("contactPoint")
        if isinstance(agent, dict):
            name = agent.get("name") or agent.get("contactType")
            if name:
                return str(name).strip()
        if hasattr(soup, "select_one"):
            for selector in ("[class*=agent]", "[class*=advisor]", "[class*=contact]", "[itemprop=agent]"):
                node = soup.select_one(selector)
                if node:
                    text = node.get_text(" ", strip=True)
                    if text:
                        return text
        return ""
