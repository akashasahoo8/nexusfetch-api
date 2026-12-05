from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
import httpx
import yt_dlp
from bs4 import BeautifulSoup
from urllib.parse import urlparse, unquote
import ipaddress
import socket
import os
import re

app = FastAPI(title="NexusFetch AI Zero-Cookie Engine")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 13; Mobile) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36",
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
        return not (ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_reserved)
    except Exception:
        return False

@app.get("/")
def health_check():
    return {"status": "online", "mode": "zero-cookie-permanent"}

@app.get("/api/inspect")
async def inspect_url(url: str):
    if not is_safe_url(url):
        raise HTTPException(status_code=400, detail="Invalid URL.")

    async with httpx.AsyncClient(follow_redirects=True, timeout=20.0, headers=HEADERS) as client:
        try:
            # 1. Suno Public Share Page Extractor (No Cookie Needed)
            if "suno.com" in urlparse(url).netloc.lower():
                res = await client.get(url)
                final_url = str(res.url)
                html_text = res.text
                soup = BeautifulSoup(html_text, "html.parser")

                og_title = soup.find("meta", property="og:title")
                raw_title = og_title["content"] if og_title and og_title.get("content") else "Suno_Song"
                clean_title = re.sub(r'[^\w\s-]', '', raw_title).strip().replace(" ", "_") or "Suno_Song"

                # Check og:audio meta tag first
                og_audio = soup.find("meta", property="og:audio")
                if og_audio and og_audio.get("content"):
                    audio_url = og_audio["content"]
                    ext = "m4a" if ".m4a" in audio_url else "mp3"
                    return {
                        "mode": "suno_direct",
                        "filename": f"{clean_title}.{ext}",
                        "content_type": "audio/mp4" if ext == "m4a" else "audio/mpeg",
                        "size_bytes": "Suno Public Stream",
                        "direct_url": audio_url
                    }

                # Scan page payload for CloudFront / Suno CDN audio URL
                media_match = re.search(
                    r'https://[a-zA-Z0-9.-]+\.(?:cloudfront\.net|suno\.ai)/[^"\\\s]+\.(?:mp3|m4a)',
                    html_text
                )
                if media_match:
                    audio_url = media_match.group(0)
                    ext = "m4a" if ".m4a" in audio_url else "mp3"
                    return {
                        "mode": "suno_direct",
                        "filename": f"{clean_title}.{ext}",
                        "content_type": "audio/mp4" if ext == "m4a" else "audio/mpeg",
                        "size_bytes": "Suno CDN Stream",
                        "direct_url": audio_url
                    }

                # Fallback to standard Suno CDN MP3 via Song UUID
                uuid_match = re.search(
                    r'([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})',
                    final_url + " " + html_text
                )
                if uuid_match:
                    song_id = uuid_match.group(1)
                    return {
                        "mode": "suno_direct",
                        "filename": f"{clean_title}.mp3",
                        "content_type": "audio/mpeg",
                        "size_bytes": "Suno CDN MP3",
                        "direct_url": f"https://cdn1.suno.ai/{song_id}.mp3"
                    }

                raise HTTPException(status_code=404, detail="Is Suno link par public audio nahi mila.")

            # 2. Direct File Links (.mp3, .mp4, .pdf, .apk, .zip, images)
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

            # 3. Public Media via yt-dlp
            try:
                ydl_opts = {"quiet": True, "no_warnings": True, "skip_download": True, "format": "best"}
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
            raise HTTPException(status_code=400, detail=f"Error: {str(e)}")

@app.get("/api/download")
async def stream_download(url: str, filename: str = "download_file"):
    if not is_safe_url(url):
        raise HTTPException(status_code=400, detail="Invalid URL.")

    safe_name = os.path.basename(filename) or "download_file"
    client = httpx.AsyncClient(follow_redirects=True, timeout=60.0, headers=HEADERS)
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
    if "text/html" in content_type.lower():
        await r.aclose()
        await client.aclose()
        raise HTTPException(status_code=403, detail="Source server ne cloud IP ko block kiya. Direct CDN link use karein.")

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
