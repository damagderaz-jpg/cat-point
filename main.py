import os
import asyncio
import re
import sqlite3
import logging
import time
from collections import defaultdict, deque
from datetime import datetime, timezone, timedelta

from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup, ChatPermissions
)
from telegram.constants import ChatType
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler, MessageHandler,
    ContextTypes, filters
)

# ============================================================
# CAT POINT + CAT GUARD
# Python 3.10+ | python-telegram-bot 20+
# Railway: set BOT_TOKEN in Variables.
# Optional: DATA_DIR=/data
# ============================================================

TOKEN = os.getenv("BOT_TOKEN", "").strip()
DATA_DIR = os.getenv("DATA_DIR", ".")
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "cat_point.db")

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO
)
log = logging.getLogger("cat-point")

MESSAGE_TIMES = defaultdict(deque)
RECENT_TEXTS = defaultdict(deque)
JOIN_TIMES = defaultdict(deque)
CAPTCHA_PENDING = {}
ACTIVE_MUTES = {}

# نگهداری پیام‌هایی که بات در گروه دریافت کرده است
RECENT_MESSAGES = defaultdict(lambda: deque(maxlen=500))

DEFAULT_SETTINGS = {
    "antispam": 1,
    "antilink": 1,
    "badwords": 0,
    "antiad": 1,
    "welcome": 1,
    "antiforward": 0,
    "antibot": 0,
    "captcha": 1,
    "raid": 0,
}

BAD_WORDS = {"کص", "کسکش", "جنده", "حرومزاده"}
LINK_RE = re.compile(r"(https?://|www\.|t\.me/|telegram\.me/)", re.I)


