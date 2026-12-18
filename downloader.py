import os
import re
import sys
import glob
import time
import html
import base64
import subprocess
from urllib.parse import urljoin, urlparse
import requests
import yt_dlp
from bs4 import BeautifulSoup

os.environ["PLAYWRIGHT_BROWSERS_PATH"] = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), ".pw-browsers"
)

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

def get_cookie_file():
    b64 = os.environ.get("COOKIES_B64", "").strip()
    if b64:
        try:
            data = base64.b64decode(b64).decode("utf-8", errors="ignore")
            if data.strip():
                p = "/tmp/cookies.txt"
                with open(p, "w", encoding="utf-8") as f:
                    f.write(data)
                return p
        except Exception:
            pass
    raw = os.environ.get("COOKIES_TXT", "").strip()
    if raw:
        if "\\n" in raw and "\n" not in raw:
            raw = raw.replace("\\n", "\n").replace("\\t", "\t")
        p = "/tmp/cookies.txt"
        with open(p, "w", encoding="utf-8") as f:
            f.write(raw + "\n")
        return p
    local = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cookies.txt")
    if os.path.exists(local) and os.path.getsize(local) > 50:
        return local
    return None

def is_direct_media_url(u: str) -> bool:
    low = u.lower()
    if not low.startswith("http"):
        return False
    blocked = (
        "youtube.com/embed", "youtube.com/watch", "youtu.be/",
        "instagram.com/reel", "instagram.com/p/",
        "facebook.com/watch", "facebook.com/share",
        ".js", ".css", ".png", ".jpg", ".jpeg", ".svg", ".gif",
        "doubleclick", "analytics",
    )
    if any(b in low for b in blocked):
        return False
    if re.search(r"\.(?:mp4|m3u8|mpd|webm|mkv|mp3|m4a)(?:\?|$)", low):
        return True
    return any(k in low for k in ("videoplayback", "cdninstagram.com", "fbcdn.net", "mime=video", "mime=audio"))

def find_media_in_text(raw: str) -> str:
    cleaned = html.unescape(raw).replace("\\/", "/").replace("\\u0026", "&").replace("\\u003d", "=")
    patterns = [
        r'"contentUrl"\s*:\s*"(https?://[^"]+)"',
        r'"(?:video_url|videoUrl|playbackUrl|playUrl|streamUrl|mp4Url|hlsUrl)"\s*:\s*"(https?://[^"]+)"',
        r'"playable_url(?:_quality_hd)?"\s*:\s*"(https?://[^"]+)"',
        r'(https?://[^\s"\'<>\\]+\.(?:mp4|m3u8)(?:\?[^\s"\'<>\\]*)?)',
    ]
    for pat in patterns:
        for m in re.findall(pat, cleaned):
            if is_direct_media_url(m):
                return m
    return ""

def fetch_html(url: str, ua: str):
    headers = {"User-Agent": ua, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8", "Accept-Language": "en-US,en;q=0.9"}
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
            val = urljoin(base_url, html.unescape(tag["content"]).strip())
            if is_direct_media_url(val):
                return val
    for tag in soup.find_all(["video", "source"]):
        src = tag.get("src") or tag.get("data-src")
        if src and not src.startswith("blob:"):
            val = urljoin(base_url, html.unescape(src).strip())
            if is_direct_media_url(val):
                return val
    return find_media_in_text(raw)

def cleanup_uid(uid: str):
    for f in glob.glob(os.path.join(DOWNLOAD_DIR, f"{uid}.*")):
        try:
            os.remove(f)
        except Exception:
            pass

def find_downloaded_file(uid: str, mode: str) -> str:
    files = [f for f in glob.glob(os.path.join(DOWNLOAD_DIR, f"{uid}.*")) if not f.endswith((".part", ".ytdl", ".temp"))]
    if not files:
        return ""
    want = ".mp3" if mode == "mp3" else ".mp4"
    for f in files:
        if f.lower().endswith(want):
            return f
    return max(files, key=os.path.getsize)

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
                if is_direct_media_url(req.url):
                    captured.append((req.url, dict(req.headers)))

            def on_res(res):
                try:
                    ct = res.headers.get("content-type", "").lower()
                    if any(k in ct for k in ("video/", "audio/", "mpegurl", "dash+xml")):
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
                    for du in dom_urls:
                        if is_direct_media_url(du):
                            captured.append((du, {"user-agent": MOBILE_UA, "referer": page.url}))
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
        hdrs = {"User-Agent": req_hdrs.get("user-agent", MOBILE_UA), "Referer": req_hdrs.get("referer", page_url)}
        if cookie_str:
            hdrs["Cookie"] = cookie_str
        return best_url, hdrs
    return "", {}

def download_direct_url(media_url: str, page_url: str, dl_headers: dict, raw_mp4: str, on_progress):
    parsed = urlparse(page_url)
    origin = f"{parsed.scheme}://{parsed.netloc}" if parsed.netloc else ""
    headers = {"User-Agent": dl_headers.get("User-Agent", DESKTOP_UA), "Accept": "*/*", "Referer": dl_headers.get("Referer", page_url)}
    if origin:
        headers["Origin"] = origin
    if dl_headers.get("Cookie"):
        headers["Cookie"] = dl_headers["Cookie"]

    if ".m3u8" in media_url.lower() or ".mpd" in media_url.lower():
        on_progress(60, "recording stream", "--", "--")
        hdr_str = "".join(f"{k}: {v}\r\n" for k, v in headers.items())
        subprocess.run(["ffmpeg", "-y", "-headers", hdr_str, "-i", media_url, "-c", "copy", "-movflags", "+faststart", raw_mp4], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return

    getter = cffi_requests.get if cffi_requests else requests.get
    kwargs = {"headers": headers, "stream": True, "timeout": 60}
    if cffi_requests:
        kwargs["impersonate"] = "chrome"

    with getter(media_url, **kwargs) as r:
        r.raise_for_status()
        ctype = r.headers.get("Content-Type", "").lower()
        if "text/html" in ctype:
            raise ValueError("Direct video ki jagah webpage mila.")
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

    if not os.path.exists(raw_mp4) or os.path.getsize(raw_mp4) < 5000:
        raise ValueError("Downloaded file khali hai.")

def download_media(url: str, mode: str, quality: str, uid: str, on_progress) -> str:
    out = os.path.join(DOWNLOAD_DIR, f"{uid}.%(ext)s")
    last_tick = [0.0]
    cookie_file = get_cookie_file()
    low_url = url.lower()
    is_yt = "youtube.com" in low_url or "youtu.be" in low_url
    is_ig = "instagram.com" in low_url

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
            on_progress(99, "processing media", "--", "0s")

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
        "nocheckcertificate": True,
        "geo_bypass": True,
        "socket_timeout": 20,
        "retries": 3,
        "fragment_retries": 3,
        "progress_hooks": [hook],
    }
    if cookie_file:
        base_opts["cookiefile"] = cookie_file
    if mode == "mp4":
        base_opts["merge_output_format"] = "mp4"
    else:
        base_opts["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}]

    yt_err = ""
    attempts = [dict(base_opts)]
    if is_yt:
        alt = dict(base_opts)
        alt["extractor_args"] = {"youtube": {"player_client": ["tv", "mweb", "android"]}}
        attempts.append(alt)
    elif not is_ig:
        gen = dict(base_opts)
        gen["force_generic_extractor"] = True
        gen["http_headers"] = {"User-Agent": DESKTOP_UA, "Referer": url}
        attempts.append(gen)

    for opts in attempts:
        cleanup_uid(uid)
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                ydl.extract_info(url, download=True)
            fpath = find_downloaded_file(uid, mode)
            if fpath:
                return fpath
        except Exception as e:
            if not yt_err:
                yt_err = str(e)

    # Social sites par YouTube/IG bot-check ho to saaf message do
    if is_yt:
        if "sign in" in yt_err.lower() or "bot" in yt_err.lower():
            raise ValueError("YouTube ne server IP block kiya hai. Heroku Config Vars mein COOKIES_TXT add karein.")
        raise ValueError(f"YouTube error: {yt_err[:150]}")
    if is_ig:
        if any(k in yt_err.lower() for k in ("login", "403", "empty media", "rate-limit", "sign in")):
            raise ValueError("Instagram ne login/cookies maangi hai. Heroku Config Vars mein COOKIES_TXT add karein.")
        raise ValueError(f"Instagram error: {yt_err[:150]}")

    # Chrome websites ke liye HTML scraper + Headless Chromium
    cleanup_uid(uid)
    on_progress(25, "scanning webpage", "--", "--")
    media_url, dl_headers = "", {}
    for ua in (DESKTOP_UA, MOBILE_UA):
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

    if not media_url:
        on_progress(45, "sniffing browser stream", "--", "--")
        media_url, dl_headers = sniff_with_chromium(url)

    if not media_url:
        raise ValueError("Is webpage par direct video stream nahi mili (DRM ya private ho sakti hai).")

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
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        if os.path.exists(comp) and os.path.getsize(comp) / (1024 * 1024) <= 49.5:
            os.remove(fpath)
            return comp, None
        if os.path.exists(comp):
            os.remove(comp)
    on_progress(95, "uploading large file", "--", "--")
    with open(fpath, "rb") as f:
        r = requests.post("https://litterbox.catbox.moe/resources/internals/api.php", data={"reqtype": "fileupload", "time": "72h"}, files={"fileToUpload": f}, timeout=120)
    if r.ok and r.text.startswith("http"):
        os.remove(fpath)
        return None, r.text.strip()
    raise ValueError(f"File {size_mb:.1f} MB ki hai aur cloud upload fail ho gaya.")

from cookie_helper import get_cookie_file
