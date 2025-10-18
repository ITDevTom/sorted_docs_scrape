from __future__ import annotations

import argparse
import json
import logging
import re
from collections import Counter
from dataclasses import dataclass
from typing import Iterable, List, Optional
from urllib.parse import urljoin, urlparse
from xml.etree import ElementTree as ET

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from pydantic import BaseModel
from requests import Response


USER_AGENT = (
    "sorted-docs-scraper/0.1 (+https://github.com/ITDevTom/sorted_docs_scrape)"
)
REQUEST_TIMEOUT = 20
KEYWORD_COUNT = 15


class Heading(BaseModel):
    tag: str
    text: str


class DocumentEntry(BaseModel):
    url: str
    canonical: str
    title: str
    description: str
    headings: List[Heading]
    word_count: int
    keywords: List[str]
    lastmod: Optional[str]


@dataclass
class SitemapLocation:
    url: str
    lastmod: Optional[str]


def fetch_url(url: str, session: requests.Session) -> Response:
    response = session.get(url, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    return response


def parse_sitemap(content: str, base_url: str) -> List[SitemapLocation]:
    root = ET.fromstring(content)
    namespace = ""
    if root.tag.startswith("{"):
        namespace = root.tag.split("}", 1)[0] + "}"

    if root.tag == f"{namespace}sitemapindex":
        locations: List[SitemapLocation] = []
        for child in root.findall(f"{namespace}sitemap"):
            loc = child.findtext(f"{namespace}loc")
            if not loc:
                continue
            if not urlparse(loc).netloc:
                loc = urljoin(base_url, loc)
            lastmod = child.findtext(f"{namespace}lastmod")
            locations.extend(fetch_sitemap_locations(loc))
        return locations

    locations = []
    for url_el in root.findall(f"{namespace}url"):
        loc = url_el.findtext(f"{namespace}loc")
        if not loc:
            continue
        if not urlparse(loc).netloc:
            loc = urljoin(base_url, loc)
        lastmod = url_el.findtext(f"{namespace}lastmod")
        locations.append(SitemapLocation(loc, lastmod))
    return locations


def fetch_sitemap_locations(sitemap_url: str) -> List[SitemapLocation]:
    with requests.Session() as session:
        session.headers["User-Agent"] = USER_AGENT
        response = fetch_url(sitemap_url, session)
    content = response.text
    parsed = urlparse(sitemap_url)
    base_url = f"{parsed.scheme}://{parsed.netloc}"
    return parse_sitemap(content, base_url)


def extract_text_nodes(soup: BeautifulSoup) -> str:
    for element in soup(["script", "style", "noscript"]):
        element.decompose()
    return soup.get_text(separator=" ", strip=True)


def derive_keywords(text: str) -> List[str]:
    raw_tokens = re.findall(r"[A-Za-z0-9|_-]+", text.lower())
    counter = Counter(raw_tokens)
    most_common = [token for token, _ in counter.most_common(KEYWORD_COUNT)]
    return most_common


def extract_headings(soup: BeautifulSoup) -> List[Heading]:
    headings: List[Heading] = []
    for tag_name in ("h1", "h2", "h3"):
        for element in soup.find_all(tag_name):
            text = element.get_text(strip=True)
            if text:
                headings.append(Heading(tag=tag_name, text=text))
    return headings


def resolve_canonical(url: str, soup: BeautifulSoup) -> str:
    link = soup.find("link", rel=lambda value: value and "canonical" in value.lower())
    canonical = link.get("href", "").strip() if link else ""
    if canonical:
        parsed = urlparse(canonical)
        if not parsed.netloc:
            return urljoin(url, canonical)
        return canonical
    return url


def build_document_entry(
    url: str,
    html: str,
    lastmod: Optional[str],
) -> DocumentEntry:
    soup = BeautifulSoup(html, "lxml")
    title = soup.title.string.strip() if soup.title and soup.title.string else ""
    if not title:
        h1 = soup.find("h1")
        title = h1.get_text(strip=True) if h1 else ""

    description_tag = soup.find("meta", attrs={"name": "description"})
    description = (
        description_tag.get("content", "").strip() if description_tag else ""
    )

    text = extract_text_nodes(soup)
    word_count = len(text.split())
    keywords = derive_keywords(text)

    return DocumentEntry(
        url=url,
        canonical=resolve_canonical(url, soup),
        title=title,
        description=description,
        headings=extract_headings(soup),
        word_count=word_count,
        keywords=keywords,
        lastmod=lastmod,
    )


def iterate_page_metadata(
    sitemap_url: str,
    limit: Optional[int],
) -> Iterable[DocumentEntry]:
    locations = fetch_sitemap_locations(sitemap_url)
    if limit is not None:
        locations = locations[:limit]

    with requests.Session() as session:
        session.headers["User-Agent"] = USER_AGENT
        for location in locations:
            try:
                response = fetch_url(location.url, session)
            except requests.RequestException as exc:
                logging.warning("Failed to fetch %s: %s", location.url, exc)
                continue
            try:
                yield build_document_entry(location.url, response.text, location.lastmod)
            except Exception as exc:  # noqa: BLE001
                logging.warning("Failed to parse %s: %s", location.url, exc)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Scrape Sorted documentation pages and emit JSON metadata."
    )
    parser.add_argument(
        "--sitemap",
        default="https://docs.sorted.com/sitemap.xml",
        help="Sitemap URL to seed the crawl.",
    )
    parser.add_argument(
        "--output",
        default="sorted_docs.json",
        help="Path to the JSON output file.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Limit the number of pages processed (useful for testing).",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
        help="Adjust logging verbosity.",
    )
    return parser.parse_args()


def main() -> None:
    load_dotenv()
    args = parse_args()
    logging.basicConfig(level=args.log_level, format="%(levelname)s %(message)s")

    entries = list(iterate_page_metadata(args.sitemap, args.limit))
    with open(args.output, "w", encoding="utf-8") as handle:
        json.dump([entry.dict() for entry in entries], handle, indent=2, ensure_ascii=False)
    logging.info("Wrote %d entries to %s", len(entries), args.output)


if __name__ == "__main__":
    main()
