import os
import re
import time
import html
import subprocess
from urllib.parse import urljoin
import requests
import yt_dlp
from bs4 import BeautifulSoup

import sys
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
USER_AGENTS = [
    MOBILE_UA,
    "TelegramBot (like TwitterBot)",
    "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)",
]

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

    cleaned = html.unescape(raw).replace("\\/", "/").replace("\\u0026", "&").replace("\\u003d", "=")
    patterns = [
        r'"contentUrl"\s*:\s*"(https?://[^"]+)"',
        r'"(?:video_url|videoUrl|playbackUrl|akamaiUrl|streamUrl)"\s*:\s*"(https?://[^"]+)"',
        r'"playable_url(?:_quality_hd)?"\s*:\s*"(https?://[^"]+)"',
        r'(https?://[^\s"\'<>\\]+\.(?:mp4|m3u8)(?:\?[^\s"\'<>\\]*)?)',
    ]
    for pat in patterns:
        for m in re.findall(pat, cleaned):
            if not any(x in m.lower() for x in (".js", ".css", ".png", ".jpg", ".svg", "doubleclick")):
                return m
    return ""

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
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu", "--mute-audio"],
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
                except Exception:
                    pass

            page.on("request", on_req)
            page.on("response", on_res)
            page.goto(page_url, wait_until="domcontentloaded", timeout=25000)

            for _ in range(8):
                if captured:
                    break
                page.wait_for_timeout(1000)
                try:
                    dom_src = page.evaluate("""() => {
                        const v = document.querySelector('video, source');
                        if (!v) return '';
                        const s = v.currentSrc || v.src || '';
                        return s.startsWith('http') ? s : '';
                    }""")
                    if dom_src:
                        captured.append((dom_src, {"user-agent": MOBILE_UA, "referer": page.url}))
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

def scrape_direct_video(page_url: str, on_progress):
    on_progress(20, "scanning webpage code", "--", "--")
    for ua in USER_AGENTS:
        try:
            final_url, ctype, raw = fetch_html(page_url, ua)
            if "video/" in ctype.lower() or "audio/" in ctype.lower():
                return final_url, {"User-Agent": ua, "Referer": page_url}
            found = extract_from_html(final_url, raw)
            if found:
                return found, {"User-Agent": ua, "Referer": final_url}
        except Exception:
            continue

    on_progress(35, "opening headless chrome", "--", "--")
    media_url, hdrs = sniff_with_chromium(page_url)
    if media_url:
        return media_url, hdrs

    raise ValueError("Is link par koi playable video nahi mili.")

def download_media(url: str, mode: str, quality: str, uid: str, on_progress) -> str:
    out = os.path.join(DOWNLOAD_DIR, f"{uid}.%(ext)s")
    last_tick = [0.0]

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
        "http_headers": {"User-Agent": MOBILE_UA, "Referer": url},
        "geo_bypass": True,
        "progress_hooks": [hook],
    }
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

    media_url, dl_headers = scrape_direct_video(url, on_progress)
    raw_mp4 = os.path.join(DOWNLOAD_DIR, f"{uid}.mp4")

    if ".m3u8" in media_url.lower() or ".mpd" in media_url.lower():
        on_progress(60, "recording video stream", "--", "--")
        hdr_str = "".join(f"{k}: {v}\r\n" for k, v in dl_headers.items())
        subprocess.run(["ffmpeg", "-y", "-headers", hdr_str, "-i", media_url, "-c", "copy", raw_mp4], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        with requests.get(media_url, headers=dl_headers, stream=True, timeout=60) as r:
            r.raise_for_status()
            total = int(r.headers.get("Content-Length", 0))
            done = 0
            with open(raw_mp4, "wb") as f:
                for chunk in r.iter_content(chunk_size=65536):
                    if chunk:
                        f.write(chunk)
                        done += len(chunk)
                        if total and time.time() - last_tick[0] >= 2.2:
                            last_tick[0] = time.time()
                            on_progress(min(int(done * 100 / total), 99), "downloading", "fast", "--")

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
