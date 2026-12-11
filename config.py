import os
import re
from telegram import InlineKeyboardButton

BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
OWNER_ID = int(os.environ.get("OWNER_ID", "0"))
OWNER_USERNAME = os.environ.get("OWNER_USERNAME", "Sarkar_owner1k").lstrip("@")
START_IMG = os.environ.get("START_IMG", "").strip()
CHANNEL_URL = os.environ.get("CHANNEL_URL", "https://t.me/Sarkar_owner1k").strip()
CHANNEL_ID = os.environ.get("CHANNEL_ID", "").strip()
GROUP_URL = os.environ.get("GROUP_URL", "").strip()
GROUP_ID = os.environ.get("GROUP_ID", "").strip()

DEFAULT_BANNER = "https://images.unsplash.com/photo-1618005182384-a83a8bd57fbe?auto=format&fit=crop&w=1000&q=80"

_SC_MAP = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘǫʀꜱᴛᴜᴠᴡxʏᴢ",
)

def sc(text: str) -> str:
    parts = re.split(r"(https?://\S+|@\w+|`[^`]+`)", str(text))
    return "".join(
        p if re.match(r"^(https?://\S+|@\w+|`[^`]+`)$", p) else p.translate(_SC_MAP)
        for p in parts
    )

def cbtn(text: str, callback_data: str = None, url: str = None, style: str = None) -> InlineKeyboardButton:
    kwargs = {"text": sc(text)}
    if callback_data:
        kwargs["callback_data"] = callback_data
    if url:
        kwargs["url"] = url
    if style:
        kwargs["api_kwargs"] = {"style": style}
    return InlineKeyboardButton(**kwargs)
