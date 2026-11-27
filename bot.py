
# TG ADS SHIELD PRO MAX
# Python 3.10+
# python-telegram-bot==21.10
# telead==0.1.1
# cryptography==44.0.2

import os
import time
import sqlite3
import asyncio
import logging
import statistics
from datetime import datetime

from cryptography.fernet import Fernet, InvalidToken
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


# ============================================================
# CONFIG
# ============================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", os.getenv("ADMIN_IDS", "0")))
DB_PATH = os.getenv("DB_PATH", "/data/shield.db")
ENC_KEY = os.getenv("TOKEN_ENCRYPTION_KEY", "").strip()

BUCKET = 300

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("TG_ADS_SHIELD")


MENU = ReplyKeyboardMarkup(
    [
        ["📊 Dashboard", "🛡 Himoya"],
        ["📣 Reklamalar", "💰 Balans"],
        ["🔑 API boshqaruvi", "⚙️ Sozlamalar"],
        ["📜 Tarix", "⛔ Emergency Stop"],
    ],
    resize_keyboard=True,
)


PRESETS = {
    "traffic_limit": [
        ("100", 100),
        ("250", 250),
        ("500", 500),
        ("1000", 1000),
        ("2500", 2500),
        ("5000", 5000),
    ],
    "spike_multiplier": [
        ("1.5x", 1.5),
        ("2x", 2),
        ("2.5x", 2.5),
        ("3x", 3),
        ("4x", 4),
        ("5x", 5),
    ],
    "pause_minutes": [
        ("5 min", 5),
        ("10 min", 10),
        ("15 min", 15),
        ("30 min", 30),
        ("60 min", 60),
    ],
    "check_seconds": [
        ("30 sec", 30),
        ("60 sec", 60),
        ("120 sec", 120),
        ("300 sec", 300),
    ],
    "stats_minutes": [
        ("5 min", 5),
        ("10 min", 10),
        ("15 min", 15),
        ("30 min", 30),
        ("60 min", 60),
    ],
}


# ============================================================
# ENCRYPTION
# ============================================================

def cipher():
    if not ENC_KEY:
        raise RuntimeError(
            "TOKEN_ENCRYPTION_KEY Railway Variables ichida yo'q."
        )

    try:
        return Fernet(ENC_KEY.encode())
    except Exception as e:
        raise RuntimeError(
            "TOKEN_ENCRYPTION_KEY noto'g'ri."
        ) from e


def encrypt_token(token):
    return cipher().encrypt(token.encode()).decode()


def decrypt_token(token):
    if token.startswith("gAAAA"):
        try:
            return cipher().decrypt(token.encode()).decode()
        except InvalidToken as e:
            raise RuntimeError(
                "API tokenini ochib bo'lmadi. Encryption key noto'g'ri."
            ) from e

    # Eski bazadagi oddiy tokenlar bilan moslik.
    return token


# ============================================================
# DATABASE
# ============================================================

