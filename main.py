from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, FileResponse
from starlette.background import BackgroundTask
import httpx
import yt_dlp
from bs4 import BeautifulSoup
from urllib.parse import urlparse, unquote, urljoin
import ipaddress
import socket
import os
import re
import subprocess
import tempfile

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
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://suno.com/",
    "Origin": "https://suno.com"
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

def cleanup_files(*paths):
    for p in paths:
        try:
            if p and os.path.exists(p):
                os.remove(p)
        except Exception:
            pass

@app.get("/")
def health_check():
    return {"status": "online", "service": "NexusFetch AI + Suno V6 Audio Engine"}

@app.get("/api/inspect")
async def inspect_url(url: str):
    if not is_safe_url(url):
        raise HTTPException(status_code=400, detail="Invalid or restricted URL.")

    client_kwargs = {"follow_redirects": True, "timeout": 20.0, "headers": HEADERS}
    if PROXY_URL:
        client_kwargs["proxies"] = PROXY_URL

    async with httpx.AsyncClient(**client_kwargs) as client:
        try:
            # 1. Suno.com Links (Supports both V6 CloudFront M4A & Legacy CDN MP3)
            if "suno.com" in urlparse(url).netloc.lower():
                res = await client.get(url)
                final_url = str(res.url)
                html_text = res.text
                soup = BeautifulSoup(html_text, "html.parser")

                og_title = soup.find("meta", property="og:title")
                raw_title = og_title["content"] if og_title and og_title.get("content") else "Suno_Song"
                clean_title = re.sub(r'[^\w\s-]', '', raw_title).strip().replace(" ", "_") or "Suno_Song"

                # Check 1: Extract CloudFront .m4a or .mp3 URL directly from page source
                media_match = re.search(
                    r'https://[a-zA-Z0-9.-]+\.(?:cloudfront\.net|suno\.ai)/[^"\\\s]+\.(?:m4a|mp3)',
                    html_text
                )
                if media_match:
                    found_url = media_match.group(0)
                    return {
                        "mode": "suno_audio",
                        "filename": f"{clean_title}.mp3",
                        "content_type": "audio/mpeg",
                        "size_bytes": "Suno Audio Stream",
                        "direct_url": found_url
                    }

                # Check 2: UUID fallback
                uuid_match = re.search(
                    r'([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})',
                    final_url + " " + html_text
                )
                if uuid_match:
                    song_id = uuid_match.group(1)
                    return {
                        "mode": "suno_audio",
                        "filename": f"{clean_title}.mp3",
                        "content_type": "audio/mpeg",
                        "size_bytes": "Suno Audio Stream",
                        "direct_url": f"https://cdn1.suno.ai/{song_id}.mp3"
                    }

                raise HTTPException(status_code=404, detail="Suno song link se audio URL nahi mil paya.")

            # 2. Direct File Check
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

            # 3. yt-dlp Fallback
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

            raise HTTPException(status_code=404, detail="Is link par koi downloadable file nahi mili.")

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

    safe_name = os.path.basename(filename) or "download_file"

    # Special handling for Suno .m4a -> try FFmpeg MP3 conversion, fallback to raw M4A if Opus codec
    if ".m4a" in url.lower():
        tmp_in = tempfile.NamedTemporaryFile(delete=False, suffix=".m4a").name
        tmp_out = tempfile.NamedTemporaryFile(delete=False, suffix=".mp3").name
        try:
            async with httpx.AsyncClient(**client_kwargs) as client:
                r = await client.get(url)
                if r.status_code >= 400:
                    cleanup_files(tmp_in, tmp_out)
                    raise HTTPException(status_code=400, detail=f"Suno server ne audio block kiya (HTTP {r.status_code}).")
                with open(tmp_in, "wb") as f:
                    f.write(r.content)

            # Try converting to standard MP3
            conv = subprocess.run(
                ["ffmpeg", "-y", "-i", tmp_in, "-vn", "-c:a", "libmp3lame", "-b:a", "320k", tmp_out],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
            if conv.returncode == 0 and os.path.exists(tmp_out) and os.path.getsize(tmp_out) > 1024:
                return FileResponse(
                    path=tmp_out,
                    media_type="audio/mpeg",
                    filename=safe_name,
                    background=BackgroundTask(cleanup_files, tmp_in, tmp_out)
                )
            else:
                # Fallback: send original valid M4A audio instead of crashing
                m4a_name = safe_name.rsplit(".", 1)[0] + ".m4a"
                cleanup_files(tmp_out)
                return FileResponse(
                    path=tmp_in,
                    media_type="audio/mp4",
                    filename=m4a_name,
                    background=BackgroundTask(cleanup_files, tmp_in)
                )
        except HTTPException:
            raise
        except Exception as e:
            cleanup_files(tmp_in, tmp_out)
            raise HTTPException(status_code=500, detail=f"Audio processing error: {str(e)}")

    # Standard streaming for all other files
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
