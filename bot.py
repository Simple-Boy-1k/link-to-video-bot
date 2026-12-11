import os
import re
import time
import uuid
import asyncio
from telegram import Update, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, filters, ContextTypes
from config import BOT_TOKEN, OWNER_USERNAME, START_IMG, CHANNEL_URL, CHANNEL_ID, GROUP_URL, GROUP_ID, DEFAULT_BANNER, sc, cbtn
from downloader import download_media, handle_large_file

USER_STATE = {}
LINK_CACHE = {}

async def get_bot_dp(bot) -> str:
    if START_IMG:
        return START_IMG
    try:
        photos = await bot.get_user_profile_photos(bot.id, limit=1)
        if photos.total_count > 0:
            return photos.photos[0][-1].file_id
    except Exception:
        pass
    return DEFAULT_BANNER

async def check_joined(bot, user_id: int) -> bool:
    for chat_id in (CHANNEL_ID, GROUP_ID):
        if not chat_id:
            continue
        try:
            cid = int(chat_id) if chat_id.lstrip("-").isdigit() else chat_id
            m = await bot.get_chat_member(cid, user_id)
            if m.status in ("left", "kicked"):
                return False
        except Exception:
            continue
    return True

def dashboard_markup():
    return InlineKeyboardMarkup([
        [cbtn("🟢 download link to video", callback_data="dash_dl", style="success")],
        [
            cbtn("🔵 owner", url=f"https://t.me/{OWNER_USERNAME}", style="primary"),
            cbtn("🔴 help", callback_data="dash_help", style="danger"),
        ],
    ])

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    bot_name = context.bot.first_name or "video bot"
    dp = await get_bot_dp(context.bot)

    join_row = []
    if CHANNEL_URL:
        join_row.append(cbtn("📢 join channel", url=CHANNEL_URL, style="primary"))
    if GROUP_URL:
        join_row.append(cbtn("💬 join group", url=GROUP_URL, style="primary"))

    buttons = []
    if join_row:
        buttons.append(join_row)
    buttons.append([cbtn("✅ verify & access", callback_data="verify_join", style="success")])

    caption = sc(
        f"✨ welcome to {bot_name}\n\n"
        f"👤 hello {user.first_name},\n"
        f"📥 download any video or audio in seconds.\n\n"
        f"🔒 join first & tap verify to open dashboard."
    )
    await update.message.reply_photo(photo=dp, caption=caption, reply_markup=InlineKeyboardMarkup(buttons))

async def send_or_edit(query, text: str, markup: InlineKeyboardMarkup):
    styled = sc(text)
    if query.message.photo:
        await query.edit_message_caption(caption=styled, reply_markup=markup)
    else:
        await query.edit_message_text(text=styled, reply_markup=markup)

async def callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    uid = q.from_user.id
    data = q.data

    if data == "verify_join":
        if not await check_joined(context.bot, uid):
            await q.answer(sc("⚠️ please join channel & group first!"), show_alert=True)
            return
        await q.answer(sc("✅ access granted!"))
        try:
            await q.message.delete()
        except Exception:
            pass
        dp = await get_bot_dp(context.bot)
        bot_name = context.bot.first_name or "video bot"
        cap = sc(
            f"🎛️ {bot_name} • dashboard\n\n"
            f"👋 welcome {q.from_user.first_name}!\n"
            f"⚡ tap the button below to download:"
        )
        await context.bot.send_photo(chat_id=q.message.chat_id, photo=dp, caption=cap, reply_markup=dashboard_markup())
        return

    await q.answer()

    if data == "dash_home":
        bot_name = context.bot.first_name or "video bot"
        await send_or_edit(q, f"🎛️ {bot_name} • dashboard\n\n👋 welcome {q.from_user.first_name}!\n⚡ tap the button below to download:", dashboard_markup())

    elif data == "dash_help":
        kb = InlineKeyboardMarkup([[cbtn("🔙 back", callback_data="dash_home", style="danger")]])
        await send_or_edit(q, "ℹ️ how to use\n\n1. tap download link to video\n2. select mp4 or mp3\n3. choose quality (720p / 1080p)\n4. send your link & wait for live download.", kb)

    elif data == "dash_dl":
        kb = InlineKeyboardMarkup([
            [
                cbtn("🎬 download mp4", callback_data="fmt_mp4", style="primary"),
                cbtn("🎵 download mp3", callback_data="fmt_mp3", style="success"),
            ],
            [cbtn("🔙 back", callback_data="dash_home", style="danger")],
        ])
        await send_or_edit(q, "📂 select download format\n\n👇 choose video (mp4) or audio (mp3):", kb)

    elif data == "fmt_mp4":
        kb = InlineKeyboardMarkup([
            [
                cbtn("📺 360p", callback_data="qual_360"),
                cbtn("📺 480p", callback_data="qual_480"),
            ],
            [
                cbtn("💎 720p hd", callback_data="qual_720", style="primary"),
                cbtn("🔥 1080p fhd", callback_data="qual_1080", style="success"),
            ],
            [cbtn("⚡ best quality", callback_data="qual_best", style="primary")],
            [cbtn("🔙 back", callback_data="dash_dl", style="danger")],
        ])
        await send_or_edit(q, "🎞️ select video quality\n\n👇 choose your resolution:", kb)

    elif data == "fmt_mp3" or data.startswith("qual_"):
        mode = "mp3" if data == "fmt_mp3" else "mp4"
        qual = "192kbps" if mode == "mp3" else data.split("_", 1)[1]
        USER_STATE[uid] = {"mode": mode, "quality": qual}
        kb = InlineKeyboardMarkup([[cbtn("❌ cancel", callback_data="dash_home", style="danger")]])
        await send_or_edit(q, f"🔗 send your video link now\n\n📌 selected: {mode} • {qual}\n⏳ paste link in chat...", kb)

    elif data.startswith("quick_"):
        _, mode, qual, lid = data.split("_", 3)
        url = LINK_CACHE.pop(lid, None)
        if not url:
            await q.edit_message_text(sc("⚠️ link expired, send link again."))
            return
        await run_download(q.message, context, url, mode, qual, edit_msg=q.message)

