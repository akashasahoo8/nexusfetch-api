from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, FileResponse
from starlette.background import BackgroundTask
import httpx
import yt_dlp
from bs4 import BeautifulSoup
from urllib.parse import urlparse, unquote
import ipaddress
import socket
import os
import re
import subprocess
import tempfile

app = FastAPI(title="NexusFetch AI Verified Audio Engine")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

PROXY_URL = os.getenv("PROXY_URL", "").strip() or None
SESSION_COOKIE = os.getenv("SESSION_COOKIE", "").strip() or None

async def get_fresh_suno_jwt(client: httpx.AsyncClient) -> str | None:
    if not SESSION_COOKIE:
        return None
    if "__client=" in SESSION_COOKIE:
        client_token = SESSION_COOKIE.split("__client=")[1].split(";")[0].strip()
        try:
            r = await client.get(
                "https://auth.suno.com/v1/client?_clerk_js_version=5.35.0",
                headers={"Cookie": f"__client={client_token}", "Origin": "https://suno.com"}
            )
            if r.status_code == 200:
                data = r.json()
                sessions = data.get("response", {}).get("sessions", [])
                if sessions and sessions[0].get("last_active_token", {}).get("jwt"):
                    return sessions[0]["last_active_token"]["jwt"]
        except Exception:
            pass
    if "__session=" in SESSION_COOKIE:
        return SESSION_COOKIE.split("__session=")[1].split(";")[0].strip()
    if SESSION_COOKIE.startswith("eyJ"):
        return SESSION_COOKIE
    return None

