# ==========================================================
# TG ADS SHIELD PRO MAX
# Python 3.10+
# Telegram Ads API + TeleAd + SQLite + Railway
# ==========================================================

import os
import asyncio
import logging
import sqlite3
import statistics

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from telead import Client

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup
)

from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters
)

# ==========================================================
# CONFIGURATION
# ==========================================================

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}

ADS_TOKENS = [
    x.strip()
    for x in os.getenv("ADS_TOKENS", "").split(",")
    if x.strip()
]

DB_PATH = os.getenv("DB_PATH", "/data/shield.db")

DEFAULT_SETTINGS = {
    "check_seconds": 60,
    "limit_5m": 2500,
    "spike_multiplier": 2.0,
    "pause_minutes": 15,
    "history_buckets": 6,
    "protection": True,
    "auto_pause": True,
    "auto_resume": True,
    "emergency_stop": False,
    "dry_run": True,
    "alerts": True
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

log = logging.getLogger("TG_ADS_SHIELD")

# ==========================================================
# DATABASE
# ==========================================================

@contextmanager
def database():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)

    con = sqlite3.connect(
        DB_PATH,
        timeout=30
    )

    con.row_factory = sqlite3.Row

    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=30000")
        yield con
        con.commit()
    finally:
        con.close()


def init_db():

    with database() as con:

        con.executescript("""
        CREATE TABLE IF NOT EXISTS settings(
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS events(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT,
            account INTEGER,
            ad_id TEXT,
            event TEXT,
            details TEXT
        );

        CREATE TABLE IF NOT EXISTS paused_ads(
            account INTEGER,
            ad_id TEXT,
            paused_at TEXT,
            resume_at TEXT,
            PRIMARY KEY(account,ad_id)
        );

        CREATE TABLE IF NOT EXISTS alert_cooldowns(
            account INTEGER,
            ad_id TEXT,
            last_alert TEXT,
            PRIMARY KEY(account,ad_id)
        );
        """)

        for key, value in DEFAULT_SETTINGS.items():

            con.execute(
                """
                INSERT OR IGNORE INTO settings(key,value)
                VALUES(?,?)
                """,
                (key, str(value))
            )


def get_setting(key):

    with database() as con:

        row = con.execute(
            "SELECT value FROM settings WHERE key=?",
            (key,)
        ).fetchone()

    if not row:
        return DEFAULT_SETTINGS.get(key)

    value = row["value"]

    if value.lower() in ("true", "false"):
        return value.lower() == "true"

    try:
        return float(value) if "." in value else int(value)
    except ValueError:
        return value


def set_setting(key, value):

    with database() as con:

        con.execute(
            """
            INSERT INTO settings(key,value)
            VALUES(?,?)
            ON CONFLICT(key)
            DO UPDATE SET value=excluded.value
            """,
            (key, str(value))
        )


def save_log(account, ad_id, event, details=""):

    with database() as con:

        con.execute(
            """
            INSERT INTO events(
                created_at,account,ad_id,event,details
            )
            VALUES(?,?,?,?,?)
            """,
            (
                datetime.now(timezone.utc).isoformat(),
                account,
                str(ad_id),
                event,
                str(details)[:1500]
            )
        )


# ==========================================================
# TELEGRAM ADS API
# ==========================================================

class AdsAccount:

    def __init__(self, number, token):

        self.number = number

        self.client = Client(
            token,
            timeout=25,
            max_retries=2
        )


ACCOUNTS = [
    AdsAccount(i, token)
    for i, token in enumerate(ADS_TOKENS, 1)
]


async def api_call(func, *args, **kwargs):

    return await asyncio.to_thread(
        func,
        *args,
        **kwargs
    )


async def get_ads(account):

    return await api_call(
        lambda: list(account.client.iter_ads())
    )