def db():
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS players (
            user_id INTEGER PRIMARY KEY,
            username TEXT DEFAULT '',
            first_name TEXT DEFAULT 'Player',
            points INTEGER NOT NULL DEFAULT 0,
            last_daily TEXT DEFAULT ''
        );

        CREATE TABLE IF NOT EXISTS guard_settings (
            chat_id INTEGER NOT NULL,
            setting TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY(chat_id, setting)
        );

        CREATE TABLE IF NOT EXISTS guard_warnings (
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            warnings INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(chat_id, user_id)
        );

        CREATE TABLE IF NOT EXISTS guard_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            action TEXT NOT NULL,
            details TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS guard_trusted (
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            added_by INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY(chat_id, user_id)
        );
        """)


def ensure_player(user):
    with db() as c:
        c.execute("""
            INSERT INTO players(user_id, username, first_name)
            VALUES(?,?,?)
            ON CONFLICT(user_id) DO UPDATE SET
                username=excluded.username,
                first_name=excluded.first_name
        """, (user.id, user.username or "", user.first_name or "Player"))


def get_points(user_id):
    with db() as c:
        row = c.execute(
            "SELECT points FROM players WHERE user_id=?", (user_id,)
        ).fetchone()
    return int(row["points"]) if row else 0


def add_points(user_id, amount):
    with db() as c:
        c.execute(
            "UPDATE players SET points=MAX(0, points+?) WHERE user_id=?",
            (amount, user_id)
        )


def get_setting(chat_id, key):
    with db() as c:
        row = c.execute(
            "SELECT enabled FROM guard_settings WHERE chat_id=? AND setting=?",
            (chat_id, key)
        ).fetchone()
        if row:
            return bool(row["enabled"])
        return bool(DEFAULT_SETTINGS.get(key, 0))


def set_setting(chat_id, key, enabled):
    with db() as c:
        c.execute("""
            INSERT INTO guard_settings(chat_id, setting, enabled)
            VALUES(?,?,?)
            ON CONFLICT(chat_id, setting) DO UPDATE SET enabled=excluded.enabled
        """, (chat_id, key, int(enabled)))


def is_admin_member(member):
    return member.status in ("administrator", "creator")


async def user_is_admin(update, context, user_id=None):
    chat = update.effective_chat
    if not chat:
        return False

    target_id = user_id or (
        update.effective_user.id if update.effective_user else 0
    )

    try:
        member = await context.bot.get_chat_member(chat.id, target_id)
        return is_admin_member(member)
    except Exception:
        return False


async def bot_can_restrict(chat_id, context):
    try:
        me = await context.bot.get_chat_member(
            chat_id, context.bot.id
        )
        return (
            is_admin_member(me)
            and getattr(me, "can_restrict_members", False)
        )
    except Exception:
        return False


async def bot_can_delete(chat_id, context):
    try:
        me = await context.bot.get_chat_member(chat_id, context.bot.id)
        return (
            is_admin_member(me)
            and getattr(me, "can_delete_messages", False)
        )
    except Exception:
        return False


def write_guard_log(chat_id, user_id, action, details=""):
    with db() as c:
        c.execute(
            """INSERT INTO guard_logs
            (chat_id, user_id, action, details, created_at)
            VALUES(?,?,?,?,?)""",
            (
                chat_id,
                user_id,
                action,
                details[:300],
                datetime.now(timezone.utc).isoformat()
            )
        )


def is_trusted(chat_id, user_id):
    with db() as c:
        row = c.execute(
            "SELECT 1 FROM guard_trusted WHERE chat_id=? AND user_id=?",
            (chat_id, user_id)
        ).fetchone()
    return row is not None


def main_menu():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("👤 پروفایل", callback_data="profile"),
            InlineKeyboardButton("💰 موجودی", callback_data="balance")
        ],
        [
            InlineKeyboardButton("🎁 جایزه روزانه", callback_data="daily"),
            InlineKeyboardButton("🏆 برترین‌ها", callback_data="top")
        ],
        [
            InlineKeyboardButton(
                "🛡 پنل نگهبان گروه",
                callback_data="guard_open"
            )
        ]
    ])


def guard_keyboard(chat_id):
    labels = {
        "antispam": "🚫 ضداسپم",
        "antilink": "🔗 ضدلینک",
        "badwords": "🤬 فیلتر کلمات",
        "antiad": "📢 ضدتبلیغ",
        "welcome": "👋 خوشامدگویی",
        "antiforward": "↪️ ضد پیام فورواردی",
        "antibot": "🤖 بررسی ربات‌های تازه‌وارد",
        "captcha": "🧩 کپچای ورود",
        "raid": "🚨 حالت ضد‌رِید",
    }

    rows = []

    for key, label in labels.items():
        state = "روشن ✅" if get_setting(chat_id, key) else "خاموش ❌"
        rows.append([
            InlineKeyboardButton(
                f"{label}: {state}",
                callback_data=f"guard_toggle_{key}"
            )
        ])

    rows.append([
        InlineKeyboardButton(
            "🔄 تازه‌سازی",
            callback_data="guard_refresh"
        )
    ])

    return InlineKeyboardMarkup(rows)


# ============================================================
# START / HELP
# ============================================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    ensure_player(user)

    await update.effective_message.reply_text(
        f"🐾 سلام {user.first_name}!\nبه CAT POINT خوش اومدی.",
        reply_markup=main_menu()
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "🐾 دستورهای CAT POINT\n\n"
        "🎮 بخش پوینت:\n"
        "/start - شروع\n"
        "/me - پروفایل\n"
        "/balance - موجودی\n"
        "/daily - جایزه روزانه\n"
        "/top - جدول برترین‌ها\n"
        "/pay آیدی مقدار - انتقال پوینت\n\n"
        "🛡 بخش نگهبان:\n"
        "/guard - پنل امنیت گروه\n"
        "/stats - آمار گروه\n"
        "/warns - تعداد اخطارها\n"
        "/guardstatus - وضعیت امنیت\n"
        "/guardlog - گزارش تخلفات\n"
        "/lock - قفل گروه\n"
        "/unlock - بازکردن گروه\n"
        "/unwarn آیدی - پاک‌کردن اخطار\n"
        "/raid on یا off - ضد‌رِید\n"
        "/trust آیدی - افزودن به لیست سفید\n"
        "/untrust آیدی - حذف از لیست سفید\n\n"
        "🔇 مدیریت اعضا:\n"
        "/mute مدت - سکوت کاربر با ریپلای\n"
        "/unmute - رفع سکوت با ریپلای\n\n"
        "🗑 حذف پیام:\n"
        "/del - حذف پیام ریپلای‌شده\n"
        "/del 10 - حذف ۱۰ پیام اخیر ثبت‌شده\n"
        "/del 50 - حذف ۵۰ پیام اخیر ثبت‌شده\n"
        "حداکثر حذف در هر دستور: ۱۰۰ پیام\n\n"
        "مثال:\n"
        "روی پیام کاربر ریپلای کن و بزن:\n"
        "/mute 10\n"
        "یعنی ۱۰ دقیقه سکوت."
    )


# ============================================================
# DELETE MESSAGES
# ============================================================

async def del_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    message = update.effective_message
    user = update.effective_user

    if not chat or chat.type not in (
        ChatType.GROUP, ChatType.SUPERGROUP
    ):
        await message.reply_text("❌ این دستور فقط داخل گروه کار می‌کند.")
        return

    if not await user_is_admin(update, context):
        await message.reply_text("⛔ فقط مدیرهای گروه اجازه حذف پیام دارند.")
        return

    if not await bot_can_delete(chat.id, context):
        await message.reply_text(
            "❌ بات باید ادمین باشد و دسترسی حذف پیام‌ها را داشته باشد."
        )
        return

    # حالت ریپلای: حذف پیام انتخاب‌شده
    if message.reply_to_message:
        target_message_id = message.reply_to_message.message_id

        try:
            await context.bot.delete_message(
                chat_id=chat.id,
                message_id=target_message_id
            )

            try:
                await message.delete()
            except Exception:
                pass

            write_guard_log(
                chat.id,
                user.id,
                "delete_message",
                f"حذف پیام {target_message_id}"
            )

            await context.bot.send_message(
                chat.id,
                "🗑 پیام موردنظر حذف شد."
            )

        except Exception as e:
            log.warning("Delete replied message failed: %s", e)
            await message.reply_text(
                "❌ نتونستم پیام رو حذف کنم. ممکنه پیام قدیمی یا غیرقابل‌حذف باشه."
            )

        return

    # حالت حذف تعداد مشخص
    if not context.args:
        await message.reply_text(
            "🗑 روش استفاده:\n"
            "روی پیام ریپلای کن و /del بزن.\n"
            "یا تعداد وارد کن:\n"
            "/del 10\n"
            "/del 50\n"
            "/del 100"
        )
        return

    try:
        amount = int(context.args[0])
    except ValueError:
        await message.reply_text("❌ تعداد باید عدد باشد.")
        return

    if amount < 1 or amount > 100:
        await message.reply_text(
            "❌ تعداد باید بین ۱ تا ۱۰۰ باشد."
        )
        return

    message_ids = list(RECENT_MESSAGES[chat.id])

    # حذف پیام فرمان از فهرست هدف
    message_ids = [
        mid for mid in message_ids
        if mid != message.message_id
    ]

    selected_ids = message_ids[-amount:]

    if not selected_ids:
        await message.reply_text(
            "⚠️ هنوز پیامی برای حذف ثبت نشده است."
        )
        return

    deleted = 0
    failed = 0

    # حذف از جدیدترین به قدیمی‌ترین
    for message_id in reversed(selected_ids):
        try:
            await context.bot.delete_message(
                chat_id=chat.id,
                message_id=message_id
            )
            deleted += 1
        except Exception as e:
            failed += 1
            log.info(
                "Could not delete message %s: %s",
                message_id,
                e
            )

    # حذف فرمان مدیر
    try:
        await message.delete()
    except Exception:
        pass

    # پاک‌کردن شناسه‌های پردازش‌شده از فهرست حافظه
    deleted_set = set(selected_ids)
    RECENT_MESSAGES[chat.id] = deque(
        (
            mid for mid in RECENT_MESSAGES[chat.id]
            if mid not in deleted_set
        ),
        maxlen=500
    )

    write_guard_log(
        chat.id,
        user.id,
        "bulk_delete",
        f"درخواست {amount} پیام | حذف موفق {deleted} | ناموفق {failed}"
    )

    await context.bot.send_message(
        chat.id,
        f"🗑 عملیات حذف انجام شد.\n"
        f"✅ حذف موفق: {deleted}\n"
        f"❌ حذف ناموفق: {failed}"
    )


# ============================================================
# PLAYER SYSTEM
# ============================================================

async def profile_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    ensure_player(user)

    await update.effective_message.reply_text(
        f"👤 پروفایل {user.first_name}\n"
        f"🆔 {user.id}\n"
        f"💰 پوینت: {get_points(user.id)}"
    )


async def balance_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    ensure_player(user)

    await update.effective_message.reply_text(
        f"💰 موجودی {user.first_name}: {get_points(user.id)} پوینت"
    )


async def daily_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    ensure_player(user)

    today = datetime.now(timezone.utc).date().isoformat()

    with db() as c:
        row = c.execute(
            "SELECT last_daily FROM players WHERE user_id=?",
            (user.id,)
        ).fetchone()

        if row and row["last_daily"] == today:
            await update.effective_message.reply_text(
                "⏳ جایزه امروزت رو قبلاً گرفتی."
            )
            return

        c.execute(
            "UPDATE players SET points=points+100, last_daily=? WHERE user_id=?",
            (today, user.id)
        )

    await update.effective_message.reply_text(
        "🎁 ۱۰۰ پوینت جایزه روزانه گرفتی!"
    )


async def top_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    with db() as c:
        rows = c.execute(
            "SELECT first_name, points FROM players "
            "ORDER BY points DESC LIMIT 10"
        ).fetchall()

    if not rows:
        await update.effective_message.reply_text(
            "هنوز بازیکنی ثبت نشده."
        )
        return

    lines = ["🏆 جدول ۱۰ نفر برتر"]

    for i, row in enumerate(rows, 1):
        lines.append(
            f"{i}. {row['first_name']} — {row['points']} پوینت"
        )

    await update.effective_message.reply_text("\n".join(lines))


async def pay_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user

    if len(context.args) != 2:
        await update.effective_message.reply_text(
            "روش استفاده:\n/pay آیدی_کاربر مقدار"
        )
        return

    try:
        target_id = int(context.args[0])
        amount = int(context.args[1])
    except ValueError:
        await update.effective_message.reply_text(
            "آیدی و مقدار باید عدد باشند."
        )
        return

    if amount <= 0 or amount > 100000:
        await update.effective_message.reply_text(
            "مقدار انتقال معتبر نیست."
        )
        return

    if target_id == user.id:
        await update.effective_message.reply_text(
            "نمی‌تونی به خودت پوینت بدی."
        )
        return

    ensure_player(user)

    if get_points(user.id) < amount:
        await update.effective_message.reply_text(
            "پوینت کافی نداری."
        )
        return

    with db() as c:
        target = c.execute(
            "SELECT user_id FROM players WHERE user_id=?",
            (target_id,)
        ).fetchone()

        if not target:
            await update.effective_message.reply_text(
                "این کاربر هنوز بات رو /start نکرده."
            )
            return

        c.execute(
            "UPDATE players SET points=points-? WHERE user_id=?",
            (amount, user.id)
        )
        c.execute(
            "UPDATE players SET points=points+? WHERE user_id=?",
            (amount, target_id)
        )

    await update.effective_message.reply_text(
        f"✅ {amount} پوینت منتقل شد."
    )


# ============================================================
# GROUP STATS
# ============================================================

async def stats_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text(
            "این دستور مخصوص گروه‌هاست."
        )
        return

    try:
        member_count = await context.bot.get_chat_member_count(chat.id)
    except Exception:
        member_count = "نامشخص"

    with db() as c:
        warning_count = c.execute(
            "SELECT COALESCE(SUM(warnings), 0) AS total "
            "FROM guard_warnings WHERE chat_id=?",
            (chat.id,)
        ).fetchone()["total"]

        log_count = c.execute(
            "SELECT COUNT(*) AS total FROM guard_logs WHERE chat_id=?",
            (chat.id,)
        ).fetchone()["total"]

        trusted_count = c.execute(
            "SELECT COUNT(*) AS total FROM guard_trusted WHERE chat_id=?",
            (chat.id,)
        ).fetchone()["total"]

        muted_count = c.execute(
            "SELECT COUNT(*) AS total FROM guard_logs "
            "WHERE chat_id=? AND action='mute'",
            (chat.id,)
        ).fetchone()["total"]

    active_features = sum(
        1 for key in DEFAULT_SETTINGS
        if get_setting(chat.id, key)
    )

    text = (
        f"📊 آمار گروه {chat.title or 'بدون نام'}\n\n"
        f"👥 تعداد اعضا: {member_count}\n"
        f"🛡 قابلیت‌های امنیتی روشن: {active_features}/9\n"
        f"⚠️ مجموع اخطارهای ثبت‌شده: {warning_count}\n"
        f"📋 رویدادهای امنیتی: {log_count}\n"
        f"⭐ اعضای لیست سفید: {trusted_count}\n"
        f"🔇 دفعات ثبت سکوت: {muted_count}\n\n"
        f"🐾 CAT POINT + CAT GUARD"
    )

    await update.effective_message.reply_text(text)


# ============================================================
# MUTE / UNMUTE
# ============================================================

async def find_target(update, context):
    message = update.effective_message

    if message.reply_to_message and message.reply_to_message.from_user:
        return message.reply_to_message.from_user

    if context.args:
        try:
            target_id = int(context.args[0])
            member = await context.bot.get_chat_member(
                update.effective_chat.id,
                target_id
            )
            return member.user
        except Exception:
            return None

    return None


async def auto_unmute(bot, chat_id, user_id, seconds):
    try:
        await asyncio.sleep(seconds)

        key = (chat_id, user_id)

        if key not in ACTIVE_MUTES:
            return

        await bot.restrict_chat_member(
            chat_id=chat_id,
            user_id=user_id,
            permissions=ChatPermissions(
                can_send_messages=True,
                can_send_audios=True,
                can_send_documents=True,
                can_send_photos=True,
                can_send_videos=True,
                can_send_video_notes=True,
                can_send_voice_notes=True,
                can_send_polls=True,
                can_send_other_messages=True,
                can_add_web_page_previews=True,
            )
        )

        ACTIVE_MUTES.pop(key, None)

        write_guard_log(
            chat_id,
            user_id,
            "auto_unmute",
            "پایان زمان سکوت"
        )

        await bot.send_message(
            chat_id,
            f"🔊 سکوت کاربر {user_id} به پایان رسید."
        )

    except asyncio.CancelledError:
        return
    except Exception as e:
        log.warning("Auto unmute failed: %s", e)


async def mute_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    message = update.effective_message

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await message.reply_text("این دستور مخصوص گروه است.")
        return

    if not await user_is_admin(update, context):
        await message.reply_text("⛔ فقط مدیرهای گروه اجازه سکوت دارند.")
        return

    if not await bot_can_restrict(chat.id, context):
        await message.reply_text(
            "❌ بات باید ادمین باشد و دسترسی محدودکردن اعضا داشته باشد."
        )
        return

    target = await find_target(update, context)

    if not target:
        await message.reply_text(
            "⚠️ روی پیام کاربر ریپلای کن و بنویس:\n"
            "/mute 10\n\n"
            "یا از آیدی عددی استفاده کن:\n"
            "/mute 123456789 10"
        )
        return

    if target.id == context.bot.id:
        await message.reply_text("نمی‌تونی خود بات رو سکوت کنی.")
        return

    if target.id == update.effective_user.id:
        await message.reply_text("نمی‌تونی خودت رو سکوت کنی.")
        return

    if await user_is_admin(update, context, target.id):
        await message.reply_text(
            "⛔ امکان سکوت‌کردن مدیرهای گروه وجود ندارد."
        )
        return

    duration = 10

    try:
        if message.reply_to_message:
            if context.args:
                duration = int(context.args[0])
        elif len(context.args) >= 2:
            duration = int(context.args[1])
    except ValueError:
        await message.reply_text("مدت باید عدد باشد.")
        return

    if duration < 1 or duration > 10080:
        await message.reply_text(
            "مدت سکوت باید بین ۱ دقیقه تا ۷ روز باشد."
        )
        return

    try:
        key = (chat.id, target.id)

        old_task = ACTIVE_MUTES.pop(key, None)
        if old_task:
            old_task.cancel()

        until = datetime.now(timezone.utc) + timedelta(minutes=duration)

        await context.bot.restrict_chat_member(
            chat_id=chat.id,
            user_id=target.id,
            permissions=ChatPermissions(can_send_messages=False),
            until_date=until
        )

        task = asyncio.create_task(
            auto_unmute(
                context.bot,
                chat.id,
                target.id,
                duration * 60
            )
        )

        ACTIVE_MUTES[key] = task

        write_guard_log(
            chat.id,
            target.id,
            "mute",
            f"مدت سکوت: {duration} دقیقه | مدیر: {update.effective_user.id}"
        )

        await message.reply_text(
            f"🔇 کاربر {target.first_name} سکوت شد.\n"
            f"⏱ مدت: {duration} دقیقه\n"
            f"🆔 آیدی: {target.id}\n"
            f"🔊 پس از پایان زمان، سکوت خودکار برداشته می‌شود."
        )

    except Exception as e:
        log.warning("Mute failed: %s", e)
        await message.reply_text(
            "❌ سکوت انجام نشد. دسترسی ادمین بات را بررسی کن."
        )


async def unmute_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    message = update.effective_message

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await message.reply_text("این دستور مخصوص گروه است.")
        return

    if not await user_is_admin(update, context):
        await message.reply_text("⛔ فقط مدیرهای گروه اجازه رفع سکوت دارند.")
        return

    if not await bot_can_restrict(chat.id, context):
        await message.reply_text(
            "❌ بات باید دسترسی محدودکردن اعضا را داشته باشد."
        )
        return

    target = await find_target(update, context)

    if not target:
        await message.reply_text(
            "روی پیام کاربر ریپلای کن و دستور /unmute رو بزن.\n"
            "یا بنویس: /unmute آیدی_کاربر"
        )
        return

    try:
        await context.bot.restrict_chat_member(
            chat_id=chat.id,
            user_id=target.id,
            permissions=ChatPermissions(
                can_send_messages=True,
                can_send_audios=True,
                can_send_documents=True,
                can_send_photos=True,
                can_send_videos=True,
                can_send_video_notes=True,
                can_send_voice_notes=True,
                can_send_polls=True,
                can_send_other_messages=True,
                can_add_web_page_previews=True,
            )
        )

        key = (chat.id, target.id)
        old_task = ACTIVE_MUTES.pop(key, None)

        if old_task:
            old_task.cancel()

        write_guard_log(
            chat.id,
            target.id,
            "unmute",
            f"رفع سکوت توسط مدیر {update.effective_user.id}"
        )

        await message.reply_text(
            f"🔊 سکوت {target.first_name} برداشته شد."
        )

    except Exception as e:
        log.warning("Unmute failed: %s", e)
        await message.reply_text(
            "❌ رفع سکوت انجام نشد. دسترسی بات را بررسی کن."
        )


# ============================================================
# GUARD PANEL
# ============================================================

async def guard_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text(
            "این دستور رو داخل گروه بزن."
        )
        return

    if not await user_is_admin(update, context):
        await update.effective_message.reply_text(
            "⛔ فقط مدیرهای گروه می‌تونن پنل نگهبان رو باز کنن."
        )
        return

    me = await context.bot.get_chat_member(chat.id, context.bot.id)

    if not is_admin_member(me):
        await update.effective_message.reply_text(
            "⚠️ اول بات رو ادمین گروه کن."
        )
        return

    await update.effective_message.reply_text(
        "🛡 پنل CAT GUARD\n"
        "قابلیت‌های موردنظر رو روشن یا خاموش کن:",
        reply_markup=guard_keyboard(chat.id)
    )


async def auto_disable_raid(bot, chat_id, seconds):
    await asyncio.sleep(seconds)

    if get_setting(chat_id, "raid"):
        set_setting(chat_id, "raid", 0)
        write_guard_log(
            chat_id, 0, "raid_auto_off",
            "پایان زمان حالت ضد‌رِید"
        )

        try:
            await bot.send_message(
                chat_id,
                "🟢 حالت ضد‌رِید به‌صورت خودکار خاموش شد."
            )
        except Exception:
            pass


async def captcha_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query

    try:
        _, chat_raw, user_raw = query.data.split(":")
        chat_id = int(chat_raw)
        expected_user = int(user_raw)
    except Exception:
        await query.answer(
            "درخواست نامعتبر است.",
            show_alert=True
        )
        return

    if query.from_user.id != expected_user:
        await query.answer(
            "این کپچا برای عضو دیگری است.",
            show_alert=True
        )
        return

    if (chat_id, expected_user) not in CAPTCHA_PENDING:
        await query.answer(
            "این کپچا فعال نیست یا قبلاً تکمیل شده.",
            show_alert=True
        )
        return

    try:
        await context.bot.restrict_chat_member(
            chat_id,
            expected_user,
            permissions=ChatPermissions(
                can_send_messages=True,
                can_send_audios=True,
                can_send_documents=True,
                can_send_photos=True,
                can_send_videos=True,
                can_send_video_notes=True,
                can_send_voice_notes=True,
                can_send_polls=True,
                can_send_other_messages=True,
                can_add_web_page_previews=True,
            )
        )

        CAPTCHA_PENDING.pop((chat_id, expected_user), None)

        write_guard_log(
            chat_id,
            expected_user,
            "captcha_passed",
            "تأیید موفق کپچا"
        )

        await query.answer("تأیید شد! خوش اومدی 🎉")
        await query.edit_message_text(
            "✅ عضویت تأیید شد. حالا می‌تونی در گروه پیام بدی."
        )

    except Exception as e:
        log.warning("Captcha release failed: %s", e)
        await query.answer(
            "بازکردن محدودیت انجام نشد؛ دسترسی بات را بررسی کنید.",
            show_alert=True
        )


async def guard_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    chat = query.message.chat

    if not await user_is_admin(update, context):
        await query.answer(
            "فقط مدیر گروه اجازه تغییر تنظیمات را دارد.",
            show_alert=True
        )
        return

    data = query.data

    if data in ("guard_refresh", "guard_open"):
        await query.answer()
        await query.edit_message_reply_markup(
            reply_markup=guard_keyboard(chat.id)
        )
        return

    key = data.replace("guard_toggle_", "", 1)

    if key not in DEFAULT_SETTINGS:
        await query.answer(
            "تنظیم نامعتبر است.",
            show_alert=True
        )
        return

    set_setting(chat.id, key, not get_setting(chat.id, key))

    await query.answer("تنظیمات ذخیره شد.")
    await query.edit_message_reply_markup(
        reply_markup=guard_keyboard(chat.id)
    )


# ============================================================
# WARN SYSTEM
# ============================================================

async def warn_user(bot, chat_id, user_id, reason, message=None):
    with db() as c:
        c.execute("""
            INSERT INTO guard_warnings(chat_id, user_id, warnings)
            VALUES(?,?,1)
            ON CONFLICT(chat_id, user_id)
            DO UPDATE SET warnings=warnings+1
        """, (chat_id, user_id))

        row = c.execute(
            "SELECT warnings FROM guard_warnings "
            "WHERE chat_id=? AND user_id=?",
            (chat_id, user_id)
        ).fetchone()

        count = int(row["warnings"])

    write_guard_log(
        chat_id,
        user_id,
        "warning",
        f"{reason} | warning={count}"
    )

    if message:
        try:
            await message.delete()
        except Exception as e:
            log.info("Could not delete message: %s", e)

    try:
        await bot.send_message(
            chat_id,
            f"⚠️ اخطار {count}/3\n"
            f"دلیل: {reason}\n"
            f"کاربر: {user_id}"
        )
    except Exception:
        pass

    if count >= 3:
        try:
            until = datetime.now(timezone.utc) + timedelta(minutes=10)

            await bot.restrict_chat_member(
                chat_id,
                user_id,
                permissions=ChatPermissions(
                    can_send_messages=False
                ),
                until_date=until
            )

            with db() as c:
                c.execute(
                    "DELETE FROM guard_warnings "
                    "WHERE chat_id=? AND user_id=?",
                    (chat_id, user_id)
                )

            await bot.send_message(
                chat_id,
                f"🔇 کاربر {user_id} به مدت ۱۰ دقیقه محدود شد."
            )

        except Exception as e:
            log.warning("Could not restrict member: %s", e)


# ============================================================
# GUARD MESSAGE FILTER
# ============================================================

async def guard_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user

    if (
        not message
        or not chat
        or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP)
    ):
        return

    # ثبت پیام برای قابلیت /del
    RECENT_MESSAGES[chat.id].append(message.message_id)

    if message.new_chat_members:
        for member in message.new_chat_members:
            if member.id == context.bot.id:
                continue

            now_join = time.monotonic()
            joins = JOIN_TIMES[chat.id]
            joins.append(now_join)

            while joins and now_join - joins[0] > 20:
                joins.popleft()

            if len(joins) >= 5 and not get_setting(chat.id, "raid"):
                set_setting(chat.id, "raid", 1)

                write_guard_log(
                    chat.id,
                    member.id,
                    "raid_detected",
                    f"{len(joins)} ورود در ۲۰ ثانیه"
                )

                try:
                    await context.bot.send_message(
                        chat.id,
                        "🚨 حالت ضد‌رِید فعال شد! "
                        "ورودهای جدید باید کپچا را تکمیل کنند. "
                        "برای خاموش‌کردن دستی: /raid off"
                    )
                except Exception:
                    pass

                asyncio.create_task(
                    auto_disable_raid(context.bot, chat.id, 600)
                )

            if get_setting(chat.id, "welcome"):
                try:
                    await message.reply_text(
                        f"👋 به گروه خوش اومدی {member.first_name}!"
                    )
                except Exception:
                    pass

            if member.is_bot and get_setting(chat.id, "antibot"):
                write_guard_log(
                    chat.id,
                    member.id,
                    "new_bot",
                    "ربات تازه‌وارد؛ نیازمند بررسی مدیر"
                )

                try:
                    await context.bot.send_message(
                        chat.id,
                        f"🤖 ربات تازه‌وارد: {member.first_name}\n"
                        "مدیرها دسترسی‌هایش را بررسی کنند."
                    )
                except Exception:
                    pass

                continue

            if (
                get_setting(chat.id, "captcha")
                or get_setting(chat.id, "raid")
            ) and not member.is_bot:

                try:
                    await context.bot.restrict_chat_member(
                        chat.id,
                        member.id,
                        permissions=ChatPermissions(
                            can_send_messages=False
                        )
                    )

                    CAPTCHA_PENDING[(chat.id, member.id)] = time.monotonic()

                    keyboard = InlineKeyboardMarkup([[
                        InlineKeyboardButton(
                            "✅ من ربات نیستم",
                            callback_data=f"captcha:{chat.id}:{member.id}"
                        )
                    ]])

                    await context.bot.send_message(
                        chat.id,
                        f"🧩 {member.first_name}، "
                        "برای ارسال پیام دکمه زیر رو بزن.",
                        reply_markup=keyboard
                    )

                    write_guard_log(
                        chat.id,
                        member.id,
                        "captcha_started",
                        "عضو جدید نیازمند تأیید"
                    )

                except Exception as e:
                    log.warning("Captcha setup failed: %s", e)

        return

    if not user or user.is_bot:
        return

    if is_trusted(chat.id, user.id):
        return

    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
        if is_admin_member(member):
            return
    except Exception:
        pass

    text_value = (message.text or message.caption or "").strip()

    if not text_value:
        return

    reason = None
    now = time.monotonic()
    key = (chat.id, user.id)

    if get_setting(chat.id, "antispam"):
        q = MESSAGE_TIMES[key]
        q.append(now)

        while q and now - q[0] > 8:
            q.popleft()

        if len(q) >= 6:
            reason = "ارسال پیام‌های پشت‌سرهم"

    if (
        not reason
        and get_setting(chat.id, "antiforward")
        and getattr(message, "forward_origin", None) is not None
    ):
        reason = "ارسال پیام فورواردی"

    if (
        not reason
        and get_setting(chat.id, "antilink")
        and LINK_RE.search(text_value)
    ):
        reason = "ارسال لینک"

    if not reason and get_setting(chat.id, "badwords"):
        lowered = text_value.casefold()

        if any(word in lowered for word in BAD_WORDS):
            reason = "استفاده از کلمات نامناسب"

    if not reason and get_setting(chat.id, "antiad"):
        lowered = text_value.casefold()

        if (
            "تبلیغ" in lowered
            or "عضو شو" in lowered
            or "پیوی" in lowered
        ) and len(text_value) > 35:
            reason = "تبلیغ"

    if not reason and get_setting(chat.id, "antispam"):
        recent = RECENT_TEXTS[key]
        normalized = re.sub(
            r"\s+", " ", text_value
        ).casefold()

        recent.append((now, normalized))

        while recent and now - recent[0][0] > 20:
            recent.popleft()

        if sum(
            1 for _, old in recent if old == normalized
        ) >= 3:
            reason = "ارسال پیام تکراری"

    if reason:
        await warn_user(
            context.bot,
            chat.id,
            user.id,
            reason,
            message
        )


# ============================================================
# WARN COUNT
# ============================================================

async def warns_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text(
            "این دستور مخصوص گروه است."
        )
        return

    with db() as c:
        row = c.execute(
            "SELECT warnings FROM guard_warnings "
            "WHERE chat_id=? AND user_id=?",
            (chat.id, user.id)
        ).fetchone()

    count = int(row["warnings"]) if row else 0

    await update.effective_message.reply_text(
        f"⚠️ تعداد اخطارهای تو: {count}/3"
    )


# ============================================================
# GUARD LOG
# ============================================================

async def guardlog_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text(
            "این دستور مخصوص گروه است."
        )
        return

    if not await user_is_admin(update, context):
        await update.effective_message.reply_text(
            "⛔ فقط مدیر گروه."
        )
        return

    with db() as c:
        rows = c.execute(
            "SELECT user_id, action, details, created_at "
            "FROM guard_logs WHERE chat_id=? "
            "ORDER BY id DESC LIMIT 10",
            (chat.id,)
        ).fetchall()

    if not rows:
        await update.effective_message.reply_text(
            "📋 هنوز گزارشی ثبت نشده."
        )
        return

    lines = ["📋 آخرین رویدادهای امنیتی"]

    for row in rows:
        stamp = row["created_at"].replace("T", " ")[:16]

        lines.append(
            f"• {row['action']} | کاربر {row['user_id']}\n"
            f"  {row['details']}\n"
            f"  {stamp}"
        )

    await update.effective_message.reply_text("\n".join(lines))


# ============================================================
# GUARD STATUS
# ============================================================

async def guardstatus_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text(
            "این دستور مخصوص گروه است."
        )
        return

    if not await user_is_admin(update, context):
        await update.effective_message.reply_text(
            "⛔ فقط مدیر گروه."
        )
        return

    labels = {
        "antispam": "ضداسپم",
        "antilink": "ضدلینک",
        "badwords": "فیلتر کلمات",
        "antiad": "ضدتبلیغ",
        "welcome": "خوشامدگویی",
        "antiforward": "ضدفوروارد",
        "antibot": "بررسی ربات تازه‌وارد",
        "captcha": "کپچای ورود",
        "raid": "حالت ضد‌رِید"
    }

    lines = ["🛡 وضعیت امنیت گروه"]

    for key, label in labels.items():
        lines.append(
            f"{'🟢' if get_setting(chat.id, key) else '⚪'} {label}"
        )

    await update.effective_message.reply_text("\n".join(lines))


# ============================================================
# LOCK / UNLOCK
# ============================================================

async def lock_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text(
            "این دستور مخصوص گروه است."
        )
        return

    if not await user_is_admin(update, context):
        await update.effective_message.reply_text(
            "⛔ فقط مدیر گروه."
        )
        return

    try:
        await context.bot.set_chat_permissions(
            chat.id,
            ChatPermissions.no_permissions()
        )

        write_guard_log(
            chat.id,
            update.effective_user.id,
            "group_lock",
            "قفل گروه توسط مدیر"
        )

        await update.effective_message.reply_text(
            "🔒 گروه قفل شد. فقط مدیرها می‌توانند پیام بدهند."
        )

    except Exception as e:
        log.warning("Lock failed: %s", e)

        await update.effective_message.reply_text(
            "❌ قفل گروه انجام نشد؛ دسترسی مدیریت بات را بررسی کن."
        )


async def unlock_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text(
            "این دستور مخصوص گروه است."
        )
        return

    if not await user_is_admin(update, context):
        await update.effective_message.reply_text(
            "⛔ فقط مدیر گروه."
        )
        return

    try:
        await context.bot.set_chat_permissions(
            chat.id,
            ChatPermissions(
                can_send_messages=True,
                can_send_audios=True,
                can_send_documents=True,
                can_send_photos=True,
                can_send_videos=True,
                can_send_video_notes=True,
                can_send_voice_notes=True,
                can_send_polls=True,
                can_send_other_messages=True,
                can_add_web_page_previews=True,
            )
        )

        write_guard_log(
            chat.id,
            update.effective_user.id,
            "group_unlock",
            "بازشدن گروه توسط مدیر"
        )

        await update.effective_message.reply_text(
            "🔓 گروه باز شد."
        )

    except Exception as e:
        log.warning("Unlock failed: %s", e)

        await update.effective_message.reply_text(
            "❌ بازکردن گروه انجام نشد؛ دسترسی مدیریت بات را بررسی کن."
        )


# ============================================================
# UNWARN
# ============================================================

async def unwarn_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text(
            "این دستور مخصوص گروه است."
        )
        return

    if not await user_is_admin(update, context):
        await update.effective_message.reply_text(
            "⛔ فقط مدیر گروه."
        )
        return

    if not context.args:
        await update.effective_message.reply_text(
            "روش استفاده: /unwarn آیدی_کاربر"
        )
        return

    try:
        target_id = int(context.args[0])
    except ValueError:
        await update.effective_message.reply_text(
            "آیدی باید عدد باشد."
        )
        return

    with db() as c:
        c.execute(
            "DELETE FROM guard_warnings WHERE chat_id=? AND user_id=?",
            (chat.id, target_id)
        )

    write_guard_log(
        chat.id,
        update.effective_user.id,
        "warnings_reset",
        f"پاک‌کردن اخطارهای {target_id}"
    )

    await update.effective_message.reply_text(
        f"✅ اخطارهای کاربر {target_id} پاک شد."
    )


# ============================================================
# RAID
# ============================================================

async def raid_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text(
            "این دستور مخصوص گروه است."
        )
        return

    if not await user_is_admin(update, context):
        await update.effective_message.reply_text(
            "⛔ فقط مدیر گروه."
        )
        return

    if (
        not context.args
        or context.args[0].lower() not in ("on", "off")
    ):
        await update.effective_message.reply_text(
            "روش استفاده: /raid on یا /raid off"
        )
        return

    enabled = context.args[0].lower() == "on"

    set_setting(chat.id, "raid", enabled)

    write_guard_log(
        chat.id,
        update.effective_user.id,
        "raid_manual",
        "روشن" if enabled else "خاموش"
    )

    await update.effective_message.reply_text(
        "🚨 حالت ضد‌رِید روشن شد."
        if enabled
        else "🟢 حالت ضد‌رِید خاموش شد."
    )


# ============================================================
# TRUST LIST
# ============================================================

async def trust_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text(
            "این دستور مخصوص گروه است."
        )
        return

    if not await user_is_admin(update, context):
        await update.effective_message.reply_text(
            "⛔ فقط مدیر گروه."
        )
        return

    if not context.args:
        await update.effective_message.reply_text(
            "روش استفاده: /trust آیدی_کاربر"
        )
        return

    try:
        target_id = int(context.args[0])
    except ValueError:
        await update.effective_message.reply_text(
            "آیدی باید عدد باشد."
        )
        return

    with db() as c:
        c.execute(
            """INSERT OR REPLACE INTO guard_trusted
            (chat_id,user_id,added_by,created_at)
            VALUES(?,?,?,?)""",
            (
                chat.id,
                target_id,
                update.effective_user.id,
                datetime.now(timezone.utc).isoformat()
            )
        )

    write_guard_log(
        chat.id,
        target_id,
        "trusted_added",
        f"توسط مدیر {update.effective_user.id}"
    )

    await update.effective_message.reply_text(
        f"✅ کاربر {target_id} به لیست سفید اضافه شد."
    )


async def untrust_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat

    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text(
            "این دستور مخصوص گروه است."
        )
        return

    if not await user_is_admin(update, context):
        await update.effective_message.reply_text(
            "⛔ فقط مدیر گروه."
        )
        return

    if not context.args:
        await update.effective_message.reply_text(
            "روش استفاده: /untrust آیدی_کاربر"
        )
        return

    try:
        target_id = int(context.args[0])
    except ValueError:
        await update.effective_message.reply_text(
            "آیدی باید عدد باشد."
        )
        return

    with db() as c:
        c.execute(
            "DELETE FROM guard_trusted WHERE chat_id=? AND user_id=?",
            (chat.id, target_id)
        )

    write_guard_log(
        chat.id,
        target_id,
        "trusted_removed",
        f"توسط مدیر {update.effective_user.id}"
    )

    await update.effective_message.reply_text(
        f"✅ کاربر {target_id} از لیست سفید حذف شد."
    )


# ============================================================
# MENU BUTTONS
# ============================================================

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    user = query.from_user
    ensure_player(user)

    if query.data == "profile":
        await query.edit_message_text(
            f"👤 پروفایل {user.first_name}\n"
            f"🆔 {user.id}\n"
            f"💰 {get_points(user.id)} پوینت",
            reply_markup=main_menu()
        )

    elif query.data == "balance":
        await query.edit_message_text(
            f"💰 موجودی: {get_points(user.id)} پوینت",
            reply_markup=main_menu()
        )

    elif query.data == "daily":
        today = datetime.now(timezone.utc).date().isoformat()

        with db() as c:
            row = c.execute(
                "SELECT last_daily FROM players WHERE user_id=?",
                (user.id,)
            ).fetchone()

            if row and row["last_daily"] == today:
                msg = "⏳ جایزه امروزت رو قبلاً گرفتی."
            else:
                c.execute(
                    "UPDATE players SET points=points+100, last_daily=? "
                    "WHERE user_id=?",
                    (today, user.id)
                )
                msg = "🎁 ۱۰۰ پوینت گرفتی!"

        await query.edit_message_text(
            msg,
            reply_markup=main_menu()
        )

    elif query.data == "top":
        with db() as c:
            rows = c.execute(
                "SELECT first_name, points FROM players "
                "ORDER BY points DESC LIMIT 10"
            ).fetchall()

        lines = ["🏆 برترین‌ها"]

        lines += [
            f"{i}. {r['first_name']} — {r['points']}"
            for i, r in enumerate(rows, 1)
        ]

        await query.edit_message_text(
            "\n".join(lines),
            reply_markup=main_menu()
        )


# ============================================================
# ERROR HANDLER
# ============================================================

async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    log.exception(
        "Unhandled exception:",
        exc_info=context.error
    )


# ============================================================
# MAIN
# ============================================================

def main():
    if not TOKEN:
        raise RuntimeError(
            "BOT_TOKEN تنظیم نشده است. در Railway Variables آن را اضافه کن."
        )

    init_db()

    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))

    app.add_handler(CommandHandler("me", profile_cmd))
    app.add_handler(CommandHandler("balance", balance_cmd))
    app.add_handler(CommandHandler("daily", daily_cmd))
    app.add_handler(CommandHandler("top", top_cmd))
    app.add_handler(CommandHandler("pay", pay_cmd))

    app.add_handler(CommandHandler("stats", stats_cmd))

    app.add_handler(CommandHandler("guard", guard_command))
    app.add_handler(CommandHandler("warns", warns_cmd))
    app.add_handler(CommandHandler("guardlog", guardlog_cmd))
    app.add_handler(CommandHandler("guardstatus", guardstatus_cmd))

    app.add_handler(CommandHandler("lock", lock_cmd))
    app.add_handler(CommandHandler("unlock", unlock_cmd))

    app.add_handler(CommandHandler("mute", mute_cmd))
    app.add_handler(CommandHandler("unmute", unmute_cmd))

    app.add_handler(CommandHandler("unwarn", unwarn_cmd))
    app.add_handler(CommandHandler("raid", raid_cmd))
    app.add_handler(CommandHandler("trust", trust_cmd))
    app.add_handler(CommandHandler("untrust", untrust_cmd))

    # دستور حذف پیام
    app.add_handler(CommandHandler("del", del_cmd))

    # Specific callbacks before general menu callbacks.
    app.add_handler(
        CallbackQueryHandler(
            captcha_button,
            pattern=r"^captcha:"
        )
    )

    app.add_handler(
        CallbackQueryHandler(
            guard_button,
            pattern=r"^guard_(?:toggle_.*|refresh|open)$"
        )
    )

    app.add_handler(
        CallbackQueryHandler(
            button_handler,
            pattern=r"^(?:profile|balance|daily|top)$"
        )
    )

    group_filter = filters.ChatType.GROUPS & (
        filters.TEXT
        | filters.CAPTION
        | filters.StatusUpdate.NEW_CHAT_MEMBERS
    )

    app.add_handler(
        MessageHandler(group_filter, guard_message),
        group=1
    )

    app.add_error_handler(error_handler)

    log.info("CAT POINT + CAT GUARD is starting...")

    app.run_polling(
        allowed_updates=Update.ALL_TYPES
    )


if __name__ == "__main__":
    main()
