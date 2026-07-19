"""
main.py
FastAPI app that ties the crawler + extractor together, streams live
progress to the frontend over a WebSocket, and serves the final
assembled Markdown file for download.

Run with:  python main.py
Then open: http://localhost:8000
"""

import asyncio
import hashlib
import io
import json
import re
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse, FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
import markdown as md_lib

from crawler import SiteCrawler
from extractor import html_to_markdown, slugify_anchor

app = FastAPI(title="Scraper Agent")

FRONTEND_DIR = Path(__file__).parent.parent / "frontend"

# in-memory store of finished jobs, keyed by job id, so the browser
# can download the result after the websocket closes
FINISHED_JOBS: dict[str, str] = {}


@app.get("/")
async def index():
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/download/{job_id}")
async def download(job_id: str):
    content = FINISHED_JOBS.get(job_id)
    if content is None:
        return {"error": "job not found or not finished yet"}
    filename = f"scrape-{job_id}.md"
    return StreamingResponse(
        io.BytesIO(content.encode("utf-8")),
        media_type="text/markdown",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


PREVIEW_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{title}</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Source+Sans+3:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>
  :root {{
    --bg: #000000;
    --bg-raised: #0f0f0f;
    --border: #333333;
    --text: #ffffff;
    --text-dim: #999999;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font-family: 'Source Sans 3', sans-serif;
    line-height: 1.65;
    padding: 48px 24px 96px;
  }}
  .doc {{
    max-width: 720px;
    margin: 0 auto;
  }}
  .topbar {{
    max-width: 720px;
    margin: 0 auto 32px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    border-bottom: 1px solid var(--border);
    padding-bottom: 16px;
  }}
  .topbar a {{
    color: #000000;
    background: #ffffff;
    text-decoration: none;
    font-weight: 600;
    font-size: 13px;
    padding: 8px 14px;
    border-radius: 6px;
  }}
  .topbar span {{
    font-size: 12px;
    letter-spacing: 0.1em;
    text-transform: uppercase;
    color: var(--text-dim);
  }}
  h1, h2, h3, h4 {{
    font-weight: 700;
    line-height: 1.3;
    margin-top: 2em;
    margin-bottom: 0.5em;
  }}
  h1 {{ font-size: 28px; margin-top: 0; }}
  h2 {{ font-size: 22px; border-top: 1px solid var(--border); padding-top: 32px; }}
  h3 {{ font-size: 18px; }}
  p {{ color: #e6e6e6; margin: 0.9em 0; }}
  a {{ color: #ffffff; text-decoration-color: var(--text-dim); }}
  em {{ color: var(--text-dim); font-style: italic; }}
  ul, ol {{ color: #e6e6e6; padding-left: 1.4em; }}
  li {{ margin: 0.3em 0; }}
  hr {{ border: none; border-top: 1px solid var(--border); margin: 2.5em 0; }}
  code {{
    background: var(--bg-raised);
    border: 1px solid var(--border);
    border-radius: 4px;
    padding: 0.15em 0.4em;
    font-size: 0.9em;
  }}
  table {{ border-collapse: collapse; width: 100%; margin: 1em 0; }}
  th, td {{ border: 1px solid var(--border); padding: 8px 12px; text-align: left; }}
  th {{ background: var(--bg-raised); }}
</style>
</head>
<body>
  <div class="topbar">
    <span>Scrapy — preview</span>
    <a href="/download/{job_id}">Download .md</a>
  </div>
  <div class="doc">
    {content}
  </div>
</body>
</html>"""


@app.get("/view/{job_id}", response_class=HTMLResponse)
async def view(job_id: str):
    raw_markdown = FINISHED_JOBS.get(job_id)
    if raw_markdown is None:
        return HTMLResponse(
            "<body style='background:#000;color:#fff;font-family:sans-serif;"
            "padding:48px;'>Job not found or not finished yet.</body>",
            status_code=404,
        )
    rendered = md_lib.markdown(
        raw_markdown, extensions=["extra", "sane_lists", "toc"]
    )
    html = PREVIEW_TEMPLATE.format(title="Scrapy preview", job_id=job_id, content=rendered)
    return HTMLResponse(html)


@app.websocket("/ws/crawl")
async def ws_crawl(websocket: WebSocket):
    await websocket.accept()
    try:
        config = await websocket.receive_json()
        start_url = config["url"].strip()
        max_pages = int(config.get("max_pages", 100))
        max_depth = int(config.get("max_depth", 6))
        rps = float(config.get("requests_per_second", 2))

        if not start_url.startswith(("http://", "https://")):
            start_url = "https://" + start_url

        job_id = re.sub(r"[^a-zA-Z0-9]", "-", urlparse(start_url).netloc) + "-" + \
            datetime.now().strftime("%Y%m%d%H%M%S")

        await websocket.send_json({
            "type": "status", "message": f"Starting crawl of {start_url}"
        })

        crawler = SiteCrawler(
            start_url=start_url,
            max_pages=max_pages,
            max_depth=max_depth,
            requests_per_second=rps,
        )

        sections = []  # (title, url, markdown)
        page_count = 0       # unique pages actually kept
        pages_visited = 0    # total pages fetched, including duplicates
        seen_content_hashes: set[str] = set()

        def content_hash(text: str) -> str:
            normalized = re.sub(r"\s+", " ", text.strip().lower())
            return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

        # Listen for a "stop" message concurrently while the crawl runs,
        # so the user can interrupt mid-crawl instead of waiting it out.
        stop_event = asyncio.Event()

        async def listen_for_stop():
            try:
                while True:
                    incoming = await websocket.receive_json()
                    if incoming.get("type") == "stop":
                        stop_event.set()
                        break
            except (WebSocketDisconnect, Exception):
                stop_event.set()

        listener_task = asyncio.create_task(listen_for_stop())

        crawl_gen = crawler.crawl()
        try:
            async for page in crawl_gen:
                if stop_event.is_set():
                    break

                if page.error:
                    await websocket.send_json({
                        "type": "page_error", "url": page.url, "error": page.error
                    })
                    continue

                pages_visited += 1
                md = html_to_markdown(page.html, page.url)

                is_duplicate = False
                if md:
                    h = content_hash(md)
                    if h in seen_content_hashes:
                        is_duplicate = True
                    else:
                        seen_content_hashes.add(h)
                        sections.append((page.title or page.url, page.url, md))
                        page_count += 1

                await websocket.send_json({
                    "type": "page_done",
                    "url": page.url,
                    "title": page.title,
                    "count": page_count,
                    "visited": pages_visited,
                    "duplicate": is_duplicate,
                })
        finally:
            await crawl_gen.aclose()
            if not listener_task.done():
                listener_task.cancel()

        stopped_early = stop_event.is_set()

        # assemble final markdown file
        domain = urlparse(start_url).netloc
        status_note = " (stopped early by user)" if stopped_early else ""
        dedup_note = f" — {pages_visited} pages visited, {page_count} unique kept" \
            if pages_visited != page_count else ""
        toc_lines = [f"# {domain} — full site export", "",
                     f"_Crawled {page_count} unique pages on {datetime.now().strftime('%Y-%m-%d %H:%M')}"
                     f"{dedup_note}{status_note}_",
                     "", "## Table of contents", ""]
        body_lines = []
        for title, url, md in sections:
            anchor = slugify_anchor(title)
            toc_lines.append(f"- [{title}]({url}) — [jump](#{anchor})")
            body_lines.append(f"\n---\n\n## {title}\n\n_Source: {url}_\n\n{md}\n")

        full_markdown = "\n".join(toc_lines) + "\n" + "\n".join(body_lines)
        FINISHED_JOBS[job_id] = full_markdown

        await websocket.send_json({
            "type": "complete",
            "job_id": job_id,
            "page_count": page_count,
            "pages_visited": pages_visited,
            "stopped_early": stopped_early,
            "download_url": f"/download/{job_id}",
            "view_url": f"/view/{job_id}",
        })

    except WebSocketDisconnect:
        pass
    except Exception as e:
        try:
            await websocket.send_json({"type": "error", "message": str(e)})
        except Exception:
            pass
    finally:
        try:
            await websocket.close()
        except Exception:
            pass


# serve any static assets (css/js if you split them out later)
app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=False)