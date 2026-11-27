import os
import asyncio
import logging
import sqlite3
from datetime import datetime, timezone, timedelta

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes
)
from telead import Client

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_IDS = {
    int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit()
}
ADS_TOKENS = [
    x.strip() for x in os.getenv("ADS_TOKENS", "").split(",") if x.strip()
]

DB_PATH = os.getenv("DB_PATH", "/data/shield.db")
CHECK_SECONDS = int(os.getenv("CHECK_SECONDS", "60"))
LIMIT_5M = int(os.getenv("LIMIT_5M", "2500"))
SPIKE_MULTIPLIER = float(os.getenv("SPIKE_MULTIPLIER", "2.0"))
PAUSE_MINUTES = int(os.getenv("PAUSE_MINUTES", "15"))

DRY_RUN = os.getenv("DRY_RUN", "true").lower() == "true"
AUTO_PAUSE = os.getenv("AUTO_PAUSE", "true").lower() == "true"
AUTO_RESUME = os.getenv("AUTO_RESUME", "true").lower() == "true"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)

log = logging.getLogger("TG_ADS_SHIELD")


def database():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.execute("PRAGMA journal_mode=WAL")
    return con


def init_db():
    with database() as con:
        con.execute("""
        CREATE TABLE IF NOT EXISTS logs(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created TEXT,
            account INTEGER,
            ad_id TEXT,
            event TEXT,
            details TEXT
        )
        """)
        con.execute("""
        CREATE TABLE IF NOT EXISTS paused_ads(
            account INTEGER,
            ad_id TEXT,
            resume_at TEXT,
            PRIMARY KEY(account, ad_id)
        )
        """)
        con.execute("""
        CREATE TABLE IF NOT EXISTS settings(
            key TEXT PRIMARY KEY,
            value TEXT
        )
        """)
        con.execute("""
        INSERT OR IGNORE INTO settings(key,value)
        VALUES('protection','1')
        """)


def save_log(account, ad_id, event, details=""):
    with database() as con:
        con.execute(
            """INSERT INTO logs
            (created,account,ad_id,event,details)
            VALUES(?,?,?,?,?)""",
            (
                datetime.now(timezone.utc).isoformat(),
                account, str(ad_id), event, details
            )
        )


def protection():
    with database() as con:
        row = con.execute(
            "SELECT value FROM settings WHERE key='protection'"
        ).fetchone()
        return bool(row and row[0] == "1")


def set_protection(enabled):
    with database() as con:
        con.execute("""
        INSERT INTO settings(key,value) VALUES('protection',?)
        ON CONFLICT(key) DO UPDATE SET value=excluded.value
        """, ("1" if enabled else "0",))


class AdsAccount:
    def __init__(self, number, token):
        self.number = number
        self.client = Client(token)


ACCOUNTS = [
    AdsAccount(i, token)
    for i, token in enumerate(ADS_TOKENS, 1)
]


async def api_call(func, *args, **kwargs):
    return await asyncio.to_thread(func, *args, **kwargs)


async def get_ads(account):
    return await api_call(
        lambda: list(account.client.iter_ads())
    )


