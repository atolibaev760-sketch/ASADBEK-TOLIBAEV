# ============================================================
# TG ADS SHIELD PRO — MULTI API MANAGER
# Python 3.10+
# python-telegram-bot==21.10
# telead==0.1.1
# ============================================================

import os
import time
import sqlite3
import asyncio
import logging
import math
import contextlib

from datetime import datetime, timezone

from telegram import (
    Update,
    ReplyKeyboardMarkup,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)

from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

from telead import Client


BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("TG_ADS_SHIELD")

# Bitta eski ADMIN_ID yoki vergul bilan ajratilgan ADMIN_IDS (10 tagacha).
def load_admin_ids():
    raw = os.getenv("ADMIN_IDS", "").strip()
    values = [x.strip() for x in raw.split(",") if x.strip()]
    if not values:
        legacy = os.getenv("ADMIN_ID", "").strip()
        values = [legacy] if legacy else []
    result = set()
    for value in values:
        try:
            user_id = int(value)
            if user_id > 0:
                result.add(user_id)
        except ValueError:
            log.warning("ADMIN_IDS ichida noto‘g‘ri ID bor: %s", value)
    if len(result) > 10:
        raise RuntimeError("Ko‘pi bilan 10 ta administrator ID kiritish mumkin.")
    return result

ADMIN_IDS = load_admin_ids()
ADMIN_ID = next(iter(ADMIN_IDS), 0)  # Eski kod bilan moslik uchun.
DB_PATH = os.getenv("DB_PATH", "/app/data/bot.db")

MENU = ReplyKeyboardMarkup(
    [
        ["📊 Bosh panel", "🛡 Firibgarlikdan himoya"],
        ["📣 Reklamalar", "💰 Hisob"],
        ["📜 Tarix", "⚙️ Sozlamalar"],
        ["⛔ FAVQULODDA TO‘XTATISH"],
    ],
    resize_keyboard=True,
)


# ============================================================
# DATABASE
# ============================================================

def db():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)

    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")

    return con


def table_columns(con, table):
    return {
        r["name"]
        for r in con.execute(
            f"PRAGMA table_info({table})"
        ).fetchall()
    }


def init_db():

    with db() as con:

        con.execute("""
            CREATE TABLE IF NOT EXISTS config(
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS api_accounts(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                token TEXT NOT NULL UNIQUE,
                enabled INTEGER DEFAULT 1,
                created_at INTEGER DEFAULT 0,
                last_error TEXT DEFAULT ''
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS history(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts INTEGER NOT NULL,
                ad_id INTEGER,
                event TEXT NOT NULL,
                details TEXT DEFAULT ''
            )
        """)

        defaults = {
            "ads_token": "",
            "protection": "1",
            "traffic_limit": "45",
            "spike_multiplier": "1.0",
            "pause_minutes": "10",
            "check_seconds": "10",
            "stats_minutes": "5",
            "auto_resume": "1",
            "alerts": "1",
            "emergency_stop": "0",
        }

        for key, value in defaults.items():
            con.execute(
                "INSERT OR IGNORE INTO config VALUES(?,?)",
                (key, value),
            )

        exists = con.execute("""
            SELECT 1 FROM sqlite_master
            WHERE type='table' AND name='ads'
        """).fetchone()

        if not exists:

            con.execute("""
                CREATE TABLE ads(
                    ad_id INTEGER NOT NULL,
                    api_id INTEGER NOT NULL,
                    title TEXT DEFAULT '',
                    enabled INTEGER DEFAULT 1,
                    bot_paused INTEGER DEFAULT 0,
                    paused_until INTEGER DEFAULT 0,
                    last_views INTEGER DEFAULT 0,
                    last_snapshot_at INTEGER DEFAULT 0,
                    last_spent_budget REAL DEFAULT 0,
                    last_error TEXT DEFAULT '',
                    PRIMARY KEY(ad_id,api_id)
                )
            """)

        else:

            cols = table_columns(con, "ads")

            additions = {
                "api_id": "INTEGER DEFAULT 1",
                "title": "TEXT DEFAULT ''",
                "enabled": "INTEGER DEFAULT 1",
                "bot_paused": "INTEGER DEFAULT 0",
                "paused_until": "INTEGER DEFAULT 0",
                "last_views": "INTEGER DEFAULT 0",
                "last_snapshot_at": "INTEGER DEFAULT 0",
                "last_spent_budget": "REAL DEFAULT 0",
                "last_error": "TEXT DEFAULT ''",
            }

            for col, definition in additions.items():
                if col not in cols:
                    con.execute(
                        f"ALTER TABLE ads ADD COLUMN {col} {definition}"
                    )

            pk_rows = con.execute(
                "PRAGMA table_info(ads)"
            ).fetchall()

            pk_cols = [
                r["name"]
                for r in sorted(pk_rows, key=lambda x: x["pk"])
                if r["pk"]
            ]

            if pk_cols != ["ad_id", "api_id"]:

                con.execute(
                    "ALTER TABLE ads RENAME TO ads_legacy_migration"
                )

                con.execute("""
                    CREATE TABLE ads(
                        ad_id INTEGER NOT NULL,
                        api_id INTEGER NOT NULL,
                        title TEXT DEFAULT '',
                        enabled INTEGER DEFAULT 1,
                        bot_paused INTEGER DEFAULT 0,
                        paused_until INTEGER DEFAULT 0,
                        last_views INTEGER DEFAULT 0,
                        last_snapshot_at INTEGER DEFAULT 0,
                        last_spent_budget REAL DEFAULT 0,
                        last_error TEXT DEFAULT '',
                        PRIMARY KEY(ad_id,api_id)
                    )
                """)

                con.execute("""
                    INSERT OR REPLACE INTO ads(
                        ad_id,api_id,title,enabled,bot_paused,
                        paused_until,last_views,last_snapshot_at,
                        last_spent_budget,last_error
                    )
                    SELECT
                        ad_id,
                        COALESCE(api_id,1),
                        COALESCE(title,''),
                        COALESCE(enabled,1),
                        COALESCE(bot_paused,0),
                        COALESCE(paused_until,0),
                        COALESCE(last_views,0),
                        COALESCE(last_snapshot_at,0),
                        COALESCE(last_spent_budget,0),
                        COALESCE(last_error,'')
                    FROM ads_legacy_migration
                """)

                con.execute(
                    "DROP TABLE ads_legacy_migration"
                )

        con.execute("""
            CREATE TABLE IF NOT EXISTS api_settings(
                api_id INTEGER PRIMARY KEY,
                traffic_limit INTEGER,
                stats_minutes INTEGER,
                spike_multiplier REAL,
                pause_minutes INTEGER,
                check_seconds INTEGER
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS view_samples(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                api_id INTEGER NOT NULL,
                ad_id INTEGER NOT NULL,
                ts INTEGER NOT NULL,
                views INTEGER NOT NULL
            )
        """)

        con.execute("""
            CREATE INDEX IF NOT EXISTS idx_samples_ad_time
            ON view_samples(api_id,ad_id,ts)
        """)

        old = con.execute("""
            SELECT value FROM config
            WHERE key='ads_token'
        """).fetchone()

        if old and old["value"]:

            con.execute("""
                INSERT OR IGNORE INTO api_accounts(
                    name,token,enabled,created_at
                )
                VALUES(?,?,1,?)
            """, (
                "Old API",
                old["value"],
                int(time.time()),
            ))

        first = con.execute("""
            SELECT id FROM api_accounts
            ORDER BY id LIMIT 1
        """).fetchone()

        if first:
            con.execute("""
                UPDATE ads
                SET api_id=?
                WHERE api_id IS NULL OR api_id=0
            """, (first["id"],))


