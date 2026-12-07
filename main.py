import asyncio
import logging
import re

from telethon import TelegramClient, events, Button
from telethon.sessions import StringSession
from telethon.tl.functions.channels import JoinChannelRequest
from telethon.errors import UserAlreadyParticipantError, ChannelPrivateError

import config
import database as db
from classifier import classify_is_job
from filters import prefilter
from dedup import normalize_text, content_hash
from assistant import ask_claude
from translator import to_karakalpak

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

# Shaxsiy akkaunt orqali ishlaydi — manba kanallarni "tinglaydi"
user_client = TelegramClient(
    StringSession(config.SESSION_STRING), config.API_ID, config.API_HASH
)

# Oddiy bot (BotFather) — admin panel va o'z kanalingizga joylash uchun
bot_client = TelegramClient("bot_session", config.API_ID, config.API_HASH)


def is_admin(user_id: int) -> bool:
    return user_id in config.ADMIN_IDS


# ---------------------------------------------------------------------------
# ADMIN PANEL (bot_client orqali) — hammasi tugmalar bilan, yozish shart emas
# ---------------------------------------------------------------------------

_LINK_RE = re.compile(r"(?:https?://)?(?:t\.me|telegram\.me)/([A-Za-z][A-Za-z0-9_]{3,})", re.I)
_AT_RE = re.compile(r"^@([A-Za-z][A-Za-z0-9_]{3,})$")


def parse_username(text: str):
    """'https://t.me/kanal', 't.me/kanal' yoki '@kanal' dan username ajratadi.
    Yopiq havolalar (t.me/+..., t.me/joinchat/..., t.me/c/...) qabul qilinmaydi."""
    text = (text or "").strip()
    m = _AT_RE.match(text)
    if m:
        return m.group(1)
    m = _LINK_RE.search(text)
    if m and m.group(1).lower() not in ("joinchat", "c", "s"):
        return m.group(1)
    return None


MAIN_MENU = [
    [Button.inline("Kanal qo'shish", b"add")],
    [Button.inline("Kanallar ro'yxati", b"list"), Button.inline("Statistika", b"stats")],
]

# qaysi adminlar hozir "kanal qo'shish" uchun forward kutayotganini saqlaydi
pending_add = set()


@bot_client.on(events.NewMessage(pattern="/start"))
async def cmd_start(event):
    if not is_admin(event.sender_id):
        return
    await event.respond("Nukus Jumis Agregator Bot", buttons=MAIN_MENU)


@bot_client.on(events.CallbackQuery(data=b"add"))
async def cb_add(event):
    if not is_admin(event.sender_id):
        return
    pending_add.add(event.sender_id)
    await event.answer()
    await event.respond(
        "Qo'shmoqchi bo'lgan kanaldan bitta postni shu yerga forward qiling."
    )


@bot_client.on(events.CallbackQuery(data=b"list"))
async def cb_list(event):
    if not is_admin(event.sender_id):
        return
    await event.answer()
    sources = db.list_active_sources()
    if not sources:
        await event.respond("Hozircha manba kanal yo'q.", buttons=MAIN_MENU)
        return
    buttons = [
        [Button.inline(f"O'chirish: @{s['username']}", f"rm:{s['username']}".encode())]
        for s in sources
    ]
    buttons.append([Button.inline("Orqaga", b"menu")])
    await event.respond("Manba kanallar:", buttons=buttons)


@bot_client.on(events.CallbackQuery(pattern=rb"^rm:"))
async def cb_remove(event):
    if not is_admin(event.sender_id):
        return
    username = event.data.decode().split(":", 1)[1]
    db.remove_source_channel(username)
    await event.answer(f"@{username} o'chirildi")
    await event.respond(f"@{username} o'chirildi.", buttons=MAIN_MENU)


@bot_client.on(events.CallbackQuery(data=b"stats"))
async def cb_stats(event):
    if not is_admin(event.sender_id):
        return
    n_sources, n_posted = db.get_stats()
    await event.answer()
    await event.respond(
        f"Manba kanallar: {n_sources}\nJoylangan postlar: {n_posted}", buttons=MAIN_MENU
    )


@bot_client.on(events.CallbackQuery(data=b"menu"))
async def cb_menu(event):
    if not is_admin(event.sender_id):
        return
    await event.answer()
    await event.respond("Nukus Jumis Agregator Bot", buttons=MAIN_MENU)


