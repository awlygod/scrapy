# Scrapy

Paste a link, it crawls every page on that domain, extracts the real content
(skips nav/ads/footers), and hands you back one clean Markdown file.

## Run with Docker (one command)

```bash
docker build -t scrapy . && docker run -p 8000:8000 scrapy
```

Open **http://localhost:8000** in your browser, paste a URL, click **Scrape**.

That's it — no Python setup needed. Every time you change the code, re-run
that same command to rebuild and restart.

## Run without Docker

```bash
cd scraper-agent/backend
python3 -m venv venv
source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

## Run

```bash
python main.py
```

Open **http://localhost:8000** in your browser, paste a URL, click **Scrape**.

## Options (click "options" under the input)

- **Max pages** — stop after this many pages (default 100)
- **Max depth** — how many link-hops from the start page to follow (default 6)
- **Requests/sec** — rate limit to be polite to the target site (default 2)

## Notes

- Respects `robots.txt` automatically — it won't crawl pages the site disallows.
- Only follows links on the **same domain** as the URL you paste.
- The output file has a table of contents at the top, then each page's content
  under its own heading with the source URL noted — ready to paste into any LLM.
- For sites that render content with JavaScript (heavy React/Vue apps with no
  server-rendered HTML), this crawler won't see the content since it doesn't
  run a browser. If you hit that, let me know and I can add a Playwright-based
  fetch mode.