def cfg(key, default=""):

    with db() as con:
        row = con.execute(
            "SELECT value FROM config WHERE key=?",
            (key,),
        ).fetchone()

    return row["value"] if row else default


def set_cfg(key, value):

    with db() as con:
        con.execute("""
            INSERT INTO config(key,value)
            VALUES(?,?)
            ON CONFLICT(key)
            DO UPDATE SET value=excluded.value
        """, (key, str(value)))


def get_api_settings(api_id):

    with db() as con:
        row = con.execute("""
            SELECT * FROM api_settings
            WHERE api_id=?
        """, (api_id,)).fetchone()

    return {
        "traffic_limit": int(
            row["traffic_limit"]
            if row and row["traffic_limit"] is not None
            else cfg("traffic_limit", "45")
        ),
        "stats_minutes": int(
            row["stats_minutes"]
            if row and row["stats_minutes"] is not None
            else cfg("stats_minutes", "5")
        ),
        "spike_multiplier": float(
            row["spike_multiplier"]
            if row and row["spike_multiplier"] is not None
            else cfg("spike_multiplier", "1.0")
        ),
        "pause_minutes": int(
            row["pause_minutes"]
            if row and row["pause_minutes"] is not None
            else cfg("pause_minutes", "10")
        ),
        "check_seconds": int(
            row["check_seconds"]
            if row and row["check_seconds"] is not None
            else cfg("check_seconds", "10")
        ),
    }


def set_api_setting(api_id, key, value):

    allowed = {
        "traffic_limit",
        "stats_minutes",
        "spike_multiplier",
        "pause_minutes",
        "check_seconds",
    }

    if key not in allowed:
        raise ValueError("Noto‘g‘ri sozlama")

    with db() as con:

        con.execute("""
            INSERT OR IGNORE INTO api_settings(api_id)
            VALUES(?)
        """, (api_id,))

        con.execute(
            f"UPDATE api_settings SET {key}=? WHERE api_id=?",
            (value, api_id),
        )


def log_event(ad_id, event, details=""):

    with db() as con:
        con.execute("""
            INSERT INTO history(ts,ad_id,event,details)
            VALUES(?,?,?,?)
        """, (
            int(time.time()),
            ad_id,
            event,
            str(details)[:1000],
        ))


def accounts():

    with db() as con:
        return con.execute("""
            SELECT * FROM api_accounts
            WHERE enabled=1
            ORDER BY id
        """).fetchall()


def get_account(api_id):

    with db() as con:
        return con.execute("""
            SELECT * FROM api_accounts
            WHERE id=? AND enabled=1
        """, (api_id,)).fetchone()


def ads_rows():

    with db() as con:
        return con.execute("""
            SELECT * FROM ads
            WHERE enabled=1
            ORDER BY api_id,ad_id
        """).fetchall()


def api_client(api_id, fast=False):

    account = get_account(api_id)

    if not account:
        raise RuntimeError("API hisobi topilmadi.")

    return Client(
        account["token"],
        timeout=8 if fast else 25,
        max_retries=0 if fast else 2,
    )


async def safe_api(func, *args, **kwargs):
    return await asyncio.to_thread(func, *args, **kwargs)


def fmt_time(ts):

    return datetime.fromtimestamp(
        ts, timezone.utc
    ).astimezone().strftime("%d.%m.%Y %H:%M:%S")


def is_admin(update):
    return bool(
        update.effective_user
        and update.effective_user.id in ADMIN_IDS
    )


async def notify_admins(app, message):
    """Xabarni barcha administratorlarga yuboradi."""
    for admin_id in ADMIN_IDS:
        try:
            await app.bot.send_message(chat_id=admin_id, text=message)
        except Exception:
            log.exception("Administratorga xabar yuborilmadi: %s", admin_id)


async def deny(update):

    if update.effective_message:
        await update.effective_message.reply_text(
            "⛔ Ruxsat yo‘q."
        )


def yesno(key):
    return "🟢 YOQILGAN" if cfg(key, "0") == "1" else "🔴 O‘CHIRILGAN"


# ============================================================
# SETTINGS
# ============================================================

