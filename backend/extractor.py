"""
extractor.py
Turns a raw HTML page into clean Markdown, stripping nav bars, ads,
footers, and boilerplate. Uses trafilatura (built for exactly this),
with a BeautifulSoup fallback if extraction comes back empty.
"""

from typing import Optional
import trafilatura
from bs4 import BeautifulSoup


def html_to_markdown(html: str, url: str) -> Optional[str]:
    """Return clean markdown content for a page, or None if nothing usable found."""
    extracted = trafilatura.extract(
        html,
        url=url,
        output_format="markdown",
        include_links=True,
        include_images=False,
        include_tables=True,
        favor_recall=True,
    )
    if extracted and extracted.strip():
        return extracted.strip()

    # Fallback: crude paragraph/heading extraction if trafilatura finds nothing
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header", "aside", "form"]):
        tag.decompose()

    parts = []
    for el in soup.find_all(["h1", "h2", "h3", "h4", "p", "li"]):
        text = el.get_text(strip=True)
        if not text:
            continue
        if el.name in ("h1", "h2", "h3", "h4"):
            level = int(el.name[1])
            parts.append(f"{'#' * level} {text}")
        elif el.name == "li":
            parts.append(f"- {text}")
        else:
            parts.append(text)

    result = "\n\n".join(parts).strip()
    return result if result else None


def slugify_anchor(title: str) -> str:
    """Simple GitHub-style anchor slug for the table of contents."""
    slug = "".join(c.lower() if c.isalnum() or c.isspace() else "" for c in title)
    return "-".join(slug.split())