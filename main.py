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

app = FastAPI(title="NexusFetch AI Backend")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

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

    async with httpx.AsyncClient(follow_redirects=True, timeout=12.0) as client:
        try:
            head_res = await client.head(url)
            content_type = head_res.headers.get("content-type", "").lower()
            content_length = head_res.headers.get("content-length", "Unknown")

            if "text/html" not in content_type and content_type != "":
                filename = os.path.basename(unquote(urlparse(url).path)) or "downloaded_file"
                return {
                    "mode": "direct",
                    "filename": filename,
                    "content_type": content_type,
                    "size_bytes": content_length,
                    "direct_url": url
                }

            try:
                ydl_opts = {"quiet": True, "no_warnings": True, "skip_download": True}
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(url, download=False)
                    if info and info.get("url"):
                        ext = info.get("ext", "mp4")
                        title = info.get("title", "media_file").replace("/", "_")
                        return {
                            "mode": "media",
                            "filename": f"{title}.{ext}",
                            "content_type": f"video/{ext}" if ext == "mp4" else f"audio/{ext}",
                            "size_bytes": info.get("filesize") or info.get("filesize_approx") or "Stream",
                            "direct_url": info["url"]
                        }
            except Exception:
                pass

            page_res = await client.get(url)
            soup = BeautifulSoup(page_res.text, "html.parser")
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
            raise HTTPException(status_code=400, detail=f"Inspection failed: {str(e)}")

@app.get("/api/download")
async def stream_download(url: str, filename: str = "download_file"):
    if not is_safe_url(url):
        raise HTTPException(status_code=400, detail="Invalid or restricted URL.")

    client = httpx.AsyncClient(follow_redirects=True, timeout=60.0)
    req = client.build_request("GET", url)
    r = await client.send(req, stream=True)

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
