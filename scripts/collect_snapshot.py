"""Collect the content area of the Getnet pages listed in scripts/urls.txt.

Run from the repository root:

    uv run --with httpx==0.29.0 --with beautifulsoup4==4.15.0 python scripts/collect_snapshot.py

Output: snapshot/pages/NNN.html with the content area of each page, and snapshot/index.json
with the file name, the URL, the title and the collection date of each page.
"""

import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
URLS = ROOT / "scripts" / "urls.txt"
SNAPSHOT = ROOT / "snapshot"
REMOVED_TAGS = ["script", "style", "noscript", "svg", "form", "iframe"]
USER_AGENT = "Mozilla/5.0 (compatible; snapshot-collector)"
PAUSE_SECONDS = 0.3


def content_selector(url: str) -> str:
    """Return the CSS selector of the content area for the site of the URL."""
    return "main" if "www.getnet.net" in url else "div.c-wrapper"


def extract(html: str, url: str) -> tuple[str, str]:
    """Return the page title and the HTML of the content area, without scripts, styles and forms."""
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else ""
    area = soup.select_one(content_selector(url))
    if area is None:
        raise ValueError(f"No content area in {url}")
    for tag in area(REMOVED_TAGS):
        tag.decompose()
    return title, str(area)


def collect() -> int:
    """Download every URL, write the snapshot and return the number of pages."""
    urls = [line.strip() for line in URLS.read_text(encoding="utf-8").splitlines() if line.strip()]
    pages = SNAPSHOT / "pages"
    pages.mkdir(parents=True, exist_ok=True)
    index: list[dict[str, str]] = []
    collected_at = datetime.now(UTC).date().isoformat()
    with httpx.Client(follow_redirects=True, timeout=30, headers={"User-Agent": USER_AGENT}) as client:
        for number, url in enumerate(urls, start=1):
            response = client.get(url)
            response.raise_for_status()
            title, area = extract(response.text, url)
            name = f"{number:03d}.html"
            (pages / name).write_text(area, encoding="utf-8")
            index.append({"file": name, "url": url, "title": title, "collected_at": collected_at})
            time.sleep(PAUSE_SECONDS)
    (SNAPSHOT / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return len(index)


if __name__ == "__main__":
    print(collect(), "pages")
    sys.exit(0)
