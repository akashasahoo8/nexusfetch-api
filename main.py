from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, FileResponse
from starlette.background import BackgroundTask
import httpx
import yt_dlp
from bs4 import BeautifulSoup
from playwright.async_api import async_playwright
from urllib.parse import urlparse, unquote, urljoin
import ipaddress
import socket
import os
import re
import subprocess
import tempfile

app = FastAPI(title="NexusFetch AI Pro + Playwright Engine")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

PROXY_URL = os.getenv("PROXY_URL", "").strip() or None
SESSION_COOKIE = os.getenv("SESSION_COOKIE", "").strip() or None

def get_headers(include_cookie: bool = True) -> dict:
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://suno.com/",
        "Origin": "https://suno.com",
    }
    if include_cookie and SESSION_COOKIE:
        headers["Cookie"] = SESSION_COOKIE
    return headers

def is_safe_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return False
        ip = socket.gethostbyname(parsed.hostname)
        ip_obj = ipaddress.ip_address(ip)
        return not (ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_reserved)
    except Exception:
        return False

def cleanup_files(*paths):
    for p in paths:
        try:
            if p and os.path.exists(p):
                os.remove(p)
        except Exception:
            pass

async def extract_media_with_playwright(target_url: str) -> dict | None:
    """Headless Chromium se JavaScript pages ke network stream (.mp3/.m4a/.mp4) pakadta hai."""
    captured_media = []

    launch_args = {"headless": True, "args": ["--no-sandbox", "--disable-dev-shm-usage"]}
    if PROXY_URL:
        launch_args["proxy"] = {"server": PROXY_URL}

    async with async_playwright() as p:
        browser = await p.chromium.launch(**launch_args)
        context = await browser.new_context(user_agent=get_headers(False)["User-Agent"])

        if SESSION_COOKIE and "suno.com" in urlparse(target_url).netloc.lower():
            cookies = []
            for pair in SESSION_COOKIE.split(";"):
                if "=" in pair:
                    k, v = pair.strip().split("=", 1)
                    cookies.append({"name": k.strip(), "value": v.strip(), "domain": ".suno.com", "path": "/"})
            if cookies:
                await context.add_cookies(cookies)

        page = await context.new_page()

        def handle_response(response):
            r_url = response.url
            ct = response.headers.get("content-type", "").lower()
            if any(ext in r_url.lower() for ext in [".mp3", ".m4a", ".mp4", ".wav"]) or "audio/" in ct or "video/" in ct:
                if "sil-100.mp3" not in r_url:
                    captured_media.append((r_url, ct))

        page.on("response", handle_response)

        try:
            await page.goto(target_url, wait_until="networkidle", timeout=25000)
            await page.wait_for_timeout(2500)
            title = await page.title()
        except Exception:
            title = "extracted_media"
        finally:
            await browser.close()

    if captured_media:
        media_url, ct = captured_media[0]
        clean_title = re.sub(r'[^\w\s-]', '', title).strip().replace(" ", "_") or "extracted_media"
        ext = "mp3" if ("mp3" in media_url or "m4a" in media_url or "audio" in ct) else "mp4"
        return {
            "mode": "playwright_stream",
            "filename": f"{clean_title}.{ext}",
            "content_type": "audio/mpeg" if ext == "mp3" else "video/mp4",
            "size_bytes": "Captured Stream",
            "direct_url": media_url
        }
    return None

@app.get("/")
def health_check():
    return {
        "status": "online",
        "proxy_enabled": bool(PROXY_URL),
        "session_cookie_loaded": bool(SESSION_COOKIE),
        "playwright_ready": True
    }

