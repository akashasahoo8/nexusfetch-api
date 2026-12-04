from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
import httpx
import yt_dlp
from bs4 import BeautifulSoup
from urllib.parse import urlparse, unquote, urljoin
import ipaddress
import socket
import os
import re

app = FastAPI(title="NexusFetch AI Pro Engine")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

PROXY_URL = os.getenv("PROXY_URL", "").strip() or None

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

def is_safe_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return False
        ip = socket.gethostbyname(parsed.hostname)
        ip_obj = ipaddress.ip_address(ip)
        if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_reserved:
            return False
        return True
    except Exception:
        return False

@app.get("/")
def health_check():
    return {
        "status": "online",
        "proxy_active": bool(PROXY_URL),
        "service": "NexusFetch AI + Suno CloudFront Engine"
    }

@app.get("/api/inspect")
async def inspect_url(url: str):
    if not is_safe_url(url):
        raise HTTPException(status_code=400, detail="Invalid or restricted URL.")

    client_kwargs = {"follow_redirects": True, "timeout": 20.0, "headers": HEADERS}
    if PROXY_URL:
        client_kwargs["proxies"] = PROXY_URL

    async with httpx.AsyncClient(**client_kwargs) as client:
        try:
            # 1. SPECIAL HANDLER: Suno.com Links (Extracts CloudFront M4A / CDN MP3 + Song Title)
            if "suno.com" in urlparse(url).netloc.lower():
                res = await client.get(url)
                final_url = str(res.url)
                html_text = res.text
                soup = BeautifulSoup(html_text, "html.parser")

                og_title = soup.find("meta", property="og:title")
                raw_title = og_title["content"] if og_title and og_title.get("content") else "Suno_Song"
                clean_title = re.sub(r'[^\w\s-]', '', raw_title).strip().replace(" ", "_") or "Suno_Song"

                # Extract direct CloudFront .m4a or .mp3 audio URL embedded in Suno page
                media_match = re.search(
                    r'https://[a-zA-Z0-9.-]+\.(?:cloudfront\.net|suno\.ai)/[^"\\\s]+\.(?:m4a|mp3)',
                    html_text
                )
                if media_match:
                    audio_url = media_match.group(0)
                    ext = "m4a" if audio_url.endswith(".m4a") else "mp3"
                    return {
                        "mode": "suno_audio",
                        "filename": f"{clean_title}.{ext}",
                        "content_type": "audio/mp4" if ext == "m4a" else "audio/mpeg",
                        "size_bytes": "Auto-Stream",
                        "direct_url": audio_url
                    }

                # Fallback UUID extraction for Suno
                uuid_match = re.search(
                    r'([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})',
                    final_url + " " + html_text
                )
                if uuid_match:
                    song_id = uuid_match.group(1)
                    return {
                        "mode": "suno_cdn",
                        "filename": f"{clean_title}.m4a",
                        "content_type": "audio/mp4",
                        "size_bytes": "Auto-Stream",
                        "direct_url": f"https://d2lwuy8qc234o3.cloudfront.net/1/clip/{song_id}.m4a"
                    }

            # 2. Direct File Check (.mp3, .m4a, .mp4, .pdf, .apk, .zip, images)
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

            # 3. Media Extraction Fallback via yt-dlp
            try:
                ydl_opts = {
                    "quiet": True,
                    "no_warnings": True,
                    "skip_download": True,
                    "format": "best",
                    "http_headers": HEADERS,
                }
                if PROXY_URL:
                    ydl_opts["proxy"] = PROXY_URL

                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(url, download=False)
                    if info:
                        media_url = info.get("url")
                        if not media_url and info.get("formats"):
                            for f in reversed(info["formats"]):
                                if f.get("url") and f.get("acodec") != "none":
                                    media_url = f["url"]
                                    break
                        if media_url:
                            ext = info.get("ext", "mp4")
                            title = re.sub(r'[^\w\s-]', '', info.get("title", "media_file")).strip() or "media_file"
                            return {
                                "mode": "media",
                                "filename": f"{title}.{ext}",
                                "content_type": f"video/{ext}" if ext == "mp4" else f"audio/{ext}",
                                "size_bytes": info.get("filesize") or info.get("filesize_approx") or "Stream",
                                "direct_url": media_url
                            }
            except Exception:
                pass

            # 4. Webpage Deep Scan (Audio, Video, OG Meta)
            page_res = await client.get(url)
            soup = BeautifulSoup(page_res.text, "html.parser")

            for meta_prop in ["og:audio", "og:video", "og:video:url", "og:image"]:
                meta = soup.find("meta", property=meta_prop)
                if meta and meta.get("content"):
                    asset_url = urljoin(url, meta["content"])
                    filename = os.path.basename(unquote(urlparse(asset_url).path)) or "extracted_file"
                    return {
                        "mode": "meta_asset",
                        "filename": filename,
                        "content_type": "application/octet-stream",
                        "size_bytes": "Unknown",
                        "direct_url": asset_url
                    }

            raise HTTPException(status_code=404, detail="Is link par koi downloadable audio ya file nahi mili.")

        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Inspection error: {str(e)}")

@app.get("/api/download")
async def stream_download(url: str, filename: str = "download_file"):
    if not is_safe_url(url):
        raise HTTPException(status_code=400, detail="Invalid or restricted URL.")

    client_kwargs = {"follow_redirects": True, "timeout": 60.0, "headers": HEADERS}
    if PROXY_URL:
        client_kwargs["proxies"] = PROXY_URL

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
    safe_name = os.path.basename(filename) or "download_file"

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