def base_headers() -> dict:
    return {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Accept": "*/*",
        "Referer": "https://suno.com/",
        "Origin": "https://suno.com",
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

def cleanup_files(*paths):
    for p in paths:
        try:
            if p and os.path.exists(p):
                os.remove(p)
        except Exception:
            pass

@app.get("/")
def health_check():
    return {
        "status": "online",
        "client_cookie_set": bool(SESSION_COOKIE and "__client=" in SESSION_COOKIE),
        "session_cookie_set": bool(SESSION_COOKIE),
        "service": "NexusFetch AI Verified MP3 Engine"
    }

@app.get("/api/inspect")
async def inspect_url(url: str):
    if not is_safe_url(url):
        raise HTTPException(status_code=400, detail="Invalid URL.")

    client_kwargs = {"follow_redirects": True, "timeout": 25.0, "headers": base_headers()}
    if PROXY_URL:
        client_kwargs["proxies"] = PROXY_URL

    async with httpx.AsyncClient(**client_kwargs) as client:
        try:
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
                if not uuid_match:
                    raise HTTPException(status_code=404, detail="Suno song ID nahi mili.")

                song_id = uuid_match.group(1)
                jwt = await get_fresh_suno_jwt(client)
                auth_headers = base_headers()
                if jwt:
                    auth_headers["Authorization"] = f"Bearer {jwt}"

                # 1. Try Suno Studio API
                api_res = await client.get(
                    f"https://studio-api.prod.suno.com/api/clip/{song_id}",
                    headers=auth_headers
                )
                if api_res.status_code == 200:
                    clip = api_res.json()
                    audio_url = clip.get("audio_url")
                    if (not audio_url or "forbidden" in audio_url) and clip.get("media_urls"):
                        audio_url = clip["media_urls"][0].get("url")
                    if audio_url and "forbidden" not in audio_url:
                        return {
                            "mode": "suno_audio",
                            "filename": f"{clean_title}.mp3",
                            "content_type": "audio/mpeg",
                            "size_bytes": "Verified Suno Audio",
                            "direct_url": audio_url
                        }

                # 2. Fallback: Direct CDN / Audiopipe URLs
                for candidate in [
                    f"https://cdn1.suno.ai/{song_id}.mp3",
                    f"https://audiopipe.suno.ai/?item_id={song_id}"
                ]:
                    try:
                        chk = await client.head(candidate, headers=auth_headers)
                        if chk.status_code == 200:
                            return {
                                "mode": "suno_audio",
                                "filename": f"{clean_title}.mp3",
                                "content_type": "audio/mpeg",
                                "size_bytes": "Suno CDN Stream",
                                "direct_url": candidate
                            }
                    except Exception:
                        pass

                raise HTTPException(
                    status_code=401,
                    detail="Suno session expired ya missing hai. Chrome DevTools -> Application -> Cookies -> https://auth.suno.com se '__client' copy karke Render ke SESSION_COOKIE mein '__client=...' save karein."
                )

            # Direct File Check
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

            # yt-dlp Fallback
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

            raise HTTPException(status_code=404, detail="Is page par koi downloadable file nahi mili.")

        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(status_code=400, detail=f"Inspection error: {str(e)}")

@app.get("/api/download")
async def stream_download(url: str, filename: str = "download_file"):
    if not is_safe_url(url):
        raise HTTPException(status_code=400, detail="Invalid URL.")

    client_kwargs = {"follow_redirects": True, "timeout": 60.0, "headers": base_headers()}
    if PROXY_URL:
        client_kwargs["proxies"] = PROXY_URL

    base_name = os.path.splitext(os.path.basename(filename))[0] or "download_file"
    orig_ext = os.path.splitext(os.path.basename(filename))[1] or ""

    # Verified Audio Download & FFmpeg Normalization for Suno / Audio streams
    is_audio_target = any(k in url.lower() for k in ["suno.ai", "cloudfront.net", ".m4a", ".mp3"]) or orig_ext.lower() == ".mp3"
    if is_audio_target:
        tmp_in = tempfile.NamedTemporaryFile(delete=False, suffix=".input").name
        tmp_out = tempfile.NamedTemporaryFile(delete=False, suffix=".mp3").name
        try:
            async with httpx.AsyncClient(**client_kwargs) as client:
                dl_headers = base_headers()
                if "suno" in url.lower():
                    jwt = await get_fresh_suno_jwt(client)
                    if jwt:
                        dl_headers["Authorization"] = f"Bearer {jwt}"

                r = await client.get(url, headers=dl_headers)
                # Block empty / XML error / HTML responses before saving
                if r.status_code >= 400 or len(r.content) < 20000 or r.content.lstrip()[:5] in (b"<?xml", b"<html", b"<!DOC"):
                    cleanup_files(tmp_in, tmp_out)
                    raise HTTPException(
                        status_code=400,
                        detail=f"Audio stream khali ya locked hai (Size: {len(r.content)} bytes, HTTP {r.status_code}). Render mein valid '__client' cookie check karein."
                    )
                with open(tmp_in, "wb") as f:
                    f.write(r.content)

            # Re-encode with FFmpeg into universal 320kbps MP3 so Android always plays it
            conv = subprocess.run(
                ["ffmpeg", "-y", "-i", tmp_in, "-vn", "-c:a", "libmp3lame", "-b:a", "320k", tmp_out],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
            if conv.returncode == 0 and os.path.exists(tmp_out) and os.path.getsize(tmp_out) > 20000:
                return FileResponse(
                    path=tmp_out,
                    media_type="audio/mpeg",
                    filename=f"{base_name}.mp3",
                    background=BackgroundTask(cleanup_files, tmp_in, tmp_out)
                )
            else:
                cleanup_files(tmp_in, tmp_out)
                raise HTTPException(
                    status_code=422,
                    detail="Downloaded data valid audio nahi tha (FFmpeg decode failed). Suno '__client' cookie refresh karein."
                )
        except HTTPException:
            raise
        except Exception as e:
            cleanup_files(tmp_in, tmp_out)
            raise HTTPException(status_code=500, detail=f"Audio processing error: {str(e)}")

    # Standard streaming for non-audio files (.mp4, .pdf, .apk, .zip, images)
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