def settings_keyboard():

    return InlineKeyboardMarkup([

        [InlineKeyboardButton(
            "🔑 API boshqaruvi",
            callback_data="api_manager"
        )],

        [
            InlineKeyboardButton(
                "🛡 Himoya",
                callback_data="toggle:protection"
            ),
            InlineKeyboardButton(
                "🔔 Bildirishnomalar",
                callback_data="toggle:alerts"
            ),
        ],

        [InlineKeyboardButton(
            "🔄 Avtomatik yoqish",
            callback_data="toggle:auto_resume"
        )],

        [
            InlineKeyboardButton(
                "🌐 Umumiy ko‘rish limiti",
                callback_data="set:traffic_limit"
            ),
            InlineKeyboardButton(
                "📈 Keskin o‘sish koeffitsiyenti",
                callback_data="set:spike_multiplier"
            ),
        ],

        [
            InlineKeyboardButton(
                "⏸ Pauza vaqti",
                callback_data="set:pause_minutes"
            ),
            InlineKeyboardButton(
                "⏱ Tekshirish oralig‘i",
                callback_data="set:check_seconds"
            ),
        ],

        [InlineKeyboardButton(
            "🪟 Hisoblash oynasi (daqiqa)",
            callback_data="set:stats_minutes"
        )],

        [InlineKeyboardButton(
            "🔧 API bo‘yicha alohida sozlamalar",
            callback_data="api_settings"
        )],

        [
            InlineKeyboardButton(
                "➕ Reklama qo‘shish",
                callback_data="add_ad"
            ),
            InlineKeyboardButton(
                "🗑 Reklamani olib tashlash",
                callback_data="remove_ad"
            ),
        ],

        [InlineKeyboardButton(
            "⬅️ Menyu",
            callback_data="main_menu"
        )],
    ])


def settings_text():

    return (
        "⚙️ TG ADS SHIELD PRO\n\n"
        f"API hisoblari: {len(accounts())}\n"
        f"Himoya: {yesno('protection')}\n"
        f"Umumiy limit: {cfg('traffic_limit','45')} ta ko‘rish\n"
        f"Hisoblash oynasi: {cfg('stats_minutes','5')} daqiqa\n"
        f"O‘sish koeffitsiyenti: {cfg('spike_multiplier','1.0')}x\n"
        f"Pauza: {cfg('pause_minutes','10')} daqiqa\n"
        f"Tekshirish: har {cfg('check_seconds','10')} soniyada\n"
        f"Avtomatik yoqish: {yesno('auto_resume')}\n"
        f"Bildirishnomalar: {yesno('alerts')}\n"
        f"Favqulodda to‘xtatish: {yesno('emergency_stop')}"
    )


async def show_settings(target):

    await target.reply_text(
        settings_text(),
        reply_markup=settings_keyboard(),
    )


# ============================================================
# API MANAGER
# ============================================================

def api_manager_keyboard():

    buttons = [[InlineKeyboardButton(
        "➕ Add API Account",
        callback_data="api_add"
    )]]

    for a in accounts():

        buttons.append([InlineKeyboardButton(
            f"🔑 {a['name']} (#{a['id']})",
            callback_data=f"api_view:{a['id']}"
        )])

    buttons += [
        [InlineKeyboardButton(
            "🧪 Barcha APIni tekshirish",
            callback_data="api_test_all"
        )],
        [InlineKeyboardButton(
            "⬅️ Sozlamalar",
            callback_data="back_settings"
        )],
    ]

    return InlineKeyboardMarkup(buttons)


async def show_api_manager(target):

    await target.reply_text(
        f"🔑 KO‘P API BOSHQARUVI\n\nJami API hisobi: {len(accounts())}",
        reply_markup=api_manager_keyboard(),
    )


async def api_test(api_id):

    client = api_client(api_id)

    account = await safe_api(
        client.get_current_account
    )

    ads = await safe_api(
        lambda: list(client.iter_ads())
    )

    return account, ads


async def test_all_apis(target):

    await target.reply_text(
        "⏳ Barcha API tekshirilmoqda..."
    )

    results = []

    for a in accounts():

        try:

            acc, ads = await api_test(a["id"])

            results.append(
                f"🟢 {a['name']} (#{a['id']})\n"
                f"Hisob nomi: {getattr(acc,'title','?')}\n"
                f"Qolgan mablag‘: {getattr(acc,'remaining_budget','?')}\n"
                f"Reklamalar soni: {len(ads)}"
            )

            with db() as con:
                con.execute("""
                    UPDATE api_accounts
                    SET last_error=''
                    WHERE id=?
                """, (a["id"],))

        except Exception as e:

            results.append(
                f"🔴 {a['name']}\n"
                f"{type(e).__name__}: {e}"
            )

            with db() as con:
                con.execute("""
                    UPDATE api_accounts
                    SET last_error=?
                    WHERE id=?
                """, (str(e)[:500], a["id"]))

    await target.reply_text(
        "\n\n".join(results) if results else "API yo‘q."
    )


# ============================================================
# CAMPAIGNS
# ============================================================

async def add_ad_by_id(target, api_id, ad_id):

    client = api_client(api_id)
    ad = await safe_api(client.get_ad, ad_id)

    if ad is None:
        await target.reply_text("Reklama topilmadi.")
        return

    with db() as con:

        con.execute("""
            INSERT INTO ads(ad_id,api_id,title,enabled)
            VALUES(?,?,?,1)
            ON CONFLICT(ad_id,api_id)
            DO UPDATE SET
                title=excluded.title,
                enabled=1
        """, (
            ad_id,
            api_id,
            getattr(ad, "title", ""),
        ))

    log_event(ad_id, "ADDED", f"API={api_id}")

    await target.reply_text(
        "🟢 REKLAMA KUZATUVGA QO‘SHILDI\n"
        f"API hisobi: {api_id}\n"
        f"Reklama ID: {ad_id}\n"
        f"Nomi: {getattr(ad,'title','')}\n"
        f"Ko‘rishlar: {getattr(ad,'views','?')}"
    )


async def campaigns(update, context):

    if not is_admin(update):
        return await deny(update)

    for a in accounts():

        try:

            client = api_client(a["id"])

            remote = await safe_api(
                lambda: list(client.iter_ads())
            )

            with db() as con:

                tracked = {
                    r["ad_id"]
                    for r in con.execute("""
                        SELECT ad_id FROM ads
                        WHERE api_id=? AND enabled=1
                    """, (a["id"],)).fetchall()
                }

            await update.effective_message.reply_text(
                f"📣 {a['name']} — API #{a['id']}"
            )

            for ad in remote[:30]:

                aid = int(getattr(ad, "ad_id"))

                action = "remove" if aid in tracked else "track"
                label = "🗑 Remove" if aid in tracked else "➕ Track"

                kb = InlineKeyboardMarkup([[
                    InlineKeyboardButton(
                        label,
                        callback_data=f'{action}:{a["id"]}:{aid}'
                    )
                ]])

                await update.effective_message.reply_text(
                    f"📣 {getattr(ad,'title','')}\n"
                    f"ID: {aid}\n"
                    f"Ko‘rishlar: {getattr(ad,'views','?')}\n"
                    f"Holati: {getattr(ad,'status','?')}",
                    reply_markup=kb,
                )

        except Exception as e:

            await update.effective_message.reply_text(
                f"🔴 {a['name']}: {type(e).__name__}: {e}"
            )