async def get_stats(account, ad_id):

    now = datetime.now(timezone.utc)

    end_epoch = int(now.timestamp() // 300) * 300

    end = datetime.fromtimestamp(
        end_epoch,
        timezone.utc
    )

    buckets = int(get_setting("history_buckets"))

    start = end - timedelta(
        seconds=300 * buckets
    )

    return await api_call(
        account.client.get_ad_stats,
        int(ad_id),
        start,
        end,
        interval=300
    )


async def pause_ad(account, ad_id, reason):

    if get_setting("dry_run"):

        save_log(
            account.number,
            ad_id,
            "DRY_RUN_PAUSE",
            reason
        )

        return False

    await api_call(
        account.client.pause_ad,
        int(ad_id)
    )

    now = datetime.now(timezone.utc)

    resume_at = now + timedelta(
        minutes=int(get_setting("pause_minutes"))
    )

    with database() as con:

        con.execute(
            """
            INSERT OR REPLACE INTO paused_ads
            VALUES(?,?,?,?)
            """,
            (
                account.number,
                str(ad_id),
                now.isoformat(),
                resume_at.isoformat()
            )
        )

    save_log(
        account.number,
        ad_id,
        "AUTO_PAUSED",
        reason
    )

    return True


async def resume_ad(account, ad_id):

    if get_setting("dry_run"):

        save_log(
            account.number,
            ad_id,
            "DRY_RUN_RESUME"
        )

        return False

    await api_call(
        account.client.resume_ad,
        int(ad_id)
    )

    with database() as con:

        con.execute(
            """
            DELETE FROM paused_ads
            WHERE account=? AND ad_id=?
            """,
            (account.number, str(ad_id))
        )

    save_log(
        account.number,
        ad_id,
        "RESUMED"
    )

    return True


# ==========================================================
# ADMIN
# ==========================================================

def is_admin(update):

    return bool(
        update.effective_user
        and update.effective_user.id in ADMIN_IDS
    )


async def deny(update):

    if update.effective_message:

        await update.effective_message.reply_text(
            "⛔ Administrator ruxsati kerak."
        )


async def notify_admins(app, message):

    if not get_setting("alerts"):
        return

    for admin_id in ADMIN_IDS:

        try:

            await app.bot.send_message(
                admin_id,
                message
            )

        except Exception:

            log.exception("Admin notification error")


# ==========================================================
# PER ACCOUNT / PER AD LIMITS
# ==========================================================

def get_ad_limit(account_no, ad_id):

    ad_limit = get_setting(
        f"limit_5m_ad_{ad_id}"
    )

    if ad_limit is not None:
        return int(ad_limit)

    account_limit = get_setting(
        f"limit_5m_account_{account_no}"
    )

    if account_limit is not None:
        return int(account_limit)

    return int(get_setting("limit_5m"))


# ==========================================================
# FRAUD DETECTION
# ==========================================================

def get_latest_views(stats):

    if not stats:
        return None

    return int(
        getattr(stats[-1], "views", 0) or 0
    )


def calculate_baseline(stats):

    previous = [
        int(getattr(item, "views", 0) or 0)
        for item in stats[:-1]
    ]

    if not previous:
        return 0

    return statistics.median(previous)


def should_alert(account_no, ad_id):

    now = datetime.now(timezone.utc)

    with database() as con:

        row = con.execute(
            """
            SELECT last_alert FROM alert_cooldowns
            WHERE account=? AND ad_id=?
            """,
            (account_no, str(ad_id))
        ).fetchone()

        if row:

            last = datetime.fromisoformat(
                row["last_alert"]
            )

            if now - last < timedelta(minutes=15):
                return False

        con.execute(
            """
            INSERT OR REPLACE INTO alert_cooldowns
            VALUES(?,?,?)
            """,
            (
                account_no,
                str(ad_id),
                now.isoformat()
            )
        )

    return True


async def monitor_account(app, account):

    ads = await get_ads(account)

    for ad in ads:

        ad_id = str(getattr(ad, "ad_id", ""))

        status = str(
            getattr(ad, "status", "")
        ).lower()

        if not ad_id:
            continue

        if status != "active":
            continue

        stats = await get_stats(
            account,
            ad_id
        )

        if not stats:
            continue

        current = get_latest_views(stats)

        if current is None:
            continue

        baseline = calculate_baseline(stats)

        absolute_limit = get_ad_limit(
            account.number,
            ad_id
        )

        multiplier = float(
            get_setting("spike_multiplier")
        )

        threshold = max(
            absolute_limit,
            int(baseline * multiplier)
        )

        if current < threshold:
            continue

        reason = (
            f"Current={current}; "
            f"Baseline={baseline}; "
            f"Threshold={threshold}"
        )

        save_log(
            account.number,
            ad_id,
            "SUSPICIOUS_TRAFFIC",
            reason
        )

        if should_alert(account.number, ad_id):

            await notify_admins(
                app,
                "🚨 SHUBHALI TRAFIK\n\n"
                f"Hisob: {account.number}\n"
                f"Reklama: {ad_id}\n"
                f"Oxirgi 5 daqiqa: {current}\n"
                f"Bazaviy median: {baseline}\n"
                f"Chegara: {threshold}"
            )

        if (
            get_setting("protection")
            and get_setting("auto_pause")
            and not get_setting("emergency_stop")
        ):

            with database() as con:

                already_paused = con.execute(
                    """
                    SELECT 1 FROM paused_ads
                    WHERE account=? AND ad_id=?
                    """,
                    (account.number, ad_id)
                ).fetchone()

            if not already_paused:

                await pause_ad(
                    account,
                    ad_id,
                    reason
                )


# ==========================================================
# AUTO RESUME
# ==========================================================

async def resume_due(app):

    if not get_setting("auto_resume"):
        return

    if get_setting("dry_run"):
        return

    now = datetime.now(timezone.utc).isoformat()

    with database() as con:

        rows = con.execute(
            """
            SELECT account,ad_id
            FROM paused_ads
            WHERE resume_at<=?
            """,
            (now,)
        ).fetchall()

    for row in rows:

        account_no = int(row["account"])
        ad_id = str(row["ad_id"])

        if not 1 <= account_no <= len(ACCOUNTS):
            continue

        try:

            await resume_ad(
                ACCOUNTS[account_no - 1],
                ad_id
            )

            await notify_admins(
                app,
                f"▶️ Reklama qayta yoqildi: {ad_id}"
            )

        except Exception as exc:

            log.exception("Resume error")

            save_log(
                account_no,
                ad_id,
                "RESUME_ERROR",
                repr(exc)
            )


# ==========================================================
# MAIN MONITOR LOOP
# ==========================================================

async def monitor_loop(app):

    log.info("MONITOR LOOP STARTED")

    while True:

        try:

            if (
                get_setting("protection")
                and not get_setting("emergency_stop")
            ):

                for account in ACCOUNTS:

                    try:

                        await monitor_account(
                            app,
                            account
                        )

                    except Exception as exc:

                        log.exception(
                            "Account %s error",
                            account.number
                        )

                        save_log(
                            account.number,
                            "-",
                            "API_ERROR",
                            repr(exc)
                        )

                        await notify_admins(
                            app,
                            f"⚠️ API xatosi: hisob "
                            f"{account.number}: "
                            f"{type(exc).__name__}"
                        )

            await resume_due(app)

        except Exception:

            log.exception("Main monitoring error")

        seconds = max(
            10,
            int(get_setting("check_seconds"))
        )

        await asyncio.sleep(seconds)


# ==========================================================
# ADMIN PANEL KEYBOARDS
# ==========================================================

def main_keyboard():

    return InlineKeyboardMarkup([

        [
            InlineKeyboardButton(
                "⚙️ Sozlamalar",
                callback_data="settings"
            )
        ],

        [
            InlineKeyboardButton(
                "📊 Statistika",
                callback_data="status"
            ),

            InlineKeyboardButton(
                "📢 Reklamalar",
                callback_data="ads"
            )
        ],

        [
            InlineKeyboardButton(
                "🛡 Himoyani yoqish",
                callback_data="protection_on"
            ),

            InlineKeyboardButton(
                "⏸ Himoyani o‘chirish",
                callback_data="protection_off"
            )
        ],

        [
            InlineKeyboardButton(
                "🚨 EMERGENCY STOP",
                callback_data="emergency_on"
            )
        ],

        [
            InlineKeyboardButton(
                "▶️ Emergency OFF",
                callback_data="emergency_off"
            )
        ],

        [
            InlineKeyboardButton(
                "📜 Loglar",
                callback_data="logs"
            )
        ]

    ])


SETTING_LABELS = {
    "check_seconds": "Tekshirish sekundlari",
    "limit_5m": "5 daqiqalik limit",
    "spike_multiplier": "Spike multiplier",
    "pause_minutes": "Pauza daqiqalari",
    "history_buckets": "Tarixiy intervallar",
    "protection": "Protection",
    "auto_pause": "Auto Pause",
    "auto_resume": "Auto Resume",
    "dry_run": "Dry Run",
    "alerts": "Ogohlantirishlar"
}


def settings_keyboard():

    buttons = []

    for key, label in SETTING_LABELS.items():

        value = get_setting(key)

        buttons.append([
            InlineKeyboardButton(
                f"{label}: {value}",
                callback_data=f"edit:{key}"
            )
        ])

    buttons.append([
        InlineKeyboardButton(
            "🔙 Asosiy menyu",
            callback_data="home"
        )
    ])

    return InlineKeyboardMarkup(buttons)


# ==========================================================
# COMMANDS
# ==========================================================

async def start(update: Update, context):

    if not is_admin(update):
        return await deny(update)

    await update.message.reply_text(
        "🛡 TG ADS SHIELD PRO MAX\n\n"
        "Admin boshqaruv paneli:",
        reply_markup=main_keyboard()
    )


async def panel(update, context):

    if not is_admin(update):
        return await deny(update)

    await update.message.reply_text(
        "🛡 ADMIN PANEL",
        reply_markup=main_keyboard()
    )


async def status(update, context):

    if not is_admin(update):
        return await deny(update)

    message = (
        "🛡 SHIELD STATUS\n\n"
        f"Protection: {get_setting('protection')}\n"
        f"Emergency Stop: {get_setting('emergency_stop')}\n"
        f"Check: {get_setting('check_seconds')} sec\n"
        f"Limit: {get_setting('limit_5m')}\n"
        f"Spike: {get_setting('spike_multiplier')}x\n"
        f"Pause: {get_setting('pause_minutes')} min\n"
        f"Auto Pause: {get_setting('auto_pause')}\n"
        f"Auto Resume: {get_setting('auto_resume')}\n"
        f"Dry Run: {get_setting('dry_run')}\n"
        f"Accounts: {len(ACCOUNTS)}"
    )

    await update.message.reply_text(message)


async def protect_on(update, context):

    if not is_admin(update):
        return await deny(update)

    set_setting("protection", True)

    await update.message.reply_text(
        "✅ Protection yoqildi."
    )


async def protect_off(update, context):

    if not is_admin(update):
        return await deny(update)

    set_setting("protection", False)

    await update.message.reply_text(
        "⏸ Protection o‘chirildi."
    )


async def set_command(update, context):

    if not is_admin(update):
        return await deny(update)

    if len(context.args) != 2:

        return await update.message.reply_text(
            "Format:\n"
            "/set check_seconds 30\n"
            "/set limit_5m 3000\n"
            "/set spike_multiplier 2.5\n"
            "/set pause_minutes 20\n"
            "/set limit_5m_account_1 3500\n"
            "/set limit_5m_ad_123456 4000"
        )

    key, raw = context.args

    try:

        if key in (
            "check_seconds",
            "limit_5m",
            "pause_minutes",
            "history_buckets"
        ):

            value = int(raw)

            if key == "check_seconds" and not 10 <= value <= 3600:
                raise ValueError("10–3600 sekund oralig‘ida bo‘lishi kerak.")

            if key == "limit_5m" and not 1 <= value <= 100000000:
                raise ValueError("Limit noto‘g‘ri.")

            if key == "pause_minutes" and not 1 <= value <= 1440:
                raise ValueError("1–1440 daqiqa oralig‘ida bo‘lishi kerak.")

            if key == "history_buckets" and not 3 <= value <= 12:
                raise ValueError("3–12 oralig‘ida bo‘lishi kerak.")

        elif key == "spike_multiplier":

            value = float(raw)

            if not 1.1 <= value <= 100:
                raise ValueError("1.1–100 oralig‘ida bo‘lishi kerak.")

        elif key in (
            "protection",
            "auto_pause",
            "auto_resume",
            "emergency_stop",
            "dry_run",
            "alerts"
        ):

            if raw.lower() not in ("true", "false", "on", "off", "1", "0"):
                raise ValueError("true yoki false yoz.")

            value = raw.lower() in ("true", "on", "1")

        elif key.startswith("limit_5m_account_"):

            value = int(raw)

            if value < 1:
                raise ValueError("Limit musbat bo‘lishi kerak.")

        elif key.startswith("limit_5m_ad_"):

            value = int(raw)

            if value < 1:
                raise ValueError("Limit musbat bo‘lishi kerak.")

        else:

            raise ValueError("Bunday sozlama mavjud emas.")

        set_setting(key, value)

        save_log(
            0,
            "-",
            "SETTING_CHANGED",
            f"{key}={value}"
        )

        await update.message.reply_text(
            f"✅ {key} = {value}\n"
            "SQLite bazaga saqlandi."
        )

    except Exception as exc:

        await update.message.reply_text(
            f"❌ Xato: {exc}"
        )


async def ads_command(update, context):

    if not is_admin(update):
        return await deny(update)

    for account in ACCOUNTS:

        try:

            ads = await get_ads(account)

            lines = [
                f"📢 HISOB {account.number}"
            ]

            for ad in ads[:30]:

                lines.append(
                    f"ID: {ad.ad_id}\n"
                    f"Status: {ad.status}\n"
                    f"Views: {ad.views}\n"
                    f"Limit: {get_ad_limit(account.number, ad.ad_id)}\n"
                )

            await update.message.reply_text(
                "\n".join(lines)[:4000]
            )

        except Exception as exc:

            await update.message.reply_text(
                f"Hisob {account.number}: API xato "
                f"{type(exc).__name__}"
            )


async def logs_command(update, context):

    if not is_admin(update):
        return await deny(update)

    with database() as con:

        rows = con.execute(
            """
            SELECT created_at,account,ad_id,event,details
            FROM events
            ORDER BY id DESC
            LIMIT 15
            """
        ).fetchall()

    if not rows:

        return await update.message.reply_text(
            "Hozircha loglar yo‘q."
        )

    lines = []

    for row in rows:

        lines.append(
            f"{row['created_at'][:19]}\n"
            f"Account: {row['account']}\n"
            f"Ad: {row['ad_id']}\n"
            f"Event: {row['event']}\n"
            f"{row['details']}\n"
        )

    await update.message.reply_text(
        "\n".join(lines)[:4000]
    )


# ==========================================================
# CALLBACK HANDLER
# ==========================================================

async def callbacks(update, context):

    query = update.callback_query

    if not is_admin(update):
        return await query.answer(
            "Ruxsat yo‘q",
            show_alert=True
        )

    await query.answer()

    data = query.data

    if data == "home":

        await query.edit_message_text(
            "🛡 ADMIN PANEL",
            reply_markup=main_keyboard()
        )

    elif data == "settings":

        await query.edit_message_text(
            "⚙️ SOZLAMALAR\n\n"
            "O‘zgartirmoqchi bo‘lgan sozlamani tanla:",
            reply_markup=settings_keyboard()
        )

    elif data == "status":

        await query.edit_message_text(
            f"Protection: {get_setting('protection')}\n"
            f"Emergency: {get_setting('emergency_stop')}\n"
            f"Check: {get_setting('check_seconds')} sec\n"
            f"Limit: {get_setting('limit_5m')}\n"
            f"Spike: {get_setting('spike_multiplier')}\n"
            f"Pause: {get_setting('pause_minutes')} min\n"
            f"Accounts: {len(ACCOUNTS)}",
            reply_markup=main_keyboard()
        )

    elif data == "ads":

        result = []

        for account in ACCOUNTS:

            try:

                ads = await get_ads(account)

                result.append(
                    f"Hisob {account.number}: {len(ads)} reklama"
                )

            except Exception as exc:

                result.append(
                    f"Hisob {account.number}: {type(exc).__name__}"
                )

        await query.edit_message_text(
            "\n".join(result)[:4000],
            reply_markup=main_keyboard()
        )

    elif data == "protection_on":

        set_setting("protection", True)

        await query.edit_message_text(
            "✅ Protection ON",
            reply_markup=main_keyboard()
        )

    elif data == "protection_off":

        set_setting("protection", False)

        await query.edit_message_text(
            "⏸ Protection OFF",
            reply_markup=main_keyboard()
        )

    elif data == "emergency_on":

        set_setting("emergency_stop", True)

        await query.edit_message_text(
            "🚨 EMERGENCY STOP YOQILDI!\n"
            "Yangi avtomatik pauzalar to‘xtatildi.",
            reply_markup=main_keyboard()
        )

    elif data == "emergency_off":

        set_setting("emergency_stop", False)

        await query.edit_message_text(
            "Emergency Stop o‘chirildi.",
            reply_markup=main_keyboard()
        )

    elif data == "logs":

        with database() as con:

            rows = con.execute(
                """
                SELECT created_at,event,ad_id
                FROM events ORDER BY id DESC LIMIT 10
                """
            ).fetchall()

        text = "\n".join(
            f"{r['created_at'][11:19]} | {r['event']} | {r['ad_id']}"
            for r in rows
        ) or "Loglar yo‘q."

        await query.edit_message_text(
            text[:4000],
            reply_markup=main_keyboard()
        )

    elif data.startswith("edit:"):

        key = data.split(":", 1)[1]

        if key not in SETTING_LABELS:
            return

        if key in (
            "protection",
            "auto_pause",
            "auto_resume",
            "dry_run",
            "alerts"
        ):

            new_value = not get_setting(key)

            set_setting(key, new_value)

            await query.edit_message_text(
                f"✅ {SETTING_LABELS[key]}: {new_value}",
                reply_markup=settings_keyboard()
            )

        else:

            context.user_data["pending_setting"] = key

            await query.edit_message_text(
                f"✏️ {SETTING_LABELS[key]}\n\n"
                f"Hozirgi qiymat: {get_setting(key)}\n\n"
                "Yangi qiymatni bitta xabar qilib yubor."
            )


# ==========================================================
# SETTING INPUT
# ==========================================================

async def setting_input(update, context):

    if not is_admin(update):
        return

    key = context.user_data.get("pending_setting")

    if not key:
        return

    context.user_data.pop("pending_setting", None)

    class FakeContext:
        args = [key, update.message.text.strip()]

    await set_command(
        update,
        FakeContext()
    )


# ==========================================================
# STARTUP
# ==========================================================

async def post_init(app):

    init_db()

    if not ADMIN_IDS:
        raise RuntimeError("ADMIN_IDS kiritilmagan.")

    if not ACCOUNTS:
        raise RuntimeError("ADS_TOKENS kiritilmagan.")

    for account in ACCOUNTS:

        try:

            info = await api_call(
                account.client.get_current_account
            )

            log.info(
                "Ads account %s connected: %s",
                account.number,
                getattr(info, "title", "OK")
            )

        except Exception as exc:

            log.exception(
                "Ads account %s connection failed",
                account.number
            )

            raise RuntimeError(
                f"Ads hisob {account.number} bilan ulanish xatosi: "
                f"{type(exc).__name__}"
            )

    app.create_task(
        monitor_loop(app),
        name="shield-monitor"
    )

    log.info("TG ADS SHIELD PRO MAX STARTED")


# ==========================================================
# MAIN
# ==========================================================

def main():

    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN yo‘q.")

    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .build()
    )

    application.add_handler(
        CommandHandler("start", start)
    )

    application.add_handler(
        CommandHandler("panel", panel)
    )

    application.add_handler(
        CommandHandler("status", status)
    )

    application.add_handler(
        CommandHandler("set", set_command)
    )

    application.add_handler(
        CommandHandler("ads", ads_command)
    )

    application.add_handler(
        CommandHandler("logs", logs_command)
    )

    application.add_handler(
        CommandHandler("protect_on", protect_on)
    )

    application.add_handler(
        CommandHandler("protect_off", protect_off)
    )

    application.add_handler(
        CallbackQueryHandler(callbacks)
    )

    application.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            setting_input
        )
    )

    log.info("Starting Telegram bot...")

    application.run_polling(
        drop_pending_updates=True
    )


if __name__ == "__main__":
    main()
