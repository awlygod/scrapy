# Scrapy

Scrapy turns an entire website into a single, clean Markdown file. Paste in a link, and it crawls every page on that domain, pulls out the real content while skipping navigation bars, ads, and footers, and hands you back one file that's ready to drop into any LLM.

## Quick start (Docker)

This is the fastest way to run Scrapy. You do not need Python or any dependencies installed locally, only Docker.

```bash
docker build -t scrapy .
docker run -p 8000:8000 scrapy
```

Then open http://localhost:8000 in your browser, paste a URL, and click Scrape.

Whenever you change the code, run those same two commands again to rebuild and restart the container.

If you are using PowerShell and prefer a single line, use a semicolon instead of `&&`:

```powershell
docker build -t scrapy . ; docker run -p 8000:8000 scrapy
```

## Running without Docker

If you would rather run it directly with Python:

```bash
cd scraper-agent/backend
python3 -m venv venv
source venv/bin/activate   # on Windows: venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

Then open http://localhost:8000 the same way.

## Using the app

1. Paste the URL of the site you want to scrape.
2. Click Scrape. A live log will show each page as it's crawled.
3. Click Stop at any point if you want to end the crawl early. You'll still get a file with everything collected so far.
4. When it finishes, you can View the result as a formatted page in your browser, or Download the raw `.md` file.
5. Click "Scrape another site" to reset and start over.

### Optional settings

Click "options" under the input box to adjust:

* Max pages: how many pages to crawl before stopping (default 100)
* Max depth: how many hops away from the starting page to follow links (default 6)
* Requests per second: how fast to send requests, to stay polite to the target site (default 2)

## How the crawling works

Scrapy is built to avoid a common trap on directory style sites: burning its whole page budget on near duplicate filter views (for example `?industry=B2B`, `?vc=YCombinator`, and every combination of the two) instead of finding genuinely new content. It handles this in a few ways:

1. It checks for a `sitemap.xml` file first. If the site publishes one, that's treated as the authoritative list of real pages and crawled before anything else.
2. Plain URLs and pagination style links (like `?page=2`) are crawled before filter or query permutation links.
3. Only a small number of query string variants of the same path are crawled, so a combinatorial filter UI can't dominate the crawl.
4. Every page's extracted content is hashed. If the same content turns up again under a different URL, it's skipped instead of duplicated in the final file.

It also respects `robots.txt` automatically and only follows links on the same domain as the URL you started with.

## A note on JavaScript heavy sites

Scrapy fetches raw HTML and does not run a browser. If a site renders its content entirely client side (for example, a React or Vue app with nothing in the server rendered HTML), the crawler will not see that content. If you run into this, a Playwright based fetch mode can be added to render pages before extracting them.

## Project structure

```
scraper-agent/
  Dockerfile
  .dockerignore
  backend/
    main.py
    crawler.py
    extractor.py
    requirements.txt
  frontend/
    index.html
```