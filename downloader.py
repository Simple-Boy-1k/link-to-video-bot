import os
import re
import time
import html
import subprocess
from urllib.parse import urljoin
import requests
import yt_dlp
from bs4 import BeautifulSoup

DOWNLOAD_DIR = "downloads"
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}

def scrape_direct_video(page_url: str) -> str:
    resp = requests.get(page_url, headers=HEADERS, timeout=20, allow_redirects=True)
    ctype = resp.headers.get("Content-Type", "").lower()
    if "video/" in ctype or "audio/" in ctype:
        return resp.url
    raw = resp.text
    soup = BeautifulSoup(raw, "html.parser")
    for prop in ["og:video", "og:video:secure_url", "og:video:url", "twitter:player:stream"]:
        tag = soup.find("meta", property=prop) or soup.find("meta", attrs={"name": prop})
        if tag and tag.get("content"):
            return urljoin(resp.url, html.unescape(tag["content"]))
    for tag in soup.find_all(["video", "source"]):
        src = tag.get("src")
        if src and not src.startswith("blob:"):
            return urljoin(resp.url, html.unescape(src))
    cleaned = raw.replace("\\/", "/").replace("\\u0026", "&")
    m = re.search(r'https?://[^\s"\'<>\\]+\.(?:mp4|m3u8)(?:\?[^\s"\'<>\\]*)?', cleaned)
    if m:
        return m.group(0)
    raise ValueError("Is link par koi video stream nahi mili.")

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
        "http_headers": HEADERS,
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

    on_progress(25, "deep scanning webpage", "--", "--")
    media_url = scrape_direct_video(url)
    raw_mp4 = os.path.join(DOWNLOAD_DIR, f"{uid}.mp4")
    if ".m3u8" in media_url:
        on_progress(50, "recording stream", "--", "--")
        subprocess.run(["ffmpeg", "-y", "-i", media_url, "-c", "copy", raw_mp4], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        with requests.get(media_url, headers=HEADERS, stream=True, timeout=60) as r:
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