def db():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)

    con = sqlite3.connect(DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=30000")

    return con


def table_columns(con, table):
    return {
        row["name"]
        for row in con.execute(f"PRAGMA table_info({table})")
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
            CREATE TABLE IF NOT EXISTS ads(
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
                last_bucket INTEGER DEFAULT 0,
                PRIMARY KEY(ad_id, api_id)
            )
        """)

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
            CREATE TABLE IF NOT EXISTS ad_settings(
                api_id INTEGER NOT NULL,
                ad_id INTEGER NOT NULL,
                traffic_limit INTEGER,
                spike_multiplier REAL,
                pause_minutes INTEGER,
                PRIMARY KEY(api_id, ad_id)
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
            CREATE INDEX IF NOT EXISTS idx_samples
            ON view_samples(api_id, ad_id, ts)
        """)

        defaults = {
            "protection": "0",
            "dry_run": "1",
            "traffic_limit": "500",
            "spike_multiplier": "2.0",
            "pause_minutes": "15",
            "check_seconds": "60",
            "stats_minutes": "15",
            "auto_resume": "1",
            "alerts": "1",
            "emergency_stop": "0",
            "monitoring": "1",
        }

        for key, value in defaults.items():
            con.execute(
                "INSERT OR IGNORE INTO config(key,value) VALUES(?,?)",
                (key, value),
            )

        # Eski ads jadvalini xavfsiz yangilash.
        existing = table_columns(con, "ads")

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
            "last_bucket": "INTEGER DEFAULT 0",
        }

        for name, declaration in additions.items():
            if name not in existing:
                con.execute(
                    f"ALTER TABLE ads ADD COLUMN {name} {declaration}"
                )

        pk_rows = con.execute("PRAGMA table_info(ads)").fetchall()
        pk = [
            row["name"]
            for row in sorted(pk_rows, key=lambda x: x["pk"])
            if row["pk"]
        ]

        if pk != ["ad_id", "api_id"]:
            con.execute("ALTER TABLE ads RENAME TO ads_old_migration")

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
                    last_bucket INTEGER DEFAULT 0,
                    PRIMARY KEY(ad_id, api_id)
                )
            """)

            old_cols = table_columns(con, "ads_old_migration")

            def old_value(name, default):
                return name if name in old_cols else default

            con.execute(f"""
                INSERT OR REPLACE INTO ads(
                    ad_id, api_id, title, enabled, bot_paused,
                    paused_until, last_views, last_snapshot_at,
                    last_spent_budget, last_error, last_bucket
                )
                SELECT
                    {old_value('ad_id', '0')},
                    COALESCE({old_value('api_id', '1')}, 1),
                    COALESCE({old_value('title', "''")}, ''),
                    COALESCE({old_value('enabled', '1')}, 1),
                    COALESCE({old_value('bot_paused', '0')}, 0),
                    COALESCE({old_value('paused_until', '0')}, 0),
                    COALESCE({old_value('last_views', '0')}, 0),
                    COALESCE({old_value('last_snapshot_at', '0')}, 0),
                    COALESCE({old_value('last_spent_budget', '0')}, 0),
                    COALESCE({old_value('last_error', "''")}, ''),
                    COALESCE({old_value('last_bucket', '0')}, 0)
                FROM ads_old_migration
            """)

            con.execute("DROP TABLE ads_old_migration")

        # Eski tokenlarni shifrlash.
        if ENC_KEY:
            rows = con.execute(
                "SELECT id, token FROM api_accounts"
            ).fetchall()

            for row in rows:
                if not row["token"].startswith("gAAAA"):
                    con.execute(
                        "UPDATE api_accounts SET token=? WHERE id=?",
                        (
                            encrypt_token(row["token"]),
                            row["id"],
                        ),
                    )

        # Eski ads_token qiymatini API ro'yxatiga ko'chirish.
        old = con.execute(
            "SELECT value FROM config WHERE key='ads_token'"
        ).fetchone()

        if old and old["value"]:
            token = old["value"]

            if ENC_KEY and not token.startswith("gAAAA"):
                token = encrypt_token(token)

            con.execute("""
                INSERT OR IGNORE INTO api_accounts(
                    name, token, enabled, created_at
                )
                VALUES(?, ?, 1, ?)
            """, ("Legacy API", token, int(time.time())))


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


def log_event(ad_id, event, details=""):
    with db() as con:
        con.execute("""
            INSERT INTO history(ts,ad_id,event,details)
            VALUES(?,?,?,?)
        """, (
            int(time.time()),
            ad_id,
            event,
            str(details)[:900],
        ))


# ============================================================
# DATA ACCESS
# ============================================================

def accounts():
    with db() as con:
        return con.execute("""
            SELECT * FROM api_accounts
            WHERE enabled=1
            ORDER BY id
        """).fetchall()


def account(api_id):
    with db() as con:
        return con.execute("""
            SELECT * FROM api_accounts
            WHERE id=? AND enabled=1
        """, (api_id,)).fetchone()


def tracked_ads():
    with db() as con:
        return con.execute("""
            SELECT * FROM ads
            WHERE enabled=1
            ORDER BY api_id, ad_id
        """).fetchall()


def api_client(api_id):
    a = account(api_id)

    if not a:
        raise RuntimeError("API akkaunt topilmadi.")

    return Client(
        decrypt_token(a["token"]),
        timeout=25,
        max_retries=2,
    )


def api_settings(api_id):
    with db() as con:
        row = con.execute(
            "SELECT * FROM api_settings WHERE api_id=?",
            (api_id,),
        ).fetchone()

    defaults = {
        "traffic_limit": 500,
        "stats_minutes": 15,
        "spike_multiplier": 2.0,
        "pause_minutes": 15,
        "check_seconds": 60,
    }

    result = {}

    for key, default in defaults.items():
        if row and row[key] is not None:
            result[key] = row[key]
        else:
            result[key] = float(cfg(key, default)) if key == "spike_multiplier" else int(cfg(key, default))

    return result


def ad_settings(api_id, ad_id):
    settings = api_settings(api_id)

    with db() as con:
        row = con.execute("""
            SELECT * FROM ad_settings
            WHERE api_id=? AND ad_id=?
        """, (api_id, ad_id)).fetchone()

    if row:
        for key in (
            "traffic_limit",
            "spike_multiplier",
            "pause_minutes",
        ):
            if row[key] is not None:
                settings[key] = row[key]

    return settings


async def run_api(func, *args):
    return await asyncio.to_thread(func, *args)


def is_admin(update):
    return bool(
        update.effective_user
        and ADMIN_ID
        and update.effective_user.id == ADMIN_ID
    )


async def deny(update):
    if update.effective_message:
        await update.effective_message.reply_text(
            "⛔ Ruxsat yo'q."
        )


def state(key):
    return "🟢 YOQILGAN" if cfg(key, "0") == "1" else "🔴 O'CHIRILGAN"


def keyboard(rows):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(text, callback_data=data)
            for text, data in row
        ]
        for row in rows
    ])


# ============================================================
# MENUS
# ============================================================

def settings_keyboard():
    return keyboard([
        [("🔑 API Manager", "api_mgr")],
        [
            ("🛡 Himoya: " + state("protection"), "toggle:protection"),
            ("🧪 Dry Run: " + state("dry_run"), "toggle:dry_run"),
        ],
        [
            ("🔔 Alerts: " + state("alerts"), "toggle:alerts"),
            ("🔄 Auto Resume: " + state("auto_resume"), "toggle:auto_resume"),
        ],
        [("▶️ Monitoring: " + state("monitoring"), "toggle:monitoring")],
        [
            ("🌐 Global limit", "choose:traffic_limit"),
            ("📈 Spike", "choose:spike_multiplier"),
        ],
        [
            ("⏸ Pauza", "choose:pause_minutes"),
            ("⏱ Tekshiruv", "choose:check_seconds"),
        ],
        [("🪟 Statistika oynasi", "choose:stats_minutes")],
        [
            ("🔧 API alohida sozlamalari", "api_settings"),
            ("🎯 Reklama limiti", "ad_settings"),
        ],
        [("⬅️ Bosh menyu", "home")],
    ])


def api_manager_keyboard():
    rows = [[("➕ API qo'shish", "api_add")]]

    for a in accounts():
        rows.append([
            (
                f"🔑 {a['name']} · #{a['id']}",
                f"api_view:{a['id']}",
            )
        ])

    rows += [
        [("🧪 Barcha API ni tekshirish", "api_test_all")],
        [("⬅️ Sozlamalar", "settings")],
    ]

    return keyboard(rows)


async def show_settings(message):
    keys = [
        "traffic_limit",
        "spike_multiplier",
        "pause_minutes",
        "check_seconds",
        "stats_minutes",
    ]

    text = "\n".join(
        f"{key}: {cfg(key)}"
        for key in keys
    )

    await message.reply_text(
        "⚙️ SOZLAMALAR\n\n" + text + "\n\nBoshqaruv:",
        reply_markup=settings_keyboard(),
    )


async def show_api_manager(message):
    await message.reply_text(
        f"🔑 API MANAGER\nJami API: {len(accounts())}",
        reply_markup=api_manager_keyboard(),
    )


# ============================================================
# REPORTS
# ============================================================

async def dashboard(message):
    rows = tracked_ads()
    paused = sum(bool(r["bot_paused"]) for r in rows)

    await message.reply_text(
        "📊 DASHBOARD\n\n"
        f"API: {len(accounts())}\n"
        f"Kuzatuvdagi reklama: {len(rows)}\n"
        f"Bot pauzasidagi: {paused}\n"
        f"Monitoring: {state('monitoring')}\n"
        f"Himoya: {state('protection')}\n"
        f"Dry Run: {state('dry_run')}\n"
        f"Emergency: {state('emergency_stop')}\n"
        f"Limit: {cfg('traffic_limit')} / 5 min\n"
        f"Spike: {cfg('spike_multiplier')}x"
    )


async def balance(message):
    for a in accounts():
        try:
            client = api_client(a["id"])
            result = await run_api(client.get_current_account)

            await message.reply_text(
                f"💰 {a['name']}\n"
                f"Hisob: {result.title}\n"
                f"Balans: {result.remaining_budget}"
            )

        except Exception as e:
            await message.reply_text(
                f"🔴 API #{a['id']}: {type(e).__name__}: {e}"
            )


async def campaigns(message):
    if not accounts():
        return await message.reply_text(
            "Avval API qo'shing.",
            reply_markup=api_manager_keyboard(),
        )

    for a in accounts():
        try:
            client = api_client(a["id"])
            ads = await run_api(lambda: list(client.iter_ads()))

            with db() as con:
                known = {
                    row["ad_id"]
                    for row in con.execute("""
                        SELECT ad_id FROM ads
                        WHERE api_id=? AND enabled=1
                    """, (a["id"],)).fetchall()
                }

            await message.reply_text(
                f"📣 {a['name']} · API #{a['id']}"
            )

            for ad in ads[:40]:
                ad_id = int(ad.ad_id)
                tracked = ad_id in known

                label = (
                    "🗑 Kuzatuvdan olish"
                    if tracked
                    else "➕ Kuzatuvga qo'shish"
                )

                action = "untrack" if tracked else "track"

                await message.reply_text(
                    f"{ad.title}\n"
                    f"ID: {ad_id}\n"
                    f"Views: {ad.views}\n"
                    f"Status: {ad.status}",
                    reply_markup=keyboard([
                        [(
                            label,
                            f"{action}:{a['id']}:{ad_id}",
                        )]
                    ]),
                )

        except Exception as e:
            await message.reply_text(
                f"🔴 {a['name']}: {type(e).__name__}: {e}"
            )


async def history(message):
    with db() as con:
        rows = con.execute("""
            SELECT * FROM history
            ORDER BY id DESC LIMIT 15
        """).fetchall()

    if not rows:
        return await message.reply_text(
            "Tarix hozircha bo'sh."
        )

    lines = []

    for row in rows:
        stamp = datetime.fromtimestamp(
            row["ts"]
        ).strftime("%d.%m %H:%M:%S")

        lines.append(
            f"{stamp} · Ad {row['ad_id'] or '-'}\n"
            f"{row['event']}\n{row['details']}"
        )

    await message.reply_text(
        "📜 TARIX\n\n" + "\n\n".join(lines)[:3900]
    )


# ============================================================
# CALLBACK HANDLER
# ============================================================

async def callback(update, context):
    query = update.callback_query

    if not is_admin(update):
        return await query.answer(
            "Ruxsat yo'q",
            show_alert=True,
        )

    await query.answer()

    data = query.data or ""
    message = query.message

    if data == "home":
        return await message.reply_text(
            "Bosh menyu.",
            reply_markup=MENU,
        )

    if data == "settings":
        return await show_settings(message)

    if data == "api_mgr":
        return await show_api_manager(message)

    if data == "api_add":
        context.user_data["await"] = "api_name"
        return await message.reply_text(
            "API uchun nom yuboring.\n"
            "Bekor qilish: /cancel"
        )

    if data == "api_test_all":
        for a in accounts():
            try:
                client = api_client(a["id"])
                acc = await run_api(client.get_current_account)
                ads = await run_api(lambda: list(client.iter_ads()))

                await message.reply_text(
                    f"🟢 {a['name']}\n"
                    f"{acc.title}\n"
                    f"Balans: {acc.remaining_budget}\n"
                    f"Reklamalar: {len(ads)}"
                )

                with db() as con:
                    con.execute(
                        "UPDATE api_accounts SET last_error='' WHERE id=?",
                        (a["id"],),
                    )

            except Exception as e:
                with db() as con:
                    con.execute(
                        "UPDATE api_accounts SET last_error=? WHERE id=?",
                        (str(e)[:500], a["id"]),
                    )

                await message.reply_text(
                    f"🔴 {a['name']}: {type(e).__name__}: {e}"
                )

        return

    if data.startswith("api_view:"):
        api_id = int(data.split(":")[1])
        a = account(api_id)

        if not a:
            return await message.reply_text("API topilmadi.")

        return await message.reply_text(
            f"🔑 {a['name']} · #{api_id}\n"
            "Token: saqlangan (yashirin)\n"
            f"Xato: {a['last_error'] or 'yo‘q'}",
            reply_markup=keyboard([
                [("🧪 Test", f"api_test:{api_id}")],
                [("🔄 Tokenni almashtirish", f"api_update:{api_id}")],
                [("✏️ Nomini o'zgartirish", f"api_rename:{api_id}")],
                [("🗑 O'chirish", f"api_delete:{api_id}")],
                [("⬅️ Orqaga", "api_mgr")],
            ]),
        )

    if data.startswith("api_test:"):
        api_id = int(data.split(":")[1])

        try:
            client = api_client(api_id)
            acc = await run_api(client.get_current_account)
            ads = await run_api(lambda: list(client.iter_ads()))

            return await message.reply_text(
                f"🟢 API ishlayapti\n"
                f"{acc.title}\n"
                f"Balans: {acc.remaining_budget}\n"
                f"Ads: {len(ads)}"
            )

        except Exception as e:
            return await message.reply_text(
                f"🔴 API xato: {type(e).__name__}: {e}"
            )

    if data.startswith("api_update:"):
        context.user_data.update({
            "await": "api_update",
            "api_id": int(data.split(":")[1]),
        })

        return await message.reply_text(
            "Yangi Ads API tokenini yuboring."
        )

    if data.startswith("api_rename:"):
        context.user_data.update({
            "await": "api_rename",
            "api_id": int(data.split(":")[1]),
        })

        return await message.reply_text("Yangi nomni yuboring.")

    if data.startswith("api_delete:"):
        api_id = int(data.split(":")[1])

        return await message.reply_text(
            f"API #{api_id} va unga tegishli kuzatuv reklamalarini "
            "o'chirishni tasdiqlaysizmi?",
            reply_markup=keyboard([
                [("✅ Ha, o'chirilsin", f"api_delete_yes:{api_id}")],
                [("Bekor qilish", f"api_view:{api_id}")],
            ]),
        )

    if data.startswith("api_delete_yes:"):
        api_id = int(data.split(":")[1])

        with db() as con:
            con.execute(
                "UPDATE api_accounts SET enabled=0 WHERE id=?",
                (api_id,),
            )
            con.execute(
                "UPDATE ads SET enabled=0 WHERE api_id=?",
                (api_id,),
            )

        log_event(None, "API_DISABLED", f"API={api_id}")
        return await show_api_manager(message)

    if data.startswith("toggle:"):
        key = data.split(":", 1)[1]

        allowed = {
            "protection",
            "dry_run",
            "alerts",
            "auto_resume",
            "monitoring",
        }

        if key not in allowed:
            return

        value = "0" if cfg(key, "0") == "1" else "1"
        set_cfg(key, value)

        if key == "protection" and value == "1":
            set_cfg("emergency_stop", "0")

        log_event(None, "SETTING", f"{key}={value}")
        return await show_settings(message)

    if data == "api_settings":
        rows = [
            [(
                f"{a['name']} · #{a['id']}",
                f"api_cfg:{a['id']}",
            )]
            for a in accounts()
        ]

        rows.append([("⬅️ Sozlamalar", "settings")])

        return await message.reply_text(
            "API tanlang:",
            reply_markup=keyboard(rows),
        )

    if data.startswith("api_cfg:"):
        api_id = int(data.split(":")[1])
        settings = api_settings(api_id)

        return await message.reply_text(
            f"API #{api_id}\n"
            f"Limit: {settings['traffic_limit']}\n"
            f"Spike: {settings['spike_multiplier']}x\n"
            f"Pauza: {settings['pause_minutes']} min\n"
            f"Oyna: {settings['stats_minutes']} min\n"
            f"Tekshiruv: {settings['check_seconds']} sec",
            reply_markup=keyboard([
                [
                    ("Limit", f"api_choose:{api_id}:traffic_limit"),
                    ("Spike", f"api_choose:{api_id}:spike_multiplier"),
                ],
                [
                    ("Pauza", f"api_choose:{api_id}:pause_minutes"),
                    ("Oyna", f"api_choose:{api_id}:stats_minutes"),
                ],
                [("Tekshiruv", f"api_choose:{api_id}:check_seconds")],
                [("Globalga qaytarish", f"api_reset:{api_id}")],
                [("⬅️ API ro'yxati", "api_settings")],
            ]),
        )

    if data.startswith("api_choose:"):
        _, api_id, key = data.split(":")

        return await message.reply_text(
            f"API #{api_id} uchun {key} qiymatini tanlang:",
            reply_markup=keyboard([
                [
                    (label, f"api_val:{api_id}:{key}:{value}")
                    for label, value in PRESETS[key][i:i + 2]
                ]
                for i in range(0, len(PRESETS[key]), 2)
            ]),
        )

    if data.startswith("api_val:"):
        _, api_id, key, value = data.split(":")
        value = float(value) if key == "spike_multiplier" else int(value)

        with db() as con:
            con.execute(
                "INSERT OR IGNORE INTO api_settings(api_id) VALUES(?)",
                (int(api_id),),
            )
            con.execute(
                f"UPDATE api_settings SET {key}=? WHERE api_id=?",
                (value, int(api_id)),
            )

        log_event(None, "API_SETTING", f"API={api_id} {key}={value}")

        return await message.reply_text(
            f"🟢 API #{api_id}: {key}={value} saqlandi.",
            reply_markup=keyboard([
                [("API sozlamasi", f"api_cfg:{api_id}")]
            ]),
        )

    if data.startswith("api_reset:"):
        api_id = int(data.split(":")[1])

        with db() as con:
            con.execute(
                "DELETE FROM api_settings WHERE api_id=?",
                (api_id,),
            )

        return await message.reply_text(
            "Global qiymatlarga qaytarildi."
        )

    if data.startswith("choose:"):
        key = data.split(":")[1]

        return await message.reply_text(
            f"{key} uchun qiymatni tanlang:",
            reply_markup=keyboard([
                [
                    (label, f"val:{key}:{value}")
                    for label, value in PRESETS[key][i:i + 2]
                ]
                for i in range(0, len(PRESETS[key]), 2)
            ]),
        )

    if data.startswith("val:"):
        _, key, value = data.split(":")
        set_cfg(key, value)

        log_event(None, "SETTING", f"{key}={value}")
        return await show_settings(message)

    if data == "ad_settings":
        rows = [
            [(
                f"API {row['api_id']} · Ad {row['ad_id']}",
                f"ad_cfg:{row['api_id']}:{row['ad_id']}",
            )]
            for row in tracked_ads()
        ]

        rows.append([("⬅️ Sozlamalar", "settings")])

        return await message.reply_text(
            "Reklamani tanlang:",
            reply_markup=keyboard(rows),
        )

    if data.startswith("ad_cfg:"):
        _, api_id, ad_id = data.split(":")
        settings = ad_settings(int(api_id), int(ad_id))

        return await message.reply_text(
            f"Ad {ad_id} / API {api_id}\n"
            f"Limit: {settings['traffic_limit']}\n"
            f"Spike: {settings['spike_multiplier']}x\n"
            f"Pauza: {settings['pause_minutes']} min",
            reply_markup=keyboard([
                [
                    ("Limit", f"ad_choose:{api_id}:{ad_id}:traffic_limit"),
                    ("Spike", f"ad_choose:{api_id}:{ad_id}:spike_multiplier"),
                ],
                [("Pauza", f"ad_choose:{api_id}:{ad_id}:pause_minutes")],
                [("Globalga qaytarish", f"ad_reset:{api_id}:{ad_id}")],
            ]),
        )

    if data.startswith("ad_choose:"):
        _, api_id, ad_id, key = data.split(":")

        return await message.reply_text(
            "Qiymatni tanlang:",
            reply_markup=keyboard([
                [
                    (
                        label,
                        f"ad_val:{api_id}:{ad_id}:{key}:{value}",
                    )
                    for label, value in PRESETS[key][i:i + 2]
                ]
                for i in range(0, len(PRESETS[key]), 2)
            ]),
        )

    if data.startswith("ad_val:"):
        _, api_id, ad_id, key, value = data.split(":")
        value = float(value) if key == "spike_multiplier" else int(value)

        with db() as con:
            con.execute("""
                INSERT OR IGNORE INTO ad_settings(api_id,ad_id)
                VALUES(?,?)
            """, (int(api_id), int(ad_id)))

            con.execute(
                f"UPDATE ad_settings SET {key}=? WHERE api_id=? AND ad_id=?",
                (value, int(api_id), int(ad_id)),
            )

        return await message.reply_text(
            "🟢 Reklama sozlamasi saqlandi."
        )

    if data.startswith("ad_reset:"):
        _, api_id, ad_id = data.split(":")

        with db() as con:
            con.execute(
                "DELETE FROM ad_settings WHERE api_id=? AND ad_id=?",
                (int(api_id), int(ad_id)),
            )

        return await message.reply_text(
            "Global sozlamaga qaytarildi."
        )

    if data.startswith("track:"):
        _, api_id, ad_id = data.split(":")
        api_id = int(api_id)
        ad_id = int(ad_id)

        client = api_client(api_id)
        ad = await run_api(client.get_ad, ad_id)

        if not ad:
            return await message.reply_text("Reklama topilmadi.")

        with db() as con:
            con.execute("""
                INSERT INTO ads(ad_id,api_id,title,enabled)
                VALUES(?,?,?,1)
                ON CONFLICT(ad_id,api_id)
                DO UPDATE SET enabled=1,title=excluded.title
            """, (ad_id, api_id, ad.title))

        log_event(ad_id, "TRACKED", f"API={api_id}")

        return await message.reply_text(
            f"🟢 Ad {ad_id} kuzatuvga qo'shildi."
        )

    if data.startswith("untrack:"):
        _, api_id, ad_id = data.split(":")

        with db() as con:
            con.execute("""
                UPDATE ads SET enabled=0
                WHERE api_id=? AND ad_id=?
            """, (int(api_id), int(ad_id)))

        log_event(int(ad_id), "UNTRACKED", f"API={api_id}")

        return await message.reply_text(
            "Kuzatuvdan olindi."
        )


# ============================================================
# TEXT INPUT
# ============================================================

async def text_input(update, context):
    if not is_admin(update):
        return await deny(update)

    message = update.message
    msg = (message.text or "").strip()
    mode = context.user_data.get("await")

    if not mode:
        routes = {
            "📊 Dashboard": dashboard,
            "📣 Reklamalar": campaigns,
            "💰 Balans": balance,
            "🔑 API boshqaruvi": show_api_manager,
            "⚙️ Sozlamalar": show_settings,
            "📜 Tarix": history,
        }

        if msg == "🛡 Himoya":
            return await message.reply_text(
                "🛡 HIMoya\n\n"
                f"Protection: {state('protection')}\n"
                f"Dry Run: {state('dry_run')}\n"
                f"Monitoring: {state('monitoring')}\n"
                f"Emergency: {state('emergency_stop')}",
                reply_markup=settings_keyboard(),
            )

        if msg == "⛔ Emergency Stop":
            return await emergency(message)

        fn = routes.get(msg)

        if fn:
            return await fn(update.effective_message)

        return await message.reply_text(
            "Pastdagi menyu knopkalaridan foydalaning.",
            reply_markup=MENU,
        )

    if msg.lower() in ("cancel", "bekor", "/cancel"):
        context.user_data.clear()

        return await message.reply_text(
            "Bekor qilindi.",
            reply_markup=MENU,
        )

    if mode == "api_name":
        if not 1 <= len(msg) <= 40:
            return await message.reply_text(
                "Nom 1–40 belgi bo'lishi kerak."
            )

        context.user_data.update({
            "await": "api_token",
            "new_api_name": msg,
        })

        return await message.reply_text(
            "🔑 Telegram Ads API tokenini yuboring."
        )

    if mode in ("api_token", "api_update"):
        token = msg
        api_id = context.user_data.get("api_id")

        # Token yuborilgan xabarni chatdan o'chirishga urinish.
        try:
            await message.delete()
        except Exception:
            pass

        try:
            test_client = Client(
                token,
                timeout=20,
                max_retries=1,
            )

            acc = await run_api(test_client.get_current_account)
            encrypted = encrypt_token(token)

            with db() as con:
                if mode == "api_update":
                    con.execute("""
                        UPDATE api_accounts
                        SET token=?, last_error=''
                        WHERE id=?
                    """, (encrypted, api_id))

                    name = f"API #{api_id}"

                else:
                    name = context.user_data.get(
                        "new_api_name",
                        "API",
                    )

                    con.execute("""
                        INSERT INTO api_accounts(
                            name,token,enabled,created_at
                        )
                        VALUES(?,?,1,?)
                    """, (
                        name,
                        encrypted,
                        int(time.time()),
                    ))

            context.user_data.clear()

            await update.effective_message.reply_text(
                f"🟢 {name} tekshirildi va saqlandi.\n"
                f"Hisob: {acc.title}",
                reply_markup=MENU,
            )

            return await show_api_manager(
                update.effective_message
            )

        except sqlite3.IntegrityError:
            return await update.effective_message.reply_text(
                "Bu API token oldin qo'shilgan."
            )

        except Exception as e:
            return await update.effective_message.reply_text(
                f"🔴 Token tekshirilmadi: {type(e).__name__}: {e}\n"
                "Qayta yuboring yoki /cancel."
            )

    if mode == "api_rename":
        api_id = context.user_data["api_id"]

        with db() as con:
            con.execute(
                "UPDATE api_accounts SET name=? WHERE id=?",
                (msg[:40], api_id),
            )

        context.user_data.clear()
        return await show_api_manager(update.effective_message)


# ============================================================
# EMERGENCY STOP
# ============================================================

async def emergency(message):
    set_cfg("emergency_stop", "1")
    set_cfg("protection", "0")

    log_event(
        None,
        "EMERGENCY_STOP",
        "Yangi avtomatik pauzalar to'xtatildi.",
    )

    await message.reply_text(
        "⛔ EMERGENCY STOP FAOL.\n\n"
        "Yangi avtomatik pauzalar to'xtadi.\n"
        "Mavjud reklamalar majburan pauza qilinmadi.",
        reply_markup=keyboard([
            [("Himoyani qayta yoqish", "toggle:protection")],
            [("Sozlamalar", "settings")],
        ]),
    )


# ============================================================
# MONITOR
# ============================================================

async def monitor(app):
    log.info("Monitoring loop started")

    while True:
        try:
            active = (
                cfg("monitoring", "1") == "1"
                and cfg("protection", "0") == "1"
                and cfg("emergency_stop", "0") != "1"
            )

            if active:
                now = int(time.time())
                bucket_end = (now // BUCKET) * BUCKET
                bucket_start = bucket_end - BUCKET

                for row in tracked_ads():
                    api_id = int(row["api_id"])
                    ad_id = int(row["ad_id"])

                    try:
                        client = api_client(api_id)
                        settings = ad_settings(api_id, ad_id)

                        # Bot pauza qilgan reklamani avtomatik tiklash.
                        if row["bot_paused"]:
                            if (
                                cfg("auto_resume", "1") == "1"
                                and row["paused_until"]
                                and now >= int(row["paused_until"])
                            ):
                                if cfg("dry_run", "1") == "1":
                                    log_event(
                                        ad_id,
                                        "DRY_RUN_RESUME_DUE",
                                        f"API={api_id}",
                                    )

                                    if cfg("alerts", "1") == "1":
                                        await app.bot.send_message(
                                            ADMIN_ID,
                                            "🧪 DRY RUN: reklama tiklash vaqti keldi. "
                                            "Amal bajarilmadi.",
                                        )

                                else:
                                    await run_api(
                                        client.resume_ad,
                                        ad_id,
                                    )

                                    with db() as con:
                                        con.execute("""
                                            UPDATE ads
                                            SET bot_paused=0,
                                                paused_until=0,
                                                last_error=''
                                            WHERE api_id=? AND ad_id=?
                                        """, (api_id, ad_id))

                                    log_event(
                                        ad_id,
                                        "AUTO_RESUME",
                                        f"API={api_id}",
                                    )

                                    if cfg("alerts", "1") == "1":
                                        await app.bot.send_message(
                                            ADMIN_ID,
                                            f"🔄 API {api_id}, Ad {ad_id}: tiklandi.",
                                        )

                            continue

                        # Faqat tugagan 5 daqiqalik interval.
                        if int(row["last_bucket"] or 0) >= bucket_start:
                            continue

                        start = max(
                            0,
                            bucket_start
                            - max(0, settings["stats_minutes"] - 5) * 60,
                        )

                        stats = await run_api(
                            lambda: client.get_ad_stats(
                                ad_id,
                                start,
                                bucket_end,
                                interval=BUCKET,
                            )
                        )

                        points = sorted(
                            stats,
                            key=lambda x: int(x.start.timestamp()),
                        )

                        latest = next(
                            (
                                x for x in points
                                if int(x.start.timestamp()) == bucket_start
                            ),
                            None,
                        )

                        if latest is None:
                            continue

                        views = max(0, int(latest.views or 0))

                        prior = [
                            max(0, int(x.views or 0))
                            for x in points
                            if int(x.start.timestamp()) < bucket_start
                        ]

                        baseline = (
                            statistics.median(prior)
                            if prior
                            else 0
                        )

                        threshold = max(
                            int(settings["traffic_limit"]),
                            int(
                                baseline * settings["spike_multiplier"]
                                + 0.999
                            ),
                        )

                        with db() as con:
                            con.execute("""
                                UPDATE ads
                                SET last_bucket=?,
                                    last_views=?,
                                    last_snapshot_at=?,
                                    last_error=''
                                WHERE api_id=? AND ad_id=?
                            """, (
                                bucket_start,
                                views,
                                now,
                                api_id,
                                ad_id,
                            ))

                        if views >= threshold:
                            reason = (
                                f"{views} views / 5 min; "
                                f"limit={settings['traffic_limit']}; "
                                f"baseline={baseline}; "
                                f"spike={settings['spike_multiplier']}x"
                            )

                            until = (
                                now
                                + int(settings["pause_minutes"]) * 60
                            )

                            dry_run = cfg("dry_run", "1") == "1"

                            if not dry_run:
                                await run_api(
                                    client.pause_ad,
                                    ad_id,
                                )

                            with db() as con:
                                con.execute("""
                                    UPDATE ads
                                    SET bot_paused=?,
                                        paused_until=?,
                                        last_error=?
                                    WHERE api_id=? AND ad_id=?
                                """, (
                                    0 if dry_run else 1,
                                    0 if dry_run else until,
                                    "DRY_RUN: pause skipped" if dry_run else "",
                                    api_id,
                                    ad_id,
                                ))

                            event = (
                                "DRY_RUN_ALERT"
                                if dry_run
                                else "AUTO_PAUSED"
                            )

                            log_event(
                                ad_id,
                                event,
                                f"API={api_id}; {reason}",
                            )

                            if cfg("alerts", "1") == "1":
                                text = (
                                    "🧪 DRY RUN — pauza bajarilmadi\n"
                                    if dry_run
                                    else "🚨 SHUBHALI TRAFIK — reklama pauza qilindi\n"
                                )

                                await app.bot.send_message(
                                    ADMIN_ID,
                                    text
                                    + f"API: {api_id}\n"
                                    + f"Ad: {ad_id}\n"
                                    + reason,
                                )

                    except Exception as e:
                        log.exception(
                            "Monitor error API=%s Ad=%s",
                            api_id,
                            ad_id,
                        )

                        with db() as con:
                            con.execute("""
                                UPDATE ads
                                SET last_error=?
                                WHERE api_id=? AND ad_id=?
                            """, (
                                f"{type(e).__name__}: {e}"[:500],
                                api_id,
                                ad_id,
                            ))

                        log_event(
                            ad_id,
                            "MONITOR_ERROR",
                            f"API={api_id}; {type(e).__name__}: {e}",
                        )

                        if cfg("alerts", "1") == "1":
                            try:
                                await app.bot.send_message(
                                    ADMIN_ID,
                                    f"⚠️ API {api_id}, Ad {ad_id}: "
                                    f"{type(e).__name__}: {e}",
                                )
                            except Exception:
                                pass

        except asyncio.CancelledError:
            raise

        except Exception:
            log.exception("Monitor loop failure")

        await asyncio.sleep(
            max(10, int(cfg("check_seconds", "60")))
        )


async def post_init(app):
    app.create_task(
        monitor(app),
        name="ads-monitor",
    )


# ============================================================
# COMMANDS
# ============================================================

async def start(update, context):
    if not is_admin(update):
        return await deny(update)

    await update.message.reply_text(
        "🛡 TG ADS SHIELD PRO MAX\n\n"
        "Boshqaruv paneli tayyor.",
        reply_markup=MENU,
    )


async def cancel(update, context):
    if not is_admin(update):
        return await deny(update)

    context.user_data.clear()

    await update.message.reply_text(
        "Bekor qilindi.",
        reply_markup=MENU,
    )


async def settings_command(update, context):
    if not is_admin(update):
        return await deny(update)

    await show_settings(update.effective_message)


# ============================================================
# MAIN
# ============================================================

def main():
    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN Railway Variables da yo'q."
        )

    if not ADMIN_ID:
        raise RuntimeError(
            "ADMIN_ID Railway Variables da yo'q."
        )

    if not ENC_KEY:
        raise RuntimeError(
            "TOKEN_ENCRYPTION_KEY Railway Variables da yo'q."
        )

    init_db()

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .build()
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("cancel", cancel))
    app.add_handler(CommandHandler("settings", settings_command))

    app.add_handler(CallbackQueryHandler(callback))

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            text_input,
        )
    )

    log.info("TG ADS SHIELD PRO MAX started")

    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
