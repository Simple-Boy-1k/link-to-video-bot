import os
import re
import sys
import time
import html
import subprocess
from urllib.parse import urljoin, urlparse
import requests
import yt_dlp
from bs4 import BeautifulSoup

os.environ["PLAYWRIGHT_BROWSERS_PATH"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".pw-browsers")

try:
    from curl_cffi import requests as cffi_requests
except Exception:
    cffi_requests = None

try:
    from playwright.sync_api import sync_playwright
except Exception:
    sync_playwright = None

DOWNLOAD_DIR = "downloads"
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

MOBILE_UA = "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36"
DESKTOP_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"

def find_media_in_text(raw: str) -> str:
    cleaned = html.unescape(raw).replace("\\/", "/").replace("\\u0026", "&").replace("\\u003d", "=")
    patterns = [
        r'"contentUrl"\s*:\s*"(https?://[^"]+)"',
        r'"(?:video_url|videoUrl|playbackUrl|playUrl|akamaiUrl|streamUrl|mp4Url|hlsUrl)"\s*:\s*"(https?://[^"]+)"',
        r'"playable_url(?:_quality_hd)?"\s*:\s*"(https?://[^"]+)"',
        r'"url"\s*:\s*"(https?://[^"]+\.(?:mp4|m3u8)[^"]*)"',
        r'(https?://[^\s"\'<>\\]+\.(?:mp4|m3u8)(?:\?[^\s"\'<>\\]*)?)',
    ]
    for pat in patterns:
        for m in re.findall(pat, cleaned):
            low = m.lower()
            if not any(x in low for x in (".js", ".css", ".png", ".jpg", ".jpeg", ".svg", ".gif", "doubleclick", "analytics")):
                return m
    return ""

def fetch_html(url: str, ua: str):
    headers = {"User-Agent": ua, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", "Accept-Language": "en-US,en;q=0.9"}
    if cffi_requests:
        try:
            r = cffi_requests.get(url, headers=headers, impersonate="chrome", timeout=20, allow_redirects=True)
            return r.url, r.headers.get("Content-Type", ""), r.text
        except Exception:
            pass
    r = requests.get(url, headers=headers, timeout=20, allow_redirects=True)
    return r.url, r.headers.get("Content-Type", ""), r.text

def extract_from_html(base_url: str, raw: str) -> str:
    soup = BeautifulSoup(raw, "html.parser")
    for prop in ["og:video", "og:video:secure_url", "og:video:url", "twitter:player:stream"]:
        tag = soup.find("meta", property=prop) or soup.find("meta", attrs={"name": prop})
        if tag and tag.get("content"):
            val = html.unescape(tag["content"]).strip()
            if val.startswith("http"):
                return urljoin(base_url, val)
    for tag in soup.find_all(["video", "source"]):
        src = tag.get("src") or tag.get("data-src")
        if src and not src.startswith("blob:"):
            return urljoin(base_url, html.unescape(src).strip())
    return find_media_in_text(raw)

def sniff_with_chromium(page_url: str):
    if not sync_playwright:
        return "", {}
    captured = []
    cookie_str = ""
    with sync_playwright() as p:
        if not os.path.exists(p.chromium.executable_path):
            subprocess.run([sys.executable, "-m", "playwright", "install", "chromium", "--only-shell"], check=True)
        browser = p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--mute-audio", "--autoplay-policy=no-user-gesture-required"],
        )
        try:
            ctx = browser.new_context(user_agent=MOBILE_UA, viewport={"width": 412, "height": 915})
            page = ctx.new_page()

            def on_req(req):
                u = req.url
                if re.search(r"\.(?:mp4|m3u8|mpd)(?:\?|$)|videoplayback|mime=video", u, re.I):
                    if not any(x in u.lower() for x in (".js", ".css", ".png", ".jpg", "analytics")):
                        captured.append((u, dict(req.headers)))

            def on_res(res):
                try:
                    ct = res.headers.get("content-type", "").lower()
                    if any(k in ct for k in ("video/", "mpegurl", "dash+xml")):
                        captured.append((res.url, dict(res.request.headers)))
                    elif "json" in ct or "text/plain" in ct:
                        body = res.text()
                        if len(body) < 600000:
                            found = find_media_in_text(body)
                            if found:
                                captured.append((found, dict(res.request.headers)))
                except Exception:
                    pass

            page.on("request", on_req)
            page.on("response", on_res)
            page.goto(page_url, wait_until="domcontentloaded", timeout=30000)

            for step in range(10):
                if captured:
                    break
                if step in (2, 5):
                    try:
                        page.mouse.click(206, 380)
                    except Exception:
                        pass
                page.wait_for_timeout(1000)
                try:
                    dom_urls = page.evaluate("""() => {
                        const out = [];
                        document.querySelectorAll('video, source').forEach(v => {
                            const s = v.currentSrc || v.src || v.getAttribute('data-src') || '';
                            if (s.startsWith('http')) out.push(s);
                        });
                        performance.getEntriesByType('resource').forEach(r => {
                            if (/\\.(mp4|m3u8)(\\?|$)/i.test(r.name)) out.push(r.name);
                        });
                        return out;
                    }""")
                    if dom_urls:
                        captured.append((dom_urls[0], {"user-agent": MOBILE_UA, "referer": page.url}))
                        break
                except Exception:
                    pass

            cookies = ctx.cookies()
            if cookies:
                cookie_str = "; ".join(f"{c['name']}={c['value']}" for c in cookies)
        finally:
            browser.close()

    if captured:
        best_url, req_hdrs = captured[0]
        for u, h in captured:
            if ".mp4" in u.lower() or ".m3u8" in u.lower():
                best_url, req_hdrs = u, h
                break
        hdrs = {
            "User-Agent": req_hdrs.get("user-agent", MOBILE_UA),
            "Referer": req_hdrs.get("referer", page_url),
        }
        if cookie_str:
            hdrs["Cookie"] = cookie_str
        return best_url, hdrs
    return "", {}

