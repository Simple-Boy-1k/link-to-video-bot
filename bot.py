import os
import re
import html
import uuid
import asyncio
import subprocess
from urllib.parse import urljoin
import requests
import yt_dlp
from bs4 import BeautifulSoup
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, filters, ContextTypes

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
OWNER_ID = int(os.environ.get("OWNER_ID", "0"))
OWNER_USERNAME = os.environ.get("OWNER_USERNAME", "Sarkar_owner1k").lstrip("@")

DOWNLOAD_DIR = "downloads"
os.makedirs(DOWNLOAD_DIR, exist_ok=True)
URL_STORE = {}
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 13; Mobile) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Mobile Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    kb = [[InlineKeyboardButton("Owner", url=f"https://t.me/{OWNER_USERNAME}")]]
    await update.message.reply_text(
        "Koi bhi link bhejein (Instagram, Facebook, ShareChat, YouTube, ya koi bhi Chrome website).\nMain Video (MP4) ya Audio (MP3) download karke dunga.",
        reply_markup=InlineKeyboardMarkup(kb),
    )

async def handle_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return
    match = re.search(r"https?://\S+", update.message.text)
    if not match:
        if update.effective_chat.type == "private":
            await update.message.reply_text("Kripya ek valid video link (http/https) bhejein.")
        return
    uid = uuid.uuid4().hex[:8]
    URL_STORE[uid] = {"url": match.group(0), "user_id": update.effective_user.id}
    kb = [
        [
            InlineKeyboardButton("Video (MP4)", callback_data=f"vid_{uid}"),
            InlineKeyboardButton("Audio (MP3)", callback_data=f"aud_{uid}"),
        ],
        [InlineKeyboardButton("Cancel", callback_data=f"cancel_{uid}")],
    ]
    await update.message.reply_text("Format chunein:", reply_markup=InlineKeyboardMarkup(kb))

def scrape_direct_video(page_url: str) -> str:
    resp = requests.get(page_url, headers=HEADERS, timeout=15, allow_redirects=True)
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
    raise ValueError("Is webpage par koi direct video link nahi mila.")

def download_media(url: str, mode: str, uid: str) -> str:
    out = os.path.join(DOWNLOAD_DIR, f"{uid}.%(ext)s")
    base_opts = {
        "outtmpl": out,
        "noplaylist": True,
        "quiet": True,
        "http_headers": HEADERS,
        "geo_bypass": True,
    }
    if mode == "vid":
        base_opts.update({"format": "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best", "merge_output_format": "mp4"})
    else:
        base_opts.update({"format": "bestaudio/best", "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}]})

    # Layer 1 & 2: yt-dlp normal + generic web extractor
    for generic in (False, True):
        try:
            opts = dict(base_opts)
            if generic:
                opts["force_generic_extractor"] = True
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
                fname = ydl.prepare_filename(info)
                return os.path.splitext(fname)[0] + ".mp3" if mode == "aud" else fname
        except Exception:
            continue

    # Layer 3 & 4: Direct Website Scraper + FFmpeg
    media_url = scrape_direct_video(url)
    raw_mp4 = os.path.join(DOWNLOAD_DIR, f"{uid}.mp4")
    if ".m3u8" in media_url:
        subprocess.run(["ffmpeg", "-y", "-i", media_url, "-c", "copy", raw_mp4], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        with requests.get(media_url, headers=HEADERS, stream=True, timeout=30) as r:
            r.raise_for_status()
            with open(raw_mp4, "wb") as f:
                for chunk in r.iter_content(chunk_size=65536):
                    if chunk:
                        f.write(chunk)
    if mode == "aud":
        mp3_path = os.path.join(DOWNLOAD_DIR, f"{uid}.mp3")
        subprocess.run(["ffmpeg", "-y", "-i", raw_mp4, "-vn", "-ab", "192k", mp3_path], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.remove(raw_mp4)
        return mp3_path
    return raw_mp4

async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    action, uid = q.data.split("_", 1)
    item = URL_STORE.get(uid)
    if not item:
        await q.answer("Link expire ho gaya hai, dubara bhejein.", show_alert=True)
        return
    if q.from_user.id != item["user_id"] and (not OWNER_ID or q.from_user.id != OWNER_ID):
        await q.answer("Sirf link bhejne wala ya Owner button daba sakta hai.", show_alert=True)
        return
    await q.answer()
    URL_STORE.pop(uid, None)
    if action == "cancel":
        await q.edit_message_text("Download cancel kar diya gaya.")
        return
    await q.edit_message_text("Download ho raha hai, thoda intezar karein...")
    fpath = None
    try:
        fpath = await asyncio.to_thread(download_media, item["url"], action, uid)
        if not os.path.exists(fpath):
            await q.edit_message_text("File download nahi ho payi.")
            return
        size_mb = os.path.getsize(fpath) / (1024 * 1024)
        if size_mb > 50:
            await q.edit_message_text(f"File {size_mb:.1f} MB ki hai (Telegram limit 50 MB hai).")
            return
        await q.edit_message_text("Upload ho raha hai...")
        with open(fpath, "rb") as f:
            if action == "vid":
                await q.message.reply_video(video=f, supports_streaming=True, caption=f"Downloaded via @{OWNER_USERNAME}")
            else:
                await q.message.reply_audio(audio=f, caption=f"Downloaded via @{OWNER_USERNAME}")
        await q.delete_message()
    except Exception as e:
        await q.edit_message_text(f"Download fail: {str(e)[:200]}")
    finally:
        if fpath and os.path.exists(fpath):
            os.remove(fpath)

def main():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_link))
    app.add_handler(CallbackQueryHandler(button_callback))
    app.run_polling()

if __name__ == "__main__":
    main()