def render_bar(pct: int) -> str:
    filled = max(0, min(10, pct // 10))
    return "▰" * filled + "▱" * (10 - filled)

async def run_download(target_msg, context, url: str, mode: str, quality: str, edit_msg=None):
    loop = asyncio.get_running_loop()
    start_ts = time.time()
    status_msg = edit_msg or await target_msg.reply_text(
        sc(f"⚙️ processing request...\n\n{render_bar(5)} 5%\n📡 status: connecting...\n⏱️ elapsed: 0s")
    )

    def on_progress(pct: int, stage: str, spd: str, eta: str):
        elapsed = int(time.time() - start_ts)
        txt = sc(
            f"⚙️ live processing...\n\n"
            f"{render_bar(pct)} {pct}%\n"
            f"📡 status: {stage}\n"
            f"🚀 speed: {spd} | ⏱️ {elapsed}s (eta: {eta})"
        )
        asyncio.run_coroutine_threadsafe(status_msg.edit_text(txt), loop)

    uid_hex = uuid.uuid4().hex[:8]
    fpath = None
    try:
        fpath = await asyncio.to_thread(download_media, url, mode, quality, uid_hex, on_progress)
        final_path, cloud_url = await asyncio.to_thread(handle_large_file, fpath, mode, on_progress)
        fpath = final_path

        if cloud_url:
            kb = InlineKeyboardMarkup([[cbtn("⬇️ direct high-speed download", url=cloud_url, style="success")]])
            await status_msg.edit_text(sc(f"✅ large video ready!\n\n📦 file exceeded 50mb telegram limit.\n👇 tap below to download full hd:"), reply_markup=kb)
            return

        size_mb = os.path.getsize(fpath) / (1024 * 1024)
        await status_msg.edit_text(sc(f"📤 uploading to telegram...\n\n{render_bar(98)} 98%\n📦 size: {size_mb:.1f} mb"))

        cap = sc(f"✅ downloaded via @{OWNER_USERNAME} ({mode} • {quality})")
        with open(fpath, "rb") as f:
            if mode == "mp4":
                await target_msg.reply_video(video=f, supports_streaming=True, caption=cap)
            else:
                await target_msg.reply_audio(audio=f, caption=cap)
        await status_msg.delete()

    except Exception as e:
        await status_msg.edit_text(sc(f"❌ download failed:\n`{str(e)[:180]}`"), parse_mode="Markdown")
    finally:
        if fpath and os.path.exists(fpath):
            os.remove(fpath)

async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.message.text:
        return
    match = re.search(r"https?://\S+", update.message.text)
    if not match:
        return
    url = match.group(0)
    uid = update.effective_user.id
    state = USER_STATE.pop(uid, None)
    if state:
        await run_download(update.message, context, url, state["mode"], state["quality"])
    else:
        lid = uuid.uuid4().hex[:8]
        LINK_CACHE[lid] = url
        kb = InlineKeyboardMarkup([
            [
                cbtn("💎 720p mp4", callback_data=f"quick_mp4_720_{lid}", style="primary"),
                cbtn("🔥 1080p mp4", callback_data=f"quick_mp4_1080_{lid}", style="success"),
            ],
            [cbtn("🎵 audio mp3", callback_data=f"quick_mp3_best_{lid}", style="primary")],
        ])
        await update.message.reply_text(sc("👇 select format to start live download:"), reply_markup=kb)

def main():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(callbacks))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_message))
    app.run_polling()

if __name__ == "__main__":
    main()
