!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import json
import time
import gzip
import io
import re
import requests
from collections import Counter
from urllib.parse import urlparse, urljoin
from urllib import robotparser
from bs4 import BeautifulSoup

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service

# -------------------------------------------------------------------
# Config
# -------------------------------------------------------------------
SITEMAP_URL = "https://docs.sorted.com/sitemap.xml"
OUTPUT_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_FILE = os.path.join(OUTPUT_DIR, "sorted_docs_index.json")
ERRORS_FILE = os.path.join(OUTPUT_DIR, "sorted_docs_errors.json")

# Crawl politeness
REQUEST_DELAY_SEC = float(os.getenv("REQUEST_DELAY_SEC", "0.5"))
USE_SELENIUM = os.getenv("USE_SELENIUM", "1") == "1"

# Skip obvious non-HTML assets by extension
EXCLUDE_EXTENSIONS = {
    ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg",
    ".ico", ".bmp", ".mp4", ".mp3", ".avi", ".mov",
    ".zip", ".gz", ".rar", ".7z", ".tar", ".tgz",
    ".css", ".js", ".map", ".woff", ".woff2", ".ttf", ".eot"
}

# Derive origin for absolute URL handling
parsed_origin = urlparse(SITEMAP_URL)
ORIGIN = f"{parsed_origin.scheme}://{parsed_origin.netloc}"

# -------------------------------------------------------------------
# Helpers
# -------------------------------------------------------------------
def to_absolute(u: str) -> str:
    """Normalize sitemap URL entries to absolute URLs."""
    if not u:
        return ORIGIN + "/"
    u = u.strip()
    if u.startswith("//"):  # protocol-relative
        return f"{parsed_origin.scheme}:{u}"
    if u.startswith("http://") or u.startswith("https://"):
        return u
    # bare path or relative — join to origin
    return urljoin(ORIGIN, u)


def setup_driver():
    if not USE_SELENIUM:
        print("⚙️  USE_SELENIUM=0 — using requests/BS4 only")
        return None
    print("🛠 Setting up Selenium Chrome driver...")
    options = Options()
    options.add_argument("--headless=new")
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    # Adjust these paths to your environment if needed
    options.binary_location = "/usr/bin/chromium-browser"
    service = Service("/usr/bin/chromedriver")
    driver = webdriver.Chrome(service=service, options=options)
    print("✅ Driver setup complete")
    return driver


def _get_xml(url: str) -> bytes:
    print(f"🌐 GET {url}")
    resp = requests.get(url, timeout=20, headers={"Accept": "application/xml,text/xml,*/*"})
    print(f"📡 Status: {resp.status_code} | {len(resp.content)} bytes")
    resp.raise_for_status()
    content = resp.content
    if url.lower().endswith(".gz"):
        print("🗜 Decompressing .gz sitemap...")
        content = gzip.GzipFile(fileobj=io.BytesIO(content)).read()
    return content


def _parse_sitemap(xml_bytes: bytes):
    """
    Returns either:
      - ('index', [child_sitemap_urls])
      - ('urlset', [(loc, lastmod_or_None), ...])
    """
    soup = BeautifulSoup(xml_bytes, "xml")
    if soup.find("sitemapindex"):
        children = [loc.get_text(strip=True) for loc in soup.find_all("loc")]
        return "index", children
    urls = []
    for url in soup.find_all("url"):
        loc = url.find("loc").get_text(strip=True) if url.find("loc") else None
        lastmod = url.find("lastmod").get_text(strip=True) if url.find("lastmod") else None
        if loc:
            urls.append((loc, lastmod))
    return "urlset", urls

