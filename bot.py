import os
import re
import glob
import uuid
import asyncio
import yt_dlp
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, filters, ContextTypes

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
DOWNLOAD_DIR = "downloads"
os.makedirs(DOWNLOAD_DIR, exist_ok=True)
URLS = {}

def cleanup(uid: str):
    for f in glob.glob(os.path.join(DOWNLOAD_DIR, f"{uid}.*")):
        try:
            os.remove(f)
        except OSError:
            pass

def find_file(uid: str, mode: str) -> str:
    files = [
        f for f in glob.glob(os.path.join(DOWNLOAD_DIR, f"{uid}.*"))
        if not f.endswith((".part", ".ytdl", ".temp"))
    ]
    if not files:
        return ""
    want = ".mp3" if mode == "aud" else ".mp4"
    for f in files:
        if f.lower().endswith(want):
            return f
    return max(files, key=os.path.getsize)

def download_media(url: str, mode: str, uid: str) -> str:
    cleanup(uid)
    out = os.path.join(DOWNLOAD_DIR, f"{uid}.%(ext)s")
    opts = {
        "outtmpl": out,
        "noplaylist": True,
        "quiet": True,
        "geo_bypass": True,
        "nocheckcertificate": True,
    }
    if mode == "aud":
        opts["format"] = "bestaudio/best"
        opts["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}]
    else:
        opts["format"] = "best[height<=720][ext=mp4]/bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"
        opts["merge_output_format"] = "mp4"
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.extract_info(url, download=True)
    return find_file(uid, mode)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Koi bhi video link bhejein — Video ya Audio button mil jayega.")

async def on_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return
    m = re.search(r"https?://\S+", update.message.text)
    if not m:
        return
    uid = uuid.uuid4().hex[:8]
    URLS[uid] = m.group(0).rstrip(".,)")
    kb = [[
        InlineKeyboardButton("🎬 Video", callback_data=f"vid_{uid}"),
        InlineKeyboardButton("🎵 Audio", callback_data=f"aud_{uid}"),
    ]]
    await update.message.reply_text("Format chunein:", reply_markup=InlineKeyboardMarkup(kb))

async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    mode, uid = q.data.split("_", 1)
    url = URLS.pop(uid, None)
    if not url:
        await q.edit_message_text("Link expire ho gaya, dubara bhejein.")
        return
    await q.edit_message_text("Downloading...")
    try:
        fpath = await asyncio.to_thread(download_media, url, mode, uid)
        if not fpath or not os.path.exists(fpath):
            await q.edit_message_text("File download nahi hui.")
            return
        mb = os.path.getsize(fpath) / (1024 * 1024)
        if mb > 49.5:
            await q.edit_message_text(f"File {mb:.1f} MB ki hai (Telegram limit 50 MB hai).")
            return
        await q.edit_message_text("Uploading...")
        with open(fpath, "rb") as f:
            if mode == "aud":
                await q.message.reply_audio(audio=f)
            else:
                await q.message.reply_video(video=f, supports_streaming=True)
        await q.delete_message()
    except Exception as e:
        err = str(e)
        if "sign in to confirm" in err.lower() or "not a bot" in err.lower():
            await q.edit_message_text("YouTube ne Heroku IP block kiya hai. Bina cookies ke download ke liye bot ko phone ke Termux mein chalayein.")
        else:
            await q.edit_message_text(f"Error: {err[:180]}")
    finally:
        cleanup(uid)

def main():
    if not BOT_TOKEN:
        raise ValueError("BOT_TOKEN missing hai")
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_link))
    app.add_handler(CallbackQueryHandler(on_button))
    app.run_polling()

if __name__ == "__main__":
    main()