# ============================================================
# BALANCE
# ============================================================

async def balance(update, context):

    if not is_admin(update):
        return await deny(update)

    for a in accounts():

        try:

            client = api_client(a["id"])

            data = await safe_api(
                client.get_current_account
            )

            await update.effective_message.reply_text(
                f"💰 {a['name']}\n"
                f"Hisob nomi: {getattr(data,'title','?')}\n"
                f"Qolgan mablag‘: {getattr(data,'remaining_budget','?')}"
            )

        except Exception as e:

            await update.effective_message.reply_text(
                f"🔴 {a['name']}: {e}"
            )


# ============================================================
# DASHBOARD
# ============================================================

async def dashboard(update, context):

    if not is_admin(update):
        return await deny(update)

    rows = ads_rows()

    paused = sum(
        bool(r["bot_paused"])
        for r in rows
    )

    await update.effective_message.reply_text(
        "📊 BOSH PANEL\n\n"
        f"API hisoblari: {len(accounts())}\n"
        f"Reklamalar: {len(rows)}\n"
        f"Pauzadagi reklamalar: {paused}\n"
        f"Himoya: {yesno('protection')}\n"
        f"Favqulodda to‘xtatish: {yesno('emergency_stop')}\n"
        f"Umumiy limit: {cfg('traffic_limit','45')} / "
        f"{cfg('stats_minutes','5')} daqiqa\n"
        f"O‘sish koeffitsiyenti: {cfg('spike_multiplier','1.0')}x"
    )


async def antifraud(update, context):

    if not is_admin(update):
        return await deny(update)

    await update.effective_message.reply_text(
        "🛡 FIRIBGAR TRAFIKDAN HIMOYA\n\n"
        f"Himoya: {yesno('protection')}\n"
        f"Umumiy limit: {cfg('traffic_limit','45')} ta ko‘rish\n"
        f"Hisoblash oynasi: {cfg('stats_minutes','5')} daqiqa\n"
        f"O‘sish koeffitsiyenti: {cfg('spike_multiplier','1.0')}x\n"
        f"Pauza: {cfg('pause_minutes','10')} daqiqa\n"
        f"Tekshirish: har {cfg('check_seconds','10')} soniyada\n"
        "Har bir API uchun limit va vaqtlarni alohida sozlash mumkin."
    )


async def history(update, context):

    if not is_admin(update):
        return await deny(update)

    with db() as con:
        rows = con.execute("""
            SELECT * FROM history
            ORDER BY id DESC LIMIT 15
        """).fetchall()

    if not rows:
        return await update.effective_message.reply_text(
            "Tarix hozircha bo‘sh."
        )

    lines = ["📜 TARIX"]

    for r in rows:

        lines.append(
            f"\n{fmt_time(r['ts'])}\n"
            f"Ad: {r['ad_id'] or '-'}\n"
            f"{r['event']}\n"
            f"{r['details']}"
        )

    await update.effective_message.reply_text(
        "\n".join(lines)[:3900]
    )


# ============================================================
# EMERGENCY STOP
# ============================================================

async def stopall(update, context):

    if not is_admin(update):
        return await deny(update)

    set_cfg("emergency_stop", "1")
    set_cfg("protection", "0")

    results = []

    for r in ads_rows():

        try:

            client = api_client(r["api_id"])

            await safe_api(
                client.pause_ad,
                r["ad_id"]
            )

            with db() as con:
                con.execute("""
                    UPDATE ads
                    SET bot_paused=1,paused_until=0
                    WHERE ad_id=? AND api_id=?
                """, (r["ad_id"], r["api_id"]))

            results.append(
                f"🟢 API {r['api_id']} / Ad {r['ad_id']}: PAUSE"
            )

            log_event(
                r["ad_id"],
                "EMERGENCY_PAUSE",
                f"API={r['api_id']}"
            )

        except Exception as e:

            results.append(
                f"🔴 API {r['api_id']} / Ad {r['ad_id']}: {e}"
            )

    await update.effective_message.reply_text(
        "⛔ EMERGENCY STOP FAOL\n\n"
        + ("\n".join(results) if results else "Kuzatuvdagi reklama yo‘q.")
    )


# ============================================================
# MONITORING
# ============================================================

async def monitor_loop(app):
    """Har bir reklama uchun oxirgi belgilangan vaqt oynasidagi ko‘rishlar o‘sishini tekshiradi."""
    log.info("Anti-fraud kuzatuvi ishga tushdi")

    while True:
        started = time.monotonic()
        global_check = int(cfg("check_seconds", "10"))
        # API uchun alohida tekshiruv oralig‘i berilgan bo‘lsa, eng tezkor interval olinadi.
        intervals = [global_check]
        for tracked in ads_rows():
            try:
                intervals.append(get_api_settings(int(tracked["api_id"]))["check_seconds"])
            except Exception:
                pass
        next_sleep = max(1, min(intervals))

        try:
            if cfg("protection", "1") == "1" and cfg("emergency_stop", "0") != "1":
                now = int(time.time())

                for row in ads_rows():
                    api_id = int(row["api_id"])
                    ad_id = int(row["ad_id"])

                    try:
                        client = api_client(api_id, fast=True)
                        api_cfg = get_api_settings(api_id)

                        # Avval bot pauza qilgan reklamani belgilangan vaqtda tiklash.
                        if row["bot_paused"]:
                            if (cfg("auto_resume", "1") == "1"
                                    and row["paused_until"]
                                    and now >= int(row["paused_until"])):
                                await safe_api(client.resume_ad, ad_id)
                                with db() as con:
                                    con.execute("""UPDATE ads
                                        SET bot_paused=0, paused_until=0, last_error=''
                                        WHERE ad_id=? AND api_id=?""", (ad_id, api_id))
                                log_event(ad_id, "AUTO_RESUMED", f"API={api_id}")
                                if cfg("alerts", "1") == "1":
                                    await notify_admins(
                                        app,
                                        f"🟢 Reklama qayta yoqildi\nAPI: {api_id}\nReklama: {ad_id}"
                                    )
                            continue

                        ad = await safe_api(client.get_ad, ad_id)
                        if ad is None:
                            continue

                        views = max(0, int(getattr(ad, "views", 0) or 0))
                        spent = float(getattr(ad, "spent_budget", 0) or 0)
                        window_seconds = int(api_cfg["stats_minutes"]) * 60
                        cutoff = now - window_seconds

                        with db() as con:
                            # Joriy o‘lchovni saqlaymiz.
                            con.execute("""INSERT INTO view_samples(api_id,ad_id,ts,views)
                                VALUES(?,?,?,?)""", (api_id, ad_id, now, views))

                            # Oyna chegarasidan keyingi eng birinchi o‘lchovni olamiz.
                            # Bu 5 daqiqadan eski trafikni hisobga qo‘shib yubormaydi.
                            # Qisqa vaqtga mutanosib chegara yasalmaydi: 45 degani 45.
                            baseline = con.execute("""SELECT ts, views FROM view_samples
                                WHERE api_id=? AND ad_id=? AND ts>=? AND ts<?
                                ORDER BY ts ASC LIMIT 1""",
                                (api_id, ad_id, cutoff, now)).fetchone()

                            # Yangi kuzatuvga qo‘shilgan reklama uchun to‘liq oyna
                            # hali to‘lmagan bo‘lsa, kuzatuv boshlangan ilk o‘lchovdan
                            # sanaymiz. Eski, oynadan tashqaridagi tarixdan sanamaymiz.
                            if not baseline:
                                first_sample = con.execute("""SELECT ts, views FROM view_samples
                                    WHERE api_id=? AND ad_id=? AND ts<?
                                    ORDER BY ts ASC LIMIT 1""",
                                    (api_id, ad_id, now)).fetchone()
                                if first_sample and int(first_sample["ts"]) > cutoff:
                                    baseline = first_sample

                            con.execute("""DELETE FROM view_samples
                                WHERE api_id=? AND ad_id=? AND ts<?""",
                                (api_id, ad_id, now - max(3600, window_seconds * 3)))

                            con.execute("""UPDATE ads SET last_views=?, last_snapshot_at=?,
                                last_spent_budget=?, last_error=''
                                WHERE ad_id=? AND api_id=?""",
                                (views, now, spent, ad_id, api_id))

                        # Botda ushbu oynaga tegishli boshlang‘ich o‘lchov bo‘lmasa,
                        # yetarli tarix yig‘ilguncha qaror chiqarmaymiz.
                        if not baseline:
                            continue

                        delta = max(0, views - int(baseline["views"]))
                        elapsed = max(0, now - int(baseline["ts"]))
                        limit = int(api_cfg["traffic_limit"])
                        multiplier = float(api_cfg["spike_multiplier"])
                        threshold = max(1, math.ceil(limit * multiplier))

                        if delta >= threshold:
                            reason = (
                                f"Oyna: {api_cfg['stats_minutes']} daqiqa; "
                                f"yangi ko‘rishlar: {delta}; chegara: {threshold}; "
                                f"o‘tgan vaqt: {elapsed} soniya"
                            )

                            # API'ga pauza buyrug‘i yuboriladi. Faqat muvaffaqiyatli
                            # javobdan keyin mahalliy bazada pauza deb belgilanadi.
                            await safe_api(client.pause_ad, ad_id)
                            until = int(time.time()) + int(api_cfg["pause_minutes"]) * 60

                            with db() as con:
                                con.execute("""UPDATE ads SET bot_paused=1, paused_until=?
                                    WHERE ad_id=? AND api_id=?""", (until, ad_id, api_id))

                            log_event(ad_id, "AUTO_PAUSED", f"API={api_id}; {reason}")
                            if cfg("alerts", "1") == "1":
                                await notify_admins(
                                    app,
                                    "🚨 SHUBHALI TRAFIK ANIQLANDI!\n\n"
                                    f"API: {api_id}\nReklama: {ad_id}\n"
                                    f"{reason}\n"
                                    f"Reklama {api_cfg['pause_minutes']} daqiqaga pauza qilindi.\n"
                                    f"Tiklash vaqti: {fmt_time(until)}"
                                )

                    except Exception as e:
                        log.exception("API %s reklama %s kuzatuv xatosi", api_id, ad_id)
                        with db() as con:
                            con.execute("""UPDATE ads SET last_error=?
                                WHERE ad_id=? AND api_id=?""",
                                (f"{type(e).__name__}: {e}"[:500], ad_id, api_id))
                        log_event(ad_id, "MONITOR_ERROR", f"API={api_id}; {type(e).__name__}: {e}")
                        if cfg("alerts", "1") == "1":
                            try:
                                await notify_admins(
                                    app,
                                    f"⚠️ Kuzatuv xatosi\nAPI: {api_id}\nReklama: {ad_id}\n{type(e).__name__}: {e}"
                                )
                            except Exception:
                                pass

        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Kuzatuv siklida xato")

        elapsed = time.monotonic() - started
        await asyncio.sleep(max(0.2, next_sleep - elapsed))


async def post_init(app):
    """Telegram ilovasi ishga tushganda bitta monitoring vazifasini boshlaydi."""
    task = app.bot_data.get("monitor_task")
    if task and not task.done():
        log.warning("Monitoring vazifasi allaqachon ishlayapti.")
        return

    app.bot_data["monitor_task"] = asyncio.create_task(
        monitor_loop(app),
        name="multi-api-monitor"
    )


async def post_shutdown(app):
    """Bot to‘xtaganda monitoring vazifasini ham tartibli yakunlaydi."""
    task = app.bot_data.get("monitor_task")
    if task and not task.done():
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    app.bot_data.pop("monitor_task", None)


# ============================================================
# CALLBACKS
# ============================================================

async def callback_handler(update, context):

    q = update.callback_query

    if not is_admin(update):
        await q.answer("Ruxsat yo‘q", show_alert=True)
        return

    await q.answer()

    data = q.data or ""

    if data == "main_menu":

        await q.message.reply_text(
            "Asosiy menyu.",
            reply_markup=MENU
        )
        return

    if data == "api_manager":

        await show_api_manager(q.message)
        return

    if data == "api_add":

        context.user_data["awaiting"] = "api_name"

        await q.message.reply_text(
            "Yangi API hisobiga nom yuboring."
        )
        return

    if data.startswith("api_view:"):

        api_id = int(data.split(":")[1])
        a = get_account(api_id)

        if not a:
            await q.message.reply_text("API hisobi topilmadi.")
            return

        kb = InlineKeyboardMarkup([

            [InlineKeyboardButton(
                "🧪 APIni tekshirish",
                callback_data=f"api_test:{api_id}"
            )],

            [InlineKeyboardButton(
                "🔄 Tokenni yangilash",
                callback_data=f"api_update:{api_id}"
            )],

            [InlineKeyboardButton(
                "✏️ Nomini o‘zgartirish",
                callback_data=f"api_rename:{api_id}"
            )],

            [InlineKeyboardButton(
                "🗑 APIni o‘chirish",
                callback_data=f"api_delete:{api_id}"
            )],

            [InlineKeyboardButton(
                "⬅️ Orqaga",
                callback_data="api_manager"
            )],
        ])

        await q.message.reply_text(
            f"🔑 {a['name']}\n"
            f"API raqami: {api_id}\n"
            f"Holat: FAOL\n"
            f"Xato: {a['last_error'] or 'Yo‘q'}",
            reply_markup=kb
        )
        return

    if data == "api_test_all":

        await test_all_apis(q.message)
        return

    if data.startswith("api_test:"):

        api_id = int(data.split(":")[1])

        try:

            a, ads = await api_test(api_id)

            await q.message.reply_text(
                "🟢 API ISHLAYAPTI\n\n"
                f"Hisob nomi: {getattr(a,'title','?')}\n"
                f"Qolgan mablag‘: {getattr(a,'remaining_budget','?')}\n"
                f"Reklamalar soni: {len(ads)}"
            )

        except Exception as e:

            await q.message.reply_text(
                f"🔴 API ERROR\n{type(e).__name__}: {e}"
            )

        return

    if data.startswith("api_update:"):

        api_id = int(data.split(":")[1])

        context.user_data.update(
            awaiting="api_token",
            api_id=api_id
        )

        await q.message.reply_text(
            "Yangi API tokenini yuboring."
        )
        return

    if data.startswith("api_rename:"):

        api_id = int(data.split(":")[1])

        context.user_data.update(
            awaiting="api_rename",
            api_id=api_id
        )

        await q.message.reply_text(
            "Yangi API nomini yuboring."
        )
        return

    if data.startswith("api_delete:"):

        api_id = int(data.split(":")[1])

        context.user_data.update(
            awaiting="api_delete_confirm",
            api_id=api_id
        )

        await q.message.reply_text(
            "O‘chirishni tasdiqlash uchun DELETE deb yuboring."
        )
        return

    # API SETTINGS

    if data == "api_settings":

        buttons = [
            [InlineKeyboardButton(
                f"{a['name']} (#{a['id']})",
                callback_data=f"api_settings_view:{a['id']}"
            )]
            for a in accounts()
        ]

        buttons.append([
            InlineKeyboardButton(
                "⬅️ Sozlamalar",
                callback_data="back_settings"
            )
        ])

        await q.message.reply_text(
            "Qaysi API hisobining sozlamalarini o‘zgartirasiz?",
            reply_markup=InlineKeyboardMarkup(buttons)
        )
        return

    if data.startswith("api_settings_view:"):

        api_id = int(data.split(":")[1])
        s = get_api_settings(api_id)

        buttons = [

            [
                InlineKeyboardButton(
                    "Ko‘rish limiti",
                    callback_data=f"api_set:{api_id}:traffic_limit"
                ),
                InlineKeyboardButton(
                    "Hisoblash oynasi (daq.)",
                    callback_data=f"api_set:{api_id}:stats_minutes"
                ),
            ],

            [
                InlineKeyboardButton(
                    "Spike",
                    callback_data=f"api_set:{api_id}:spike_multiplier"
                ),
                InlineKeyboardButton(
                    "Pauza (daq.)",
                    callback_data=f"api_set:{api_id}:pause_minutes"
                ),
            ],

            [InlineKeyboardButton(
                "Tekshirish (soniya)",
                callback_data=f"api_set:{api_id}:check_seconds"
            )],

            [InlineKeyboardButton(
                "♻️ Umumiy sozlamalarga qaytish",
                callback_data=f"api_reset:{api_id}"
            )],

            [InlineKeyboardButton(
                "⬅️ API ro‘yxati",
                callback_data="api_settings"
            )],
        ]

        await q.message.reply_text(
            f"⚙️ API #{api_id} SOZLAMALARI\n"
            f"Ko‘rish limiti: {s['traffic_limit']} ta\n"
            f"Hisoblash oynasi: {s['stats_minutes']} daqiqa\n"
            f"O‘sish koeffitsiyenti: {s['spike_multiplier']}x\n"
            f"Pauza: {s['pause_minutes']} daqiqa\n"
            f"Tekshirish: har {s['check_seconds']} soniyada",
            reply_markup=InlineKeyboardMarkup(buttons)
        )
        return

    if data.startswith("api_set:"):

        _, api_id, key = data.split(":")

        context.user_data.update(
            awaiting="api_setting",
            api_id=int(api_id),
            setting_key=key
        )

        await q.message.reply_text(
            f"API #{api_id} uchun yangi qiymatni yuboring ({key}):"
        )
        return

    if data.startswith("api_reset:"):

        api_id = int(data.split(":")[1])

        with db() as con:
            con.execute(
                "DELETE FROM api_settings WHERE api_id=?",
                (api_id,)
            )

        await q.message.reply_text(
            "🟢 Ushbu API global sozlamalardan foydalanadi."
        )
        return

    # TOGGLES

    if data.startswith("toggle:"):

        key = data.split(":")[1]

        if key not in (
            "protection",
            "alerts",
            "auto_resume"
        ):
            return

        value = "0" if cfg(key, "0") == "1" else "1"

        set_cfg(key, value)

        if key == "protection" and value == "1":
            set_cfg("emergency_stop", "0")

        log_event(
            None,
            "SETTING_CHANGED",
            f"{key}={value}"
        )

        await show_settings(q.message)
        return

    # GLOBAL SETTINGS

    if data.startswith("set:"):

        key = data.split(":")[1]

        prompts = {
            "traffic_limit":
                "Umumiy limitni kiriting (masalan, 45). Belgilangan oynada shu miqdorga yetganda reklama pauza qilinadi:",

            "spike_multiplier":
                "O‘sish koeffitsiyentini kiriting. 1.0 = limitning o‘zi:",

            "pause_minutes":
                "Reklama necha daqiqaga pauza qilinsin? Masalan: 10:",

            "check_seconds":
                "Tekshirish oralig‘ini soniyada kiriting (5 dan 600 gacha). Masalan: 10:",

            "stats_minutes":
                "Ko‘rishlarni hisoblash oynasini daqiqada kiriting (1 dan 60 gacha). Masalan: 5:",
        }

        if key not in prompts:
            return

        context.user_data.update(
            awaiting=key
        )

        await q.message.reply_text(prompts[key])
        return

    # ADD CAMPAIGN

    if data == "add_ad":

        if not accounts():
            await q.message.reply_text("Avval API hisobini qo‘shing.")
            return

        buttons = [
            [InlineKeyboardButton(
                a["name"],
                callback_data=f"select_api:{a['id']}"
            )]
            for a in accounts()
        ]

        await q.message.reply_text(
            "Qaysi API orqali reklama qo‘shamiz?",
            reply_markup=InlineKeyboardMarkup(buttons)
        )
        return

    if data.startswith("select_api:"):

        context.user_data.update(
            awaiting="add_ad",
            selected_api=int(data.split(":")[1])
        )

        await q.message.reply_text(
            "Reklama ID raqamini yuboring."
        )
        return

    # REMOVE CAMPAIGN

    if data == "remove_ad":

        rows = ads_rows()

        buttons = [
            [InlineKeyboardButton(
                f"API {r['api_id']} — Ad {r['ad_id']}",
                callback_data=f"remove:{r['api_id']}:{r['ad_id']}"
            )]
            for r in rows
        ]

        await q.message.reply_text(
            "Kuzatuvdan olinadigan reklamani tanlang:",
            reply_markup=InlineKeyboardMarkup(buttons) if buttons else None
        )
        return

    if data.startswith("track:"):

        _, api_id, ad_id = data.split(":")

        try:
            await add_ad_by_id(
                q.message,
                int(api_id),
                int(ad_id)
            )

        except Exception as e:
            await q.message.reply_text(
                f"🔴 {type(e).__name__}: {e}"
            )

        return

    if data.startswith("remove:"):

        _, api_id, ad_id = data.split(":")

        with db() as con:
            con.execute("""
                UPDATE ads SET enabled=0
                WHERE api_id=? AND ad_id=?
            """, (int(api_id), int(ad_id)))

        log_event(
            int(ad_id),
            "REMOVED",
            f"API={api_id}"
        )

        await q.message.reply_text(
            "🟢 Reklama kuzatuvdan olib tashlandi."
        )
        return

    if data == "back_settings":

        await show_settings(q.message)
        return