def collect_all_sitemap_urls(root_url: str):
    print(f"📥 Fetching root sitemap: {root_url}")
    xml = _get_xml(root_url)
    kind, data = _parse_sitemap(xml)

    urls_with_lastmod = []
    to_expand = []

    if kind == "index":
        to_expand.extend(data)
        print(f"🧭 Root is an index with {len(to_expand)} child sitemaps")
    else:
        urls_with_lastmod.extend(data)
        print(f"🔗 Root URL set contains {len(urls_with_lastmod)} URLs")

    # Expand children (and grandchildren if they’re also indexes)
    for i, sm in enumerate(to_expand, 1):
        print(f"   [{i}/{len(to_expand)}] ⬇️ Child sitemap: {sm}")
        try:
            xml = _get_xml(sm)
            k, d = _parse_sitemap(xml)
            if k == "index":
                print(f"      ↪️ Child is an index with {len(d)} grandchildren")
                for j, sm2 in enumerate(d, 1):
                    print(f"         [{j}/{len(d)}] ⬇️ Grandchild: {sm2}")
                    gxml = _get_xml(sm2)
                    gk, gd = _parse_sitemap(gxml)
                    if gk == "urlset":
                        urls_with_lastmod.extend(gd)
            else:
                urls_with_lastmod.extend(d)
        except Exception as e:
            print(f"   ❌ Failed to expand sitemap {sm}: {e}")

    # Deduplicate while preferring entries with lastmod
    by_url = {}
    for loc, lastmod in urls_with_lastmod:
        if loc not in by_url or (lastmod and not by_url[loc]):
            by_url[loc] = lastmod

    # Make every URL absolute
    final = [(to_absolute(u), by_url[u]) for u in sorted(by_url.keys())]
    print(f"📊 Collected {len(final)} total URLs (absolute) before filtering")

    # Diagnostics
    print("🧪 Sample URLs (first 10):")
    for u, lm in final[:10]:
        print(f"   • {u} | lastmod={lm}")

    # Host & path histograms
    host_counts = Counter(urlparse(u).netloc.lower().rstrip(".") for u, _ in final)
    print("🏷 Hostname counts:")
    for h, c in host_counts.most_common():
        print(f"   {h}: {c}")

    path_counts = Counter(urlparse(u).path.split("/")[1] or "/" for u, _ in final)
    print("🗂 Top-level path segment counts:")
    for p, c in path_counts.most_common(15):
        print(f"   /{p}: {c}")

    return final

def is_probably_html(url: str) -> bool:
    path = urlparse(url).path.lower()
    _, ext = os.path.splitext(path)
    return ext == "" or ext not in EXCLUDE_EXTENSIONS


def load_robots_for(urls):
    """Load robots.txt per host (best effort)."""
    print("🤖 Loading robots.txt per host...")
    per_host = {}
    hosts = sorted({urlparse(u).netloc for u, _ in urls})
    for host in hosts:
        if not host:
            print("   ⚠️ Skipping robots load for empty host (should not happen with absolute URLs)")
            per_host[host] = None
            continue
        robots_url = f"https://{host}/robots.txt"
        rp = robotparser.RobotFileParser()
        try:
            rp.set_url(robots_url)
            rp.read()
            per_host[host] = rp
            print(f"   ✅ robots.txt loaded for {host}")
        except Exception as e:
            per_host[host] = None
            print(f"   ⚠️ robots.txt load failed for {host}: {e}")
    return per_host


def allowed_by_robots(url: str, robots_map) -> bool:
    host = urlparse(url).netloc
    rp = robots_map.get(host)
    if not rp:
        return True  # be permissive if we can’t load
    return rp.can_fetch("*", url)


def scrape_with_requests(url: str):
    try:
        resp = requests.get(url, timeout=20, headers={"User-Agent": "SortedDocsIndexer/1.0"})
        status = resp.status_code
        if status >= 400:
            print(f"   ❌ HTTP {status} for {url}")
            return {"url": url, "error": f"http_{status}"}
        soup = BeautifulSoup(resp.text, "html.parser")
        return extract_fields(soup, url)
    except Exception as e:
        return {"url": url, "error": f"requests_exc::{e}"}