async def get_stats(account, ad_id):
    now = datetime.now(timezone.utc)
    end_epoch = int(now.timestamp() // 300) * 300
    end = datetime.fromtimestamp(end_epoch, timezone.utc)
    start = end - timedelta(minutes=60)

    result = await api_call(
        account.client.get_ad_stats,
        int(ad_id),
        start,
        end,
        interval=300
    )
    return list(result or [])


async def pause_ad(account, ad_id):
    if DRY_RUN:
        save_log(account.number, ad_id, "DRY_RUN_PAUSE")
        return

    await api_call(
        account.client.pause_ad,
        int(ad_id)
    )

    resume_at = (
        datetime.now(timezone.utc)
        + timedelta(minutes=PAUSE_MINUTES)
    )

    with database() as con:
        con.execute("""
        INSERT OR REPLACE INTO paused_ads
        VALUES(?,?,?)
        """, (
            account.number,
            str(ad_id),
            resume_at.isoformat()
        ))

    save_log(account.number, ad_id, "PAUSED")


async def resume_ad(account, ad_id):
    if DRY_RUN:
        save_log(account.number, ad_id, "DRY_RUN_RESUME")
    else:
        await api_call(
            account.client.resume_ad,
            int(ad_id)
        )
        save_log(account.number, ad_id, "RESUMED")

    with database() as con:
        con.execute(
            "DELETE FROM paused_ads WHERE account=? AND ad_id=?",
            (account.number, str(ad_id))
        )


def admin(update):
    return (
        update.effective_user
        and update.effective_user.id in ADMIN_IDS
    )


async def notify(app, message):
    for admin_id in ADMIN_IDS:
        try:
            await app.bot.send_message(admin_id, message)
        except Exception:
            log.exception("Notification failed")


async def monitor(app):
    if not protection():
        return

    for account in ACCOUNTS:
        try:
            ads = await get_ads(account)

            for ad in ads:
                ad_id = str(getattr(ad, "ad_id", ""))
                status = str(
                    getattr(ad, "status", "")
                ).lower()

                if not ad_id or status not in ("active", "running"):
                    continue

                stats = await get_stats(account, ad_id)
                if not stats:
                    continue

                current = int(
                    getattr(stats[-1], "views", 0) or 0
                )

                previous = [
                    int(getattr(x, "views", 0) or 0)
                    for x in stats[:-1]
                ]

                baseline = (
                    sorted(previous)[len(previous)//2]
                    if previous else 0
                )

                threshold = max(
                    LIMIT_5M,
                    int(baseline * SPIKE_MULTIPLIER)
                )

                if current >= threshold:
                    reason = (
                        f"Views: {current}; "
                        f"baseline: {baseline}; "
                        f"limit: {threshold}"
                    )

                    save_log(
                        account.number,
                        ad_id,
                        "SUSPICIOUS",
                        reason
                    )

                    paused = False
                    if AUTO_PAUSE:
                        await pause_ad(account, ad_id)
                        paused = not DRY_RUN

                    await notify(
                        app,
                        f"🚨 SHUBHALI TRAFIK\n"
                        f"Hisob: {account.number}\n"
                        f"Reklama: {ad_id}\n"
                        f"{reason}\n"
                        f"Pauza bajarildi: {paused}"
                    )

        except Exception as e:
            log.exception("Monitoring error")
            save_log(
                account.number,
                "-",
                "ERROR",
                str(e)
            )


async def resume_due(app):
    if not AUTO_RESUME or DRY_RUN:
        return

    now = datetime.now(timezone.utc).isoformat()

    with database() as con:
        rows = con.execute("""
        SELECT account,ad_id FROM paused_ads
        WHERE resume_at <= ?
        """, (now,)).fetchall()

    for account_no, ad_id in rows:
        try:
            account = ACCOUNTS[account_no - 1]
            await resume_ad(account, ad_id)
            await notify(
                app,
                f"▶️ Reklama qayta yoqildi: {ad_id}"
            )
        except Exception:
            log.exception("Resume failed")


async def monitor_job(context):
    await resume_due(context.application)
    await monitor(context.application)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not admin(update):
        return
    await update.message.reply_text(
        "🛡 TG ADS SHIELD PRO MAX\n\n"
        "/status\n/ads\n/protect_on\n/protect_off\n/lastlog"
    )


async def status(update, context):
    if not admin(update):
        return

    await update.message.reply_text(
        f"Protection: {protection()}\n"
        f"Accounts: {len(ACCOUNTS)}\n"
        f"Check: {CHECK_SECONDS}s\n"
        f"Limit: {LIMIT_5M}\n"
        f"Spike: {SPIKE_MULTIPLIER}\n"
        f"Dry run: {DRY_RUN}"
    )


async def ads_cmd(update, context):
    if not admin(update):
        return

    result = []
    for account in ACCOUNTS:
        try:
            ads = await get_ads(account)
            for ad in ads[:20]:
                result.append(
                    f"Account {account.number}: "
                    f"{getattr(ad,'ad_id','?')} "
                    f"{getattr(ad,'status','?')}"
                )
        except Exception as e:
            result.append(
                f"Account {account.number}: ERROR {type(e).__name__}"
            )

    await update.message.reply_text(
        "\n".join(result)[:4000] or "Ads topilmadi"
    )


async def protect_on(update, context):
    if not admin(update):
        return
    set_protection(True)
    await update.message.reply_text("✅ Himoya yoqildi")


async def protect_off(update, context):
    if not admin(update):
        return
    set_protection(False)
    await update.message.reply_text("⏸ Himoya o‘chirildi")


async def lastlog(update, context):
    if not admin(update):
        return

    with database() as con:
        rows = con.execute("""
        SELECT created,account,ad_id,event,details
        FROM logs ORDER BY id DESC LIMIT 10
        """).fetchall()

    if not rows:
        return await update.message.reply_text("Loglar yo‘q")

    await update.message.reply_text(
        "\n".join(str(row) for row in rows)[:4000]
    )


async def post_init(app):
    init_db()

    if not ADMIN_IDS:
        raise RuntimeError("ADMIN_IDS kiritilmagan")

    if not ACCOUNTS:
        raise RuntimeError("ADS_TOKENS kiritilmagan")

    app.job_queue.run_repeating(
        monitor_job,
        interval=CHECK_SECONDS,
        first=10
    )

    log.info("SHIELD STARTED")


def main():
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN kiritilmagan")

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .build()
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("status", status))
    app.add_handler(CommandHandler("ads", ads_cmd))
    app.add_handler(CommandHandler("protect_on", protect_on))
    app.add_handler(CommandHandler("protect_off", protect_off))
    app.add_handler(CommandHandler("lastlog", lastlog))

    app.run_polling()


if __name__ == "__main__":
    main()
