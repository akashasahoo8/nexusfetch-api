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
import traceback

app = FastAPI(title="NexusFetch AI Backend")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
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
    return {"status": "online", "service": "NexusFetch AI Engine"}

@app.get("/api/inspect")
async def inspect_url(url: str):
    if not is_safe_url(url):
        raise HTTPException(status_code=400, detail="Invalid or restricted URL.")

    async with httpx.AsyncClient(follow_redirects=True, timeout=15.0, headers=HEADERS) as client:
        try:
            # Step 1: Try HEAD request, fallback to streaming GET if HEAD is blocked (403/405)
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

            # Case 1: Direct file (MP3, MP4, PDF, APK, ZIP, Image)
            if "text/html" not in content_type and content_type != "":
                filename = os.path.basename(unquote(urlparse(url).path)) or "downloaded_file"
                return {
                    "mode": "direct",
                    "filename": filename,
                    "content_type": content_type,
                    "size_bytes": content_length,
                    "direct_url": url
                }

            # Case 2: Public Media extraction via yt-dlp
            try:
                ydl_opts = {
                    "quiet": True,
                    "no_warnings": True,
                    "skip_download": True,
                    "format": "best"
                }
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(url, download=False)
                    if info:
                        media_url = info.get("url")
                        if not media_url and info.get("formats"):
                            # Pick best progressive format with direct URL
                            for f in reversed(info["formats"]):
                                if f.get("url") and f.get("acodec") != "none":
                                    media_url = f["url"]
                                    break
                        if media_url:
                            ext = info.get("ext", "mp4")
                            title = "".join(c for c in info.get("title", "media_file") if c.isalnum() or c in " -_").strip() or "media_file"
                            return {
                                "mode": "media",
                                "filename": f"{title}.{ext}",
                                "content_type": f"video/{ext}" if ext == "mp4" else f"audio/{ext}",
                                "size_bytes": info.get("filesize") or info.get("filesize_approx") or "Stream",
                                "direct_url": media_url
                            }
            except Exception as ydl_err:
                print("yt-dlp skip:", str(ydl_err))

            # Case 3: Webpage HTML asset extraction (OG image / audio / video tags)
            page_res = await client.get(url)
            soup = BeautifulSoup(page_res.text, "html.parser")

            for tag_name, attr in [("audio", "src"), ("video", "src"), ("source", "src")]:
                tag = soup.find(tag_name)
                if tag and tag.get(attr):
                    asset_url = urljoin(url, tag[attr])
                    filename = os.path.basename(unquote(urlparse(asset_url).path)) or f"extracted_{tag_name}.mp4"
                    return {
                        "mode": "webpage_asset",
                        "filename": filename,
                        "content_type": "application/octet-stream",
                        "size_bytes": "Unknown",
                        "direct_url": asset_url
                    }

            og_image = soup.find("meta", property="og:image")
            if og_image and og_image.get("content"):
                asset_url = urljoin(url, og_image["content"])
                filename = os.path.basename(unquote(urlparse(asset_url).path)) or "webpage_cover.jpg"
                return {
                    "mode": "webpage_asset",
                    "filename": filename,
                    "content_type": "image/jpeg",
                    "size_bytes": "Unknown",
                    "direct_url": asset_url
                }

            raise HTTPException(status_code=404, detail="No publicly downloadable file found on this page.")

        except HTTPException:
            raise
        except Exception as e:
            traceback.print_exc()
            raise HTTPException(status_code=400, detail=f"Inspection error: {str(e)}")

@app.get("/api/download")
async def stream_download(url: str, filename: str = "download_file"):
    if not is_safe_url(url):
        raise HTTPException(status_code=400, detail="Invalid or restricted URL.")

    client = httpx.AsyncClient(follow_redirects=True, timeout=60.0, headers=HEADERS)
    try:
        req = client.build_request("GET", url)
        r = await client.send(req, stream=True)
        if r.status_code >= 400:
            await r.aclose()
            await client.aclose()
            raise HTTPException(status_code=400, detail=f"Source server refused download (HTTP {r.status_code}).")
    except HTTPException:
        raise
    except Exception as e:
        await client.aclose()
        raise HTTPException(status_code=400, detail=f"Stream connection failed: {str(e)}")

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