def scrape_with_selenium(driver, url: str):
    try:
        driver.get(url)
        time.sleep(0.75)
        soup = BeautifulSoup(driver.page_source, "html.parser")
        return extract_fields(soup, url)
    except Exception as e:
        return {"url": url, "error": f"selenium_exc::{e}"}
    
def extract_fields(soup: BeautifulSoup, url: str) -> dict:
    title = (soup.title.string or "").strip() if soup.title else ""
    meta_desc = ""
    md = soup.find("meta", attrs={"name": "description"})
    if md and md.get("content"):
        meta_desc = md["content"].strip()

    # canonical (handle rel being list or string)
    canonical = ""
    link_can = soup.find("link", rel=lambda v: v and ("canonical" in v if isinstance(v, list) else v == "canoni>
    if link_can and link_can.get("href"):
        canonical = link_can["href"].strip()

    # headings
    headings = []
    for tag in ["h1", "h2", "h3"]:
        for el in soup.find_all(tag):
            text = el.get_text(separator=" ", strip=True)
            if text:
                headings.append({"tag": tag, "text": text})

    # naive text length for quick quality gate
    main_text = soup.get_text(separator=" ", strip=True)
    word_count = len(re.findall(r"\w+", main_text))

    # compact keyword set from title/desc/headings
    kw_source = " ".join([title, meta_desc] + [h["text"] for h in headings]).strip()
    keywords = list({w.lower() for w in kw_source.split() if w})

    return {
        "url": url,
        "canonical": canonical or url,
        "title": title or "Untitled",
        "description": meta_desc,
        "headings": headings,
        "word_count": word_count,
        "keywords": keywords,
    }

# -------------------------------------------------------------------
# Main
# -------------------------------------------------------------------
def main():
    driver = setup_driver()
    collected = collect_all_sitemap_urls(SITEMAP_URL)

    robots_map = load_robots_for(collected)

    all_docs = []
    errors = []

    # Skip non-HTML-like URLs, but log them
    candidates = []
    for u, lastmod in collected:
        if is_probably_html(u):
            candidates.append((u, lastmod))
        else:
            print(f"   ⛔ Skipping non-HTML asset: {u}")

    print(f"🔍 Will attempt to scrape {len(candidates)} pages")

    for idx, (url, lastmod) in enumerate(candidates, 1):
        print(f"\n[{idx}/{len(candidates)}] ➡️ {url}")
        if not allowed_by_robots(url, robots_map):
            print("   🚫 Blocked by robots.txt")
            errors.append({"url": url, "error": "robots_blocked"})
            continue

        result = scrape_with_selenium(driver, url) if driver else scrape_with_requests(url)

        if result and "error" not in result:
            if lastmod:
                result["lastmod"] = lastmod
            all_docs.append(result)
            print(f"   ✅ Scraped: title='{result.get('title','')[:80]}' | words={result.get('word_count')}")
        else:
            err = result if result else {"url": url, "error": "unknown"}
            errors.append(err)
            print(f"   ❌ Failed: {err.get('error')}")

        time.sleep(REQUEST_DELAY_SEC)

    if driver:
        driver.quit()

    # Output
    with open(OUTPUT_FILE, "w") as f:
        json.dump(all_docs, f, indent=2)
    with open(ERRORS_FILE, "w") as f:
        json.dump(errors, f, indent=2)

    # Summary
    print("\n📦 SUMMARY")
    print(f"   ✅ Indexed: {len(all_docs)}")
    print(f"   ❌ Errors:  {len(errors)}")
    host_counts = Counter(urlparse(d["url"]).netloc for d in all_docs)
    print("   Hosts:", dict(host_counts))
    seg_counts = Counter(urlparse(d["url"]).path.split("/")[1] or "/" for d in all_docs)
    print("   Top segments:", dict(seg_counts))
    print(f"\n💾 Saved docs to: {OUTPUT_FILE}")
    print(f"   Error log to: {ERRORS_FILE}")

if __name__ == "__main__":
    main()