"""Make scraper package importable."""

from scraper.hotfrog_scraper import HotfrogScraper
from scraper.real_estate_patterns import RealEstatePatternSelector, TemplateMatch
from scraper.real_estate_playwright import PlaywrightRenderer, PlaywrightRenderResult
from scraper.real_estate_v2 import RealEstateV2Scraper
