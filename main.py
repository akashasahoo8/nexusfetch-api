# /api/inspect ke andar Suno section ko isse replace karein:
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

    # Extract JWT token from SESSION_COOKIE if present
    auth_headers = get_headers(True)
    if SESSION_COOKIE and "__session=" in SESSION_COOKIE:
        jwt_token = SESSION_COOKIE.split("__session=")[1].split(";")[0].strip()
        auth_headers["Authorization"] = f"Bearer {jwt_token}"

    # Call Suno Studio API with Bearer token to get the unlocked signed audio URL
    api_res = await client.get(
        f"https://studio-api.prod.suno.com/api/clip/{song_id}",
        headers=auth_headers
    )
    if api_res.status_code == 200:
        clip_data = api_res.json()
        audio_url = clip_data.get("audio_url")
        if (not audio_url or "forbidden" in audio_url) and clip_data.get("media_urls"):
            audio_url = clip_data["media_urls"][0].get("url")
        if audio_url and "forbidden" not in audio_url:
            return {
                "mode": "suno_unlocked",
                "filename": f"{clean_title}.mp3",
                "content_type": "audio/mpeg",
                "size_bytes": "Unlocked Audio",
                "direct_url": audio_url
            }

    raise HTTPException(
        status_code=401,
        detail="Suno ne audio lock rakha hai. Chrome DevTools -> Application -> Cookies se '__session=eyJ...' copy karke Render ke SESSION_COOKIE mein update karein."
    )