@bot_client.on(events.NewMessage())
async def handle_admin_text(event):
    """Tugma emas, oddiy yozilgan xabarlar shu yerda ishlanadi:
    kanal qo'shish uchun forward kutilayotgan bo'lsa — shuni, aks holda
    har qanday savolni Claude'ga yuborib javobini qaytaradi."""
    if not is_admin(event.sender_id):
        return
    if event.raw_text and event.raw_text.startswith("/start"):
        return  # /start allaqachon yuqorida ishlanadi

    if event.sender_id in pending_add:
        username = parse_username(event.raw_text)
        if not username:
            fwd = event.message.forward
            if not fwd:
                await event.respond(
                    "Kanal havolasini (https://t.me/kanal yoki @kanal) yuboring "
                    "yoki kanaldan postni forward qiling."
                )
                return
            try:
                chat = await fwd.get_chat()
            except Exception:
                chat = None
            username = getattr(chat, "username", None)
        if not username:
            await event.respond(
                "Kanalni aniqlab bo'lmadi. Forward cheklangan bo'lsa, kanal havolasini "
                "(https://t.me/kanal) yoki @username ni yozib yuboring. "
                "Yopiq (username'siz) kanallarni qo'shib bo'lmaydi."
            )
            return

        pending_add.discard(event.sender_id)
        try:
            await user_client(JoinChannelRequest(username))
        except UserAlreadyParticipantError:
            pass
        except ChannelPrivateError:
            await event.respond(f"@{username} — yopiq kanal, qo'sha olmadim.", buttons=MAIN_MENU)
            return
        except Exception as e:
            await event.respond(f"Xatolik: {e}", buttons=MAIN_MENU)
            return

        if db.add_source_channel(username):
            await event.respond(f"@{username} manba sifatida qo'shildi.", buttons=MAIN_MENU)
        else:
            await event.respond(f"@{username} allaqachon ro'yxatda.", buttons=MAIN_MENU)
        return

    # tugma yoki buyruq bo'lmagan har qanday boshqa yozuv — Claude'ga boradi
    reply = await ask_claude(event.raw_text or "")
    await event.respond(reply)


# ---------------------------------------------------------------------------
# MONITOR (user_client orqali) — manba kanallardagi yangi postlarni kuzatadi
# ---------------------------------------------------------------------------

@user_client.on(events.NewMessage())
async def handle_new_message(event):
    chat = await event.get_chat()
    username = getattr(chat, "username", None)
    if not username or not db.is_active_source(username):
        return

    text = event.message.message or ""
    ok, reason = prefilter(text)
    if not ok:
        logger.info("O'tkazib yuborildi (@%s): %s", username, reason)
        return
    if not await classify_is_job(text):
        return

    norm = normalize_text(text)
    if not norm:
        return
    h = content_hash(norm)
    if db.is_duplicate(h):
        logger.info("Dublikat o'tkazib yuborildi: @%s", username)
        return

    # dublikat tekshiruvi asl matn bo'yicha o'tdi; endi qoraqalpoqchaga tarjima
    out_text = await to_karakalpak(text)

    try:
        if event.message.media:
            if len(out_text) <= 1024:
                await bot_client.send_file(
                    config.DEST_CHANNEL, event.message.media, caption=out_text
                )
            else:
                # Telegram caption limiti 1024 belgi: uzun matn alohida xabar bo'ladi
                await bot_client.send_file(config.DEST_CHANNEL, event.message.media)
                await bot_client.send_message(config.DEST_CHANNEL, out_text)
        else:
            await bot_client.send_message(config.DEST_CHANNEL, out_text)
        db.save_hash(h, username)
        logger.info("Yangi post joylandi: @%s", username)
    except Exception:
        logger.exception("Postni joylashda xatolik: @%s", username)
        if event.message.media and out_text.strip():
            # himoyalangan kanal mediasi ko'chmasa — kamida matnni joylaymiz
            try:
                await bot_client.send_message(config.DEST_CHANNEL, out_text)
                db.save_hash(h, username)
                logger.info("Media'siz (faqat matn) joylandi: @%s", username)
            except Exception:
                logger.exception("Matnni ham joylab bo'lmadi: @%s", username)


async def main():
    if not config.API_ID or not config.API_HASH or not config.SESSION_STRING:
        raise SystemExit(
            "API_ID / API_HASH / SESSION_STRING sozlanmagan. "
            "Avval session_login.py skriptini ishga tushiring."
        )
    if not config.BOT_TOKEN:
        raise SystemExit("BOT_TOKEN sozlanmagan.")
    if not config.DEST_CHANNEL:
        raise SystemExit("DEST_CHANNEL sozlanmagan.")

    db.init_db()
    await bot_client.start(bot_token=config.BOT_TOKEN)
    await user_client.start()
    logger.info("Bot ishga tushdi.")

    await asyncio.gather(
        bot_client.run_until_disconnected(),
        user_client.run_until_disconnected(),
    )


if __name__ == "__main__":
    asyncio.run(main())