# ============================================================
# TEXT INPUT
# ============================================================

async def text_handler(update, context):

    if not is_admin(update):
        return await deny(update)

    msg = (update.message.text or "").strip()
    awaiting = context.user_data.get("awaiting")

    if awaiting:

        if msg.lower() in (
            "cancel",
            "bekor",
            "bekor qilish"
        ):

            context.user_data.clear()

            await update.message.reply_text(
                "Amal bekor qilindi.",
                reply_markup=MENU
            )
            return

        # API NAME

        if awaiting == "api_name":

            if not 1 <= len(msg) <= 50:
                await update.message.reply_text(
                    "Nom 1-50 belgi bo‘lishi kerak."
                )
                return

            context.user_data.update(
                new_api_name=msg,
                awaiting="api_token"
            )

            await update.message.reply_text(
                "🔑 Telegram Ads API tokenini yuboring."
            )
            return

        # API TOKEN

        if awaiting == "api_token":

            if len(msg) < 10:
                await update.message.reply_text(
                    "Token juda qisqa."
                )
                return

            api_id = context.user_data.get("api_id")

            try:

                with db() as con:

                    if api_id:

                        con.execute("""
                            UPDATE api_accounts
                            SET token=?,last_error=''
                            WHERE id=?
                        """, (msg, api_id))

                        name = f"API #{api_id}"

                    else:

                        name = context.user_data.get(
                            "new_api_name",
                            "New API"
                        )

                        con.execute("""
                            INSERT INTO api_accounts(
                                name,token,enabled,created_at
                            )
                            VALUES(?,?,1,?)
                        """, (
                            name,
                            msg,
                            int(time.time())
                        ))

            except sqlite3.IntegrityError:

                await update.message.reply_text(
                    "Bu token allaqachon qo‘shilgan."
                )
                return

            context.user_data.clear()

            await update.message.reply_text(
                f"🔐 {name} tokeni saqlandi.",
                reply_markup=MENU
            )

            await show_api_manager(update.message)
            return

        # RENAME API

        if awaiting == "api_rename":

            api_id = context.user_data["api_id"]

            with db() as con:
                con.execute("""
                    UPDATE api_accounts SET name=?
                    WHERE id=?
                """, (msg[:50], api_id))

            context.user_data.clear()

            await update.message.reply_text(
                "🟢 Nom o‘zgartirildi."
            )

            await show_api_manager(update.message)
            return

        # DELETE API

        if awaiting == "api_delete_confirm":

            api_id = context.user_data["api_id"]

            if msg != "DELETE":
                await update.message.reply_text(
                    "O‘chirish uchun DELETE deb yozing."
                )
                return

            with db() as con:

                con.execute("""
                    UPDATE api_accounts SET enabled=0
                    WHERE id=?
                """, (api_id,))

                con.execute("""
                    UPDATE ads SET enabled=0
                    WHERE api_id=?
                """, (api_id,))

            log_event(
                None,
                "API_DISABLED",
                f"API={api_id}"
            )

            context.user_data.clear()

            await update.message.reply_text(
                "API hisobi o‘chirildi. Tarix ma’lumotlari saqlab qolindi."
            )

            await show_api_manager(update.message)
            return

        # ADD AD

        if awaiting == "add_ad":

            if not msg.isdigit():
                await update.message.reply_text(
                    "Reklama ID raqam bo‘lishi kerak."
                )
                return

            api_id = context.user_data.get("selected_api")

            context.user_data.clear()

            try:

                await add_ad_by_id(
                    update.message,
                    api_id,
                    int(msg)
                )

            except Exception as e:

                await update.message.reply_text(
                    f"🔴 {type(e).__name__}: {e}"
                )

            return

        # API-SPECIFIC SETTINGS

        if awaiting == "api_setting":

            key = context.user_data["setting_key"]
            api_id = context.user_data["api_id"]

            try:

                value = float(msg)
                if key != "spike_multiplier" and not value.is_integer():
                    raise ValueError("Butun son kiriting")

                ranges = {
                    "traffic_limit": (1, 10000000),
                    "stats_minutes": (1, 60),
                    "spike_multiplier": (0.1, 100),
                    "pause_minutes": (1, 1440),
                    "check_seconds": (5, 600),
                }

                lo, hi = ranges[key]

                if not lo <= value <= hi:
                    raise ValueError()

                value = (
                    round(value, 3)
                    if key == "spike_multiplier"
                    else int(value)
                )

                set_api_setting(
                    api_id,
                    key,
                    value
                )

                log_event(
                    None,
                    "API_SETTING_CHANGED",
                    f"API={api_id}; {key}={value}"
                )

                context.user_data.clear()

                await update.message.reply_text(
                    f"🟢 API #{api_id}: {key}={value} saqlandi."
                )

            except Exception:

                await update.message.reply_text(
                    "Qiymat noto‘g‘ri. Qayta kiriting."
                )

            return

        # GLOBAL SETTINGS

        if awaiting in (
            "traffic_limit",
            "spike_multiplier",
            "pause_minutes",
            "check_seconds",
            "stats_minutes",
        ):

            try:

                value = float(msg)
                if awaiting != "spike_multiplier" and not value.is_integer():
                    raise ValueError("Butun son kiriting")

                ranges = {
                    "traffic_limit": (1, 10000000),
                    "spike_multiplier": (0.1, 100),
                    "pause_minutes": (1, 1440),
                    "check_seconds": (5, 600),
                    "stats_minutes": (1, 60),
                }

                lo, hi = ranges[awaiting]

                if not lo <= value <= hi:
                    raise ValueError()

                value = (
                    round(value, 3)
                    if awaiting == "spike_multiplier"
                    else int(value)
                )

                set_cfg(awaiting, value)

                log_event(
                    None,
                    "SETTING_CHANGED",
                    f"{awaiting}={value}"
                )

                context.user_data.clear()

                await update.message.reply_text(
                    f"🟢 Global sozlama saqlandi: {value}",
                    reply_markup=MENU
                )

                await show_settings(update.message)

            except Exception:

                await update.message.reply_text(
                    "Qiymat noto‘g‘ri. Qayta raqam yuboring."
                )

            return

    routes = {
        "📊 Bosh panel": dashboard,
        "🛡 Firibgarlikdan himoya": antifraud,
        "📣 Reklamalar": campaigns,
        "💰 Hisob": balance,
        "📜 Tarix": history,
        "⚙️ Sozlamalar": settings,
        "⛔ FAVQULODDA TO‘XTATISH": stopall,
    }

    fn = routes.get(msg)

    if fn:
        await fn(update, context)

    else:
        await update.message.reply_text(
            "Iltimos, menyudagi tugmalardan foydalaning.",
            reply_markup=MENU
        )