@app.get("/api/inspect")
async def inspect_url(url: str):
    if not is_safe_url(url):
        raise HTTPException(status_code=400, detail="Invalid or restricted URL.")

    client_kwargs = {"follow_redirects": True, "timeout": 20.0, "headers": get_headers(True)}
    if PROXY_URL:
        client_kwargs["proxies"] = PROXY_URL

    async with httpx.AsyncClient(**client_kwargs) as client:
        try:
            # 1. Suno Authorized API + HTML Extractor
            if "suno.com" in urlparse(url).netloc.lower():
                res = await client.get(url)
                final_url = str(res.url)
                html_text = res.text
                soup = BeautifulSoup(html_text, "html.parser")

                og_title = soup.find("meta", property="og:title")
                raw_title = og_title["content"] if og_title and og_title.get("content") else "Suno_Song"
                clean_title = re.sub(r'[^\w\s-]', '', raw_title).strip().replace(" ", "_") or "Suno_Song"

                uuid_match = re.search(
                    r'([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})',
                    final_url + " " + html_text
                )
                if uuid_match:
                    song_id = uuid_match.group(1)
                    # Try official authorized Suno clip API if SESSION_COOKIE is provided
                    if SESSION_COOKIE:
                        api_res = await client.get(f"https://studio-api.prod.suno.com/api/clip/{song_id}")
                        if api_res.status_code == 200:
                            clip_data = api_res.json()
                            audio_url = clip_data.get("audio_url")
                            if not audio_url and clip_data.get("media_urls"):
                                audio_url = clip_data["media_urls"][0].get("url")
                            if audio_url and "forbidden" not in audio_url:
                                return {
                                    "mode": "suno_authorized",
                                    "filename": f"{clean_title}.mp3",
                                    "content_type": "audio/mpeg",
                                    "size_bytes": "Authorized Stream",
                                    "direct_url": audio_url
                                }

                # Fallback regex scan on HTML
                media_match = re.search(
                    r'https://[a-zA-Z0-9.-]+\.(?:cloudfront\.net|suno\.ai)/[^"\\\s]+\.(?:m4a|mp3)',
                    html_text
                )
                if media_match:
                    return {
                        "mode": "suno_stream",
                        "filename": f"{clean_title}.mp3",
                        "content_type": "audio/mpeg",
                        "size_bytes": "Suno Stream",
                        "direct_url": media_match.group(0)
                    }

            # 2. Direct File Check (.mp3, .mp4, .pdf, .apk, .zip, images)
            content_type = ""
            content_length = "Unknown"
            try:
                head_res = await client.head(url)
                if head_res.status_code < 400:
                    content_type = head_res.headers.get("content-type", "").lower()
                    content_length = head_res.headers.get("content-length", "Unknown")
            except Exception:
                pass

            if not content_type:
                async with client.stream("GET", url) as stream_res:
                    content_type = stream_res.headers.get("content-type", "").lower()
                    content_length = stream_res.headers.get("content-length", "Unknown")

            if "text/html" not in content_type and content_type != "":
                filename = os.path.basename(unquote(urlparse(url).path)) or "downloaded_file"
                return {
                    "mode": "direct",
                    "filename": filename,
                    "content_type": content_type,
                    "size_bytes": content_length,
                    "direct_url": url
                }

            # 3. yt-dlp Extractor
            try:
                ydl_opts = {"quiet": True, "no_warnings": True, "skip_download": True, "format": "best"}
                if PROXY_URL:
                    ydl_opts["proxy"] = PROXY_URL
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(url, download=False)
                    if info and info.get("url"):
                        ext = info.get("ext", "mp4")
                        title = re.sub(r'[^\w\s-]', '', info.get("title", "media_file")).strip() or "media_file"
                        return {
                            "mode": "media",
                            "filename": f"{title}.{ext}",
                            "content_type": f"video/{ext}" if ext == "mp4" else f"audio/{ext}",
                            "size_bytes": info.get("filesize") or "Stream",
                            "direct_url": info["url"]
                        }
            except Exception:
                pass

            # 4. Headless Playwright Browser Fallback (JavaScript / Dynamic Sites)
            pw_result = await extract_media_with_playwright(url)
            if pw_result:
                return pw_result

            raise HTTPException(status_code=404, detail="Is page par koi downloadable media stream nahi mila.")

        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Inspection error: {str(e)}")

@app.get("/api/download")
async def stream_download(url: str, filename: str = "download_file"):
    if not is_safe_url(url):
        raise HTTPException(status_code=400, detail="Invalid or restricted URL.")

    client_kwargs = {"follow_redirects": True, "timeout": 60.0, "headers": get_headers(True)}
    if PROXY_URL:
        client_kwargs["proxies"] = PROXY_URL

    base_name = os.path.splitext(os.path.basename(filename))[0] or "download_file"
    orig_ext = os.path.splitext(os.path.basename(filename))[1] or ""

    # Convert .m4a (Opus) streams to universal 320kbps MP3 via FFmpeg
    if ".m4a" in url.lower():
        tmp_in = tempfile.NamedTemporaryFile(delete=False, suffix=".m4a").name
        tmp_out = tempfile.NamedTemporaryFile(delete=False, suffix=".mp3").name
        try:
            async with httpx.AsyncClient(**client_kwargs) as client:
                r = await client.get(url)
                if r.status_code >= 400 or len(r.content) < 5000:
                    cleanup_files(tmp_in, tmp_out)
                    raise HTTPException(
                        status_code=400,
                        detail="Source server ne audio reject kiya. Render Environment mein valid SESSION_COOKIE ya PROXY_URL check karein."
                    )
                with open(tmp_in, "wb") as f:
                    f.write(r.content)

            conv = subprocess.run(
                ["ffmpeg", "-y", "-i", tmp_in, "-vn", "-c:a", "libmp3lame", "-b:a", "320k", tmp_out],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
            if conv.returncode == 0 and os.path.exists(tmp_out) and os.path.getsize(tmp_out) > 5000:
                return FileResponse(
                    path=tmp_out,
                    media_type="audio/mpeg",
                    filename=f"{base_name}.mp3",
                    background=BackgroundTask(cleanup_files, tmp_in, tmp_out)
                )
            else:
                cleanup_files(tmp_out)
                return FileResponse(
                    path=tmp_in,
                    media_type="audio/ogg",
                    filename=f"{base_name}.ogg",
                    background=BackgroundTask(cleanup_files, tmp_in)
                )
        except HTTPException:
            raise
        except Exception as e:
            cleanup_files(tmp_in, tmp_out)
            raise HTTPException(status_code=500, detail=f"Audio processing error: {str(e)}")

    # Direct streaming for all other files
    safe_name = f"{base_name}{orig_ext}" if orig_ext else base_name
    client = httpx.AsyncClient(**client_kwargs)
    try:
        req = client.build_request("GET", url)
        r = await client.send(req, stream=True)
        if r.status_code >= 400:
            await r.aclose()
            await client.aclose()
            raise HTTPException(status_code=400, detail=f"Download failed (HTTP {r.status_code}).")
    except HTTPException:
        raise
    except Exception as e:
        await client.aclose()
        raise HTTPException(status_code=400, detail=f"Stream error: {str(e)}")

    content_type = r.headers.get("content-type", "application/octet-stream")

    async def iterfile():
        try:
            async for chunk in r.aiter_bytes(chunk_size=65536):
                yield chunk
        finally:
            await r.aclose()
            await client.aclose()

    return StreamingResponse(
        iterfile(),
        media_type=content_type,
        headers={"Content-Disposition": f'attachment; filename="{safe_name}"'}
    )
