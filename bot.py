import os
import re
import uuid
import asyncio
import yt_dlp
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, filters, ContextTypes

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
OWNER_ID = int(os.environ.get("OWNER_ID", "0"))
OWNER_USERNAME = os.environ.get("OWNER_USERNAME", "Sarkar_owner1k").lstrip("@")

DOWNLOAD_DIR = "downloads"
os.makedirs(DOWNLOAD_DIR, exist_ok=True)
URL_STORE = {}

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    kb = [[InlineKeyboardButton("Owner", url=f"https://t.me/{OWNER_USERNAME}")]]
    await update.message.reply_text(
        "Koi bhi video link bhejein (Instagram, Facebook, YouTube, ya website).\nMain Video (MP4) ya Audio (MP3) download karke dunga.",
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

def download_media(url: str, mode: str, uid: str) -> str:
    out = os.path.join(DOWNLOAD_DIR, f"{uid}.%(ext)s")
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/124.0.0.0 Safari/537.36"}
    if mode == "vid":
        opts = {"format": "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best", "outtmpl": out, "merge_output_format": "mp4", "noplaylist": True, "quiet": True, "http_headers": headers}
    else:
        opts = {"format": "bestaudio/best", "outtmpl": out, "noplaylist": True, "quiet": True, "http_headers": headers, "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}]}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        fname = ydl.prepare_filename(info)
        return os.path.splitext(fname)[0] + ".mp3" if mode == "aud" else fname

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
        await q.edit_message_text(f"Error: {str(e)[:200]}")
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