# ============================================================
# COMMANDS
# ============================================================

async def start(update, context):

    if not is_admin(update):
        return await deny(update)

    await update.message.reply_text(
        "🛡 TG ADS SHIELD PRO\n\n"
        "Ko‘p API boshqaruv tizimi ishga tayyor.\n"
        "Sozlamalar bo‘limida barcha qiymatlarni boshqaring.",
        reply_markup=MENU
    )


async def help_cmd(update, context):

    if not is_admin(update):
        return await deny(update)

    await update.message.reply_text(
        "/start — Botni ochish\n"
        "/help — Yordam\n"
        "/cancel — Kiritishni bekor qilish\n"
        "/testapi — API hisoblarini tekshirish",
        reply_markup=MENU
    )


async def cancel_cmd(update, context):

    if not is_admin(update):
        return await deny(update)

    context.user_data.clear()

    await update.message.reply_text(
        "Amal bekor qilindi.",
        reply_markup=MENU
    )


async def testapi(update, context):

    if not is_admin(update):
        return await deny(update)

    await test_all_apis(
        update.effective_message
    )


async def settings(update, context):

    if not is_admin(update):
        return await deny(update)

    await show_settings(
        update.effective_message
    )


# ============================================================
# MAIN
# ============================================================

def main():

    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN topilmadi.")

    if not ADMIN_IDS:
        raise RuntimeError("ADMIN_ID yoki ADMIN_IDS Railway Variables bo‘limida kiritilmagan.")

    init_db()

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    app.add_handler(
        CommandHandler("start", start)
    )

    app.add_handler(
        CommandHandler("help", help_cmd)
    )

    app.add_handler(
        CommandHandler("cancel", cancel_cmd)
    )

    app.add_handler(
        CommandHandler("testapi", testapi)
    )

    app.add_handler(
        CommandHandler("settings", settings)
    )

    app.add_handler(
        CallbackQueryHandler(callback_handler)
    )

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            text_handler
        )
    )

    log.info(
        "TG ADS SHIELD PRO MULTI API STARTED"
    )

    app.run_polling(
        drop_pending_updates=True
    )


if __name__ == "__main__":
    main()