def get_cookie_file():
    raw = os.environ.get("COOKIES_TXT", "").strip()
    if not raw:
        return None
    cpath = "/tmp/cookies.txt"
    with open(cpath, "w", encoding="utf-8") as f:
        f.write(raw)
    return cpath

def try_cobalt_fallback(url: str) -> str:
    apis = ["https://api.cobalt.tools/", "https://cobalt-api.kwiatekmiki.com/"]
    headers = {"Accept": "application/json", "Content-Type": "application/json", "User-Agent": DESKTOP_UA}
    for api in apis:
        try:
            r = requests.post(api, json={"url": url, "videoQuality": "720"}, headers=headers, timeout=12)
            if r.ok:
                data = r.json()
                if data.get("url"):
                    return data["url"]
        except Exception:
            continue
    return ""

def download_direct_url(media_url: str, page_url: str, dl_headers: dict, raw_mp4: str, on_progress):
    parsed_page = urlparse(page_url)
    origin = f"{parsed_page.scheme}://{parsed_page.netloc}" if parsed_page.netloc else "https://www.instagram.com"
    if "cdninstagram" in media_url or "instagram.com" in page_url:
        origin = "https://www.instagram.com"
        ref = "https://www.instagram.com/"
    else:
        ref = dl_headers.get("Referer", page_url)

    headers = {
        "User-Agent": DESKTOP_UA,
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9",
        "Origin": origin,
        "Referer": ref,
        "Sec-Fetch-Dest": "video",
        "Sec-Fetch-Mode": "no-cors",
        "Sec-Fetch-Site": "cross-site",
    }
    if dl_headers.get("Cookie"):
        headers["Cookie"] = dl_headers["Cookie"]

    if ".m3u8" in media_url.lower() or ".mpd" in media_url.lower():
        on_progress(60, "recording video stream", "--", "--")
        hdr_str = "".join(f"{k}: {v}\r\n" for k, v in headers.items())
        subprocess.run(["ffmpeg", "-y", "-headers", hdr_str, "-i", media_url, "-c", "copy", raw_mp4], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return

    # 1. Try curl_cffi Chrome TLS impersonation (bypasses Instagram/Cloudflare 403)
    if cffi_requests:
        try:
            with cffi_requests.get(media_url, headers=headers, impersonate="chrome", stream=True, timeout=60) as r:
                r.raise_for_status()
                total = int(r.headers.get("Content-Length", 0))
                done = 0
                last_t = time.time()
                with open(raw_mp4, "wb") as f:
                    for chunk in r.iter_content(chunk_size=65536):
                        if chunk:
                            f.write(chunk)
                            done += len(chunk)
                            if total and time.time() - last_t >= 2.2:
                                last_t = time.time()
                                on_progress(min(int(done * 100 / total), 99), "downloading", "fast", "--")
                if os.path.exists(raw_mp4) and os.path.getsize(raw_mp4) > 10000:
                    return
        except Exception:
            pass

    # 2. Fallback to yt-dlp direct URL downloader
    opts = {"outtmpl": raw_mp4, "quiet": True, "http_headers": headers}
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([media_url])

def download_media(url: str, mode: str, quality: str, uid: str, on_progress) -> str:
    out = os.path.join(DOWNLOAD_DIR, f"{uid}.%(ext)s")
    last_tick = [0.0]
    cookie_file = get_cookie_file()

    def hook(d):
        now = time.time()
        if d.get("status") == "downloading" and now - last_tick[0] >= 2.2:
            last_tick[0] = now
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes", 0)
            pct = int(done * 100 / total) if total else 0
            spd = d.get("_speed_str", "").strip() or "..."
            eta = d.get("_eta_str", "").strip() or "--"
            on_progress(min(pct, 99), "downloading", spd, eta)
        elif d.get("status") == "finished":
            on_progress(99, "merging audio & video", "--", "0s")

    if mode == "mp3":
        fmt = "bestaudio/best"
    elif quality in ("360", "480", "720", "1080"):
        fmt = f"bestvideo[height<={quality}][ext=mp4]+bestaudio[ext=m4a]/bestvideo[height<={quality}]+bestaudio/best[height<={quality}]/best"
    else:
        fmt = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best"

    base_opts = {
        "format": fmt,
        "outtmpl": out,
        "noplaylist": True,
        "quiet": True,
        "http_headers": {"User-Agent": DESKTOP_UA, "Referer": url},
        "geo_bypass": True,
        "progress_hooks": [hook],
        "extractor_args": {
            "youtube": {
                "player_client": ["android_vr", "tv_embedded", "ios", "mweb"],
                "player_skip": ["webpage", "configs"],
            }
        },
    }
    if cookie_file:
        base_opts["cookiefile"] = cookie_file
    if mode == "mp4":
        base_opts["merge_output_format"] = "mp4"
    else:
        base_opts["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}]

    for generic in (False, True):
        try:
            opts = dict(base_opts)
            if generic:
                opts["force_generic_extractor"] = True
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
                fname = ydl.prepare_filename(info)
                return os.path.splitext(fname)[0] + ".mp3" if mode == "mp3" else fname
        except Exception:
            continue

    on_progress(25, "deep scanning source", "--", "--")
    media_url, dl_headers = "", {}

    # Try HTML/Meta extraction first
    for ua in (DESKTOP_UA, "TelegramBot (like TwitterBot)", "facebookexternalhit/1.1"):
        try:
            final_url, ctype, raw = fetch_html(url, ua)
            if "video/" in ctype.lower() or "audio/" in ctype.lower():
                media_url, dl_headers = final_url, {"User-Agent": ua, "Referer": url}
                break
            found = extract_from_html(final_url, raw)
            if found:
                media_url, dl_headers = found, {"User-Agent": ua, "Referer": final_url}
                break
        except Exception:
            continue

    # Try Cobalt fallback for social links if blocked
    if not media_url:
        c_url = try_cobalt_fallback(url)
        if c_url:
            media_url, dl_headers = c_url, {"User-Agent": DESKTOP_UA, "Referer": url}

    # Try Headless Chrome API & DOM Sniffer for JS websites
    if not media_url:
        on_progress(40, "sniffing browser api", "--", "--")
        media_url, dl_headers = sniff_with_chromium(url)

    if not media_url:
        raise ValueError("Is link par koi playable video nahi mili.")

    raw_mp4 = os.path.join(DOWNLOAD_DIR, f"{uid}.mp4")
    download_direct_url(media_url, url, dl_headers, raw_mp4, on_progress)

    if mode == "mp3":
        on_progress(95, "converting to mp3", "--", "--")
        mp3_path = os.path.join(DOWNLOAD_DIR, f"{uid}.mp3")
        subprocess.run(["ffmpeg", "-y", "-i", raw_mp4, "-vn", "-ab", "192k", mp3_path], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.remove(raw_mp4)
        return mp3_path
    return raw_mp4

def handle_large_file(fpath: str, mode: str, on_progress):
    size_mb = os.path.getsize(fpath) / (1024 * 1024)
    if size_mb <= 49.5:
        return fpath, None
    if mode == "mp4" and size_mb <= 250:
        on_progress(92, "compressing large video", "--", "--")
        comp = fpath.rsplit(".", 1)[0] + "_c.mp4"
        subprocess.run(
            ["ffmpeg", "-y", "-i", fpath, "-vf", "scale='min(854,iw)':-2", "-c:v", "libx264", "-crf", "28", "-preset", "veryfast", "-c:a", "aac", "-b:a", "96k", comp],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        if os.path.exists(comp) and os.path.getsize(comp) / (1024 * 1024) <= 49.5:
            os.remove(fpath)
            return comp, None
        if os.path.exists(comp):
            os.remove(comp)
    on_progress(95, "uploading large file to cloud", "--", "--")
    with open(fpath, "rb") as f:
        r = requests.post("https://litterbox.catbox.moe/resources/internals/api.php", data={"reqtype": "fileupload", "time": "72h"}, files={"fileToUpload": f}, timeout=120)
    if r.ok and r.text.startswith("http"):
        return None, r.text.strip()
    raise ValueError(f"File {size_mb:.1f} MB ki hai aur cloud upload fail ho gaya.")
