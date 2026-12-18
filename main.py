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

# In-memory anti-spam tracking (clears when bot restarts)
MESSAGE_TIMES = defaultdict(deque)
RECENT_TEXTS = defaultdict(deque)
JOIN_TIMES = defaultdict(deque)
CAPTCHA_PENDING = {}  # (chat_id, user_id): timestamp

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
BAD_WORDS = {"کص", "کسکش", "جنده", "حرومزاده"}  # Edit or remove as needed.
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
    target_id = user_id or (update.effective_user.id if update.effective_user else 0)
    try:
        member = await context.bot.get_chat_member(chat.id, target_id)
        return is_admin_member(member)
    except Exception:
        return False


def write_guard_log(chat_id, user_id, action, details=""):
    with db() as c:
        c.execute(
            "INSERT INTO guard_logs(chat_id, user_id, action, details, created_at) VALUES(?,?,?,?,?)",
            (chat_id, user_id, action, details[:300], datetime.now(timezone.utc).isoformat())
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
        [InlineKeyboardButton("👤 پروفایل", callback_data="profile"),
         InlineKeyboardButton("💰 موجودی", callback_data="balance")],
        [InlineKeyboardButton("🎁 جایزه روزانه", callback_data="daily"),
         InlineKeyboardButton("🏆 برترین‌ها", callback_data="top")],
        [InlineKeyboardButton("🛡 پنل نگهبان گروه", callback_data="guard_open")]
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
        rows.append([InlineKeyboardButton(
            f"{label}: {state}", callback_data=f"guard_toggle_{key}"
        )])
    rows.append([InlineKeyboardButton("🔄 تازه‌سازی", callback_data="guard_refresh")])
    return InlineKeyboardMarkup(rows)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    ensure_player(user)
    await update.effective_message.reply_text(
        f"🐾 سلام {user.first_name}!\nبه CAT POINT خوش اومدی.",
        reply_markup=main_menu()
    )


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.effective_message.reply_text(
        "دستورها:\n"
        "/start - شروع\n"
        "/me - پروفایل\n"
        "/balance - موجودی\n"
        "/daily - جایزه روزانه\n"
        "/top - جدول برترین‌ها\n"
        "/pay آیدی مقدار - انتقال پوینت\n"
        "/guard - پنل نگهبان (فقط مدیر گروه)\n"
        "/warns - تعداد اخطارهای شما\n"
        "/guardstatus - وضعیت امنیت گروه (مدیر)\n"
        "/guardlog - گزارش تخلفات (مدیر)\n"
        "/lock و /unlock - قفل و بازکردن گروه (مدیر)\n"
        "/unwarn آیدی - پاک‌کردن اخطار کاربر (مدیر)\n"
        "/raid on|off - حالت ضد‌رِید (مدیر)\n"
        "/trust آیدی و /untrust آیدی - مدیریت لیست سفید (مدیر)"
    )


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
            "SELECT last_daily FROM players WHERE user_id=?", (user.id,)
        ).fetchone()
        if row and row["last_daily"] == today:
            await update.effective_message.reply_text("⏳ جایزه امروزت رو قبلاً گرفتی.")
            return
        c.execute(
            "UPDATE players SET points=points+100, last_daily=? WHERE user_id=?",
            (today, user.id)
        )
    await update.effective_message.reply_text("🎁 ۱۰۰ پوینت جایزه روزانه گرفتی!")


async def top_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    with db() as c:
        rows = c.execute(
            "SELECT first_name, points FROM players ORDER BY points DESC LIMIT 10"
        ).fetchall()
    if not rows:
        await update.effective_message.reply_text("هنوز بازیکنی ثبت نشده.")
        return
    lines = ["🏆 جدول ۱۰ نفر برتر"]
    for i, row in enumerate(rows, 1):
        lines.append(f"{i}. {row['first_name']} — {row['points']} پوینت")
    await update.effective_message.reply_text("\n".join(lines))


async def pay_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if len(context.args) != 2:
        await update.effective_message.reply_text("روش استفاده:\n/pay آیدی_کاربر مقدار")
        return
    try:
        target_id, amount = int(context.args[0]), int(context.args[1])
    except ValueError:
        await update.effective_message.reply_text("آیدی و مقدار باید عدد باشند.")
        return
    if amount <= 0 or amount > 100000:
        await update.effective_message.reply_text("مقدار انتقال معتبر نیست.")
        return
    if target_id == user.id:
        await update.effective_message.reply_text("نمی‌تونی به خودت پوینت بدی.")
        return
    ensure_player(user)
    if get_points(user.id) < amount:
        await update.effective_message.reply_text("پوینت کافی نداری.")
        return
    with db() as c:
        target = c.execute(
            "SELECT user_id FROM players WHERE user_id=?", (target_id,)
        ).fetchone()
        if not target:
            await update.effective_message.reply_text("این کاربر هنوز بات رو /start نکرده.")
            return
        c.execute("UPDATE players SET points=points-? WHERE user_id=?", (amount, user.id))
        c.execute("UPDATE players SET points=points+? WHERE user_id=?", (amount, target_id))
    await update.effective_message.reply_text(f"✅ {amount} پوینت منتقل شد.")


async def guard_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text("این دستور رو داخل گروه بزن.")
        return
    if not await user_is_admin(update, context):
        await update.effective_message.reply_text("⛔ فقط مدیرهای گروه می‌تونن پنل نگهبان رو باز کنن.")
        return
    me = await context.bot.get_chat_member(chat.id, context.bot.id)
    if not is_admin_member(me):
        await update.effective_message.reply_text("⚠️ اول بات رو ادمین گروه کن.")
        return
    await update.effective_message.reply_text(
        "🛡 پنل CAT GUARD\nقابلیت‌های موردنظر رو روشن یا خاموش کن:",
        reply_markup=guard_keyboard(chat.id)
    )


async def auto_disable_raid(bot, chat_id, seconds):
    await asyncio.sleep(seconds)
    if get_setting(chat_id, "raid"):
        set_setting(chat_id, "raid", 0)
        write_guard_log(chat_id, 0, "raid_auto_off", "پایان زمان حالت ضد‌رِید")
        try:
            await bot.send_message(chat_id, "🟢 حالت ضد‌رِید به‌صورت خودکار خاموش شد.")
        except Exception:
            pass


async def captcha_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    try:
        _, chat_raw, user_raw = query.data.split(":")
        chat_id, expected_user = int(chat_raw), int(user_raw)
    except Exception:
        await query.answer("درخواست نامعتبر است.", show_alert=True)
        return

    if query.from_user.id != expected_user:
        await query.answer("این کپچا برای عضو دیگری است.", show_alert=True)
        return
    if (chat_id, expected_user) not in CAPTCHA_PENDING:
        await query.answer("این کپچا فعال نیست یا قبلاً تکمیل شده.", show_alert=True)
        return

    try:
        chat = await context.bot.get_chat(chat_id)
        permissions = chat.permissions or ChatPermissions(can_send_messages=True)
        await context.bot.restrict_chat_member(
            chat_id,
            expected_user,
            permissions=permissions
        )
        CAPTCHA_PENDING.pop((chat_id, expected_user), None)
        write_guard_log(chat_id, expected_user, "captcha_passed", "تأیید موفق کپچا")
        await query.answer("تأیید شد! خوش اومدی 🎉")
        await query.edit_message_text("✅ عضویت تأیید شد. حالا می‌تونی در گروه پیام بدی.")
    except Exception as e:
        log.warning("Captcha release failed: %s", e)
        await query.answer("بازکردن محدودیت انجام نشد؛ مدیر دسترسی بات را بررسی کند.", show_alert=True)


async def guard_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    chat = query.message.chat
    if not await user_is_admin(update, context):
        await query.answer("فقط مدیر گروه اجازه تغییر تنظیمات را دارد.", show_alert=True)
        return
    data = query.data
    if data == "guard_refresh" or data == "guard_open":
        await query.answer()
        await query.edit_message_reply_markup(reply_markup=guard_keyboard(chat.id))
        return
    key = data.replace("guard_toggle_", "", 1)
    if key not in DEFAULT_SETTINGS:
        await query.answer("تنظیم نامعتبر است.", show_alert=True)
        return
    set_setting(chat.id, key, not get_setting(chat.id, key))
    await query.answer("تنظیمات ذخیره شد.")
    await query.edit_message_reply_markup(reply_markup=guard_keyboard(chat.id))


async def warn_user(bot, chat_id, user_id, reason, message=None):
    with db() as c:
        c.execute("""
            INSERT INTO guard_warnings(chat_id, user_id, warnings)
            VALUES(?,?,1)
            ON CONFLICT(chat_id, user_id) DO UPDATE SET warnings=warnings+1
        """, (chat_id, user_id))
        row = c.execute(
            "SELECT warnings FROM guard_warnings WHERE chat_id=? AND user_id=?",
            (chat_id, user_id)
        ).fetchone()
        count = int(row["warnings"])
    write_guard_log(chat_id, user_id, "warning", f"{reason} | warning={count}")
    if message:
        try:
            await message.delete()
        except Exception as e:
            log.info("Could not delete message: %s", e)
    try:
        await bot.send_message(
            chat_id,
            f"⚠️ اخطار {count}/3\nدلیل: {reason}\n"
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
                permissions=ChatPermissions(can_send_messages=False),
                until_date=until
            )
            with db() as c:
                c.execute(
                    "DELETE FROM guard_warnings WHERE chat_id=? AND user_id=?",
                    (chat_id, user_id)
                )
            await bot.send_message(chat_id, f"🔇 کاربر {user_id} به مدت ۱۰ دقیقه محدود شد.")
        except Exception as e:
            log.warning("Could not restrict member: %s", e)


async def guard_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not message or not chat or chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return

    # New-member screening: welcome, bot review, anti-raid and captcha.
    if message.new_chat_members:
        for member in message.new_chat_members:
            if member.id == context.bot.id:
                continue

            now_join = time.monotonic()
            joins = JOIN_TIMES[chat.id]
            joins.append(now_join)
            while joins and now_join - joins[0] > 20:
                joins.popleft()

            # Five or more joins in 20 seconds triggers a 10-minute raid mode.
            if len(joins) >= 5 and not get_setting(chat.id, "raid"):
                set_setting(chat.id, "raid", 1)
                write_guard_log(chat.id, member.id, "raid_detected", f"{len(joins)} ورود در ۲۰ ثانیه")
                try:
                    await context.bot.send_message(
                        chat.id,
                        "🚨 حالت ضد‌رِید فعال شد! ورودهای جدید باید کپچا را تکمیل کنند. "
                        "برای خاموش‌کردن دستی: /raid off"
                    )
                except Exception:
                    pass
                asyncio.create_task(auto_disable_raid(context.bot, chat.id, 600))

            if get_setting(chat.id, "welcome"):
                try:
                    await message.reply_text(f"👋 به گروه خوش اومدی {member.first_name}!")
                except Exception:
                    pass

            if member.is_bot and get_setting(chat.id, "antibot"):
                write_guard_log(chat.id, member.id, "new_bot", "ربات تازه‌وارد؛ نیازمند بررسی مدیر")
                try:
                    await context.bot.send_message(
                        chat.id,
                        f"🤖 ربات تازه‌وارد: {member.first_name}\nمدیرها دسترسی‌هایش را بررسی کنند."
                    )
                except Exception:
                    pass
                continue

            if (get_setting(chat.id, "captcha") or get_setting(chat.id, "raid")) and not member.is_bot:
                try:
                    await context.bot.restrict_chat_member(
                        chat.id,
                        member.id,
                        permissions=ChatPermissions(can_send_messages=False)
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
                        f"🧩 {member.first_name}، برای ارسال پیام دکمه زیر رو بزن. "
                        "تا قبل از تأیید امکان ارسال پیام نداری.",
                        reply_markup=keyboard
                    )
                    write_guard_log(chat.id, member.id, "captcha_started", "عضو جدید نیازمند تأیید")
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

    if not reason and get_setting(chat.id, "antiforward"):
        if getattr(message, "forward_origin", None) is not None:
            reason = "ارسال پیام فورواردی"

    if not reason and get_setting(chat.id, "antilink") and LINK_RE.search(text_value):
        reason = "ارسال لینک"

    if not reason and get_setting(chat.id, "badwords"):
        lowered = text_value.casefold()
        if any(word in lowered for word in BAD_WORDS):
            reason = "استفاده از کلمات نامناسب"

    if not reason and get_setting(chat.id, "antiad"):
        # Basic ad detection: repeated promotional text or contact/link invitations.
        lowered = text_value.casefold()
        if ("تبلیغ" in lowered or "عضو شو" in lowered or "پیوی" in lowered) and len(text_value) > 35:
            reason = "تبلیغ"

    if not reason and get_setting(chat.id, "antispam"):
        recent = RECENT_TEXTS[key]
        normalized = re.sub(r"\s+", " ", text_value).casefold()
        recent.append((now, normalized))
        while recent and now - recent[0][0] > 20:
            recent.popleft()
        if sum(1 for _, old in recent if old == normalized) >= 3:
            reason = "ارسال پیام تکراری"

    if reason:
        await warn_user(context.bot, chat.id, user.id, reason, message)


async def warns_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text("این دستور مخصوص گروه است.")
        return
    with db() as c:
        row = c.execute(
            "SELECT warnings FROM guard_warnings WHERE chat_id=? AND user_id=?",
            (chat.id, user.id)
        ).fetchone()
    count = int(row["warnings"]) if row else 0
    await update.effective_message.reply_text(f"⚠️ تعداد اخطارهای تو: {count}/3")


async def guardlog_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text("این دستور مخصوص گروه است.")
        return
    if not await user_is_admin(update, context):
        await update.effective_message.reply_text("⛔ فقط مدیر گروه.")
        return
    with db() as c:
        rows = c.execute(
            "SELECT user_id, action, details, created_at FROM guard_logs "
            "WHERE chat_id=? ORDER BY id DESC LIMIT 10",
            (chat.id,)
        ).fetchall()
    if not rows:
        await update.effective_message.reply_text("📋 هنوز گزارشی ثبت نشده.")
        return
    lines = ["📋 آخرین رویدادهای امنیتی"]
    for row in rows:
        stamp = row["created_at"].replace("T", " ")[:16]
        lines.append(f"• {row['action']} | کاربر {row['user_id']}\n  {row['details']}\n  {stamp}")
    await update.effective_message.reply_text("\n".join(lines))


async def guardstatus_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text("این دستور مخصوص گروه است.")
        return
    if not await user_is_admin(update, context):
        await update.effective_message.reply_text("⛔ فقط مدیر گروه.")
        return
    labels = {
        "antispam": "ضداسپم", "antilink": "ضدلینک", "badwords": "فیلتر کلمات",
        "antiad": "ضدتبلیغ", "welcome": "خوشامدگویی",
        "antiforward": "ضدفوروارد", "antibot": "بررسی ربات تازه‌وارد",
        "captcha": "کپچای ورود", "raid": "حالت ضد‌رِید"
    }
    lines = ["🛡 وضعیت امنیت گروه"]
    for key, label in labels.items():
        lines.append(f"{'🟢' if get_setting(chat.id, key) else '⚪'} {label}")
    await update.effective_message.reply_text("\n".join(lines))


async def lock_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text("این دستور مخصوص گروه است.")
        return
    if not await user_is_admin(update, context):
        await update.effective_message.reply_text("⛔ فقط مدیر گروه.")
        return
    try:
        await context.bot.set_chat_permissions(chat.id, ChatPermissions.no_permissions())
        write_guard_log(chat.id, update.effective_user.id, "group_lock", "قفل گروه توسط مدیر")
        await update.effective_message.reply_text("🔒 گروه قفل شد. فقط مدیرها می‌توانند پیام بدهند.")
    except Exception as e:
        log.warning("Lock failed: %s", e)
        await update.effective_message.reply_text("❌ قفل گروه انجام نشد؛ دسترسی مدیریت بات را بررسی کن.")


async def unlock_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text("این دستور مخصوص گروه است.")
        return
    if not await user_is_admin(update, context):
        await update.effective_message.reply_text("⛔ فقط مدیر گروه.")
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
        write_guard_log(chat.id, update.effective_user.id, "group_unlock", "بازشدن گروه توسط مدیر")
        await update.effective_message.reply_text("🔓 گروه باز شد.")
    except Exception as e:
        log.warning("Unlock failed: %s", e)
        await update.effective_message.reply_text("❌ بازکردن گروه انجام نشد؛ دسترسی مدیریت بات را بررسی کن.")


async def unwarn_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text("این دستور مخصوص گروه است.")
        return
    if not await user_is_admin(update, context):
        await update.effective_message.reply_text("⛔ فقط مدیر گروه.")
        return
    if not context.args:
        await update.effective_message.reply_text("روش استفاده: /unwarn آیدی_کاربر")
        return
    try:
        target_id = int(context.args[0])
    except ValueError:
        await update.effective_message.reply_text("آیدی باید عدد باشد.")
        return
    with db() as c:
        c.execute("DELETE FROM guard_warnings WHERE chat_id=? AND user_id=?", (chat.id, target_id))
    write_guard_log(chat.id, update.effective_user.id, "warnings_reset", f"پاک‌کردن اخطارهای {target_id}")
    await update.effective_message.reply_text(f"✅ اخطارهای کاربر {target_id} پاک شد.")


async def raid_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text("این دستور مخصوص گروه است.")
        return
    if not await user_is_admin(update, context):
        await update.effective_message.reply_text("⛔ فقط مدیر گروه.")
        return
    if not context.args or context.args[0].lower() not in ("on", "off"):
        await update.effective_message.reply_text("روش استفاده: /raid on یا /raid off")
        return
    enabled = context.args[0].lower() == "on"
    set_setting(chat.id, "raid", enabled)
    write_guard_log(chat.id, update.effective_user.id, "raid_manual", "روشن" if enabled else "خاموش")
    await update.effective_message.reply_text(
        "🚨 حالت ضد‌رِید روشن شد." if enabled else "🟢 حالت ضد‌رِید خاموش شد."
    )


async def trust_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text("این دستور مخصوص گروه است.")
        return
    if not await user_is_admin(update, context):
        await update.effective_message.reply_text("⛔ فقط مدیر گروه.")
        return
    if not context.args:
        await update.effective_message.reply_text("روش استفاده: /trust آیدی_کاربر")
        return
    try:
        target_id = int(context.args[0])
    except ValueError:
        await update.effective_message.reply_text("آیدی باید عدد باشد.")
        return
    with db() as c:
        c.execute(
            "INSERT OR REPLACE INTO guard_trusted(chat_id,user_id,added_by,created_at) VALUES(?,?,?,?)",
            (chat.id, target_id, update.effective_user.id, datetime.now(timezone.utc).isoformat())
        )
    write_guard_log(chat.id, target_id, "trusted_added", f"توسط مدیر {update.effective_user.id}")
    await update.effective_message.reply_text(f"✅ کاربر {target_id} به لیست سفید اضافه شد.")


async def untrust_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    if chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        await update.effective_message.reply_text("این دستور مخصوص گروه است.")
        return
    if not await user_is_admin(update, context):
        await update.effective_message.reply_text("⛔ فقط مدیر گروه.")
        return
    if not context.args:
        await update.effective_message.reply_text("روش استفاده: /untrust آیدی_کاربر")
        return
    try:
        target_id = int(context.args[0])
    except ValueError:
        await update.effective_message.reply_text("آیدی باید عدد باشد.")
        return
    with db() as c:
        c.execute("DELETE FROM guard_trusted WHERE chat_id=? AND user_id=?", (chat.id, target_id))
    write_guard_log(chat.id, target_id, "trusted_removed", f"توسط مدیر {update.effective_user.id}")
    await update.effective_message.reply_text(f"✅ کاربر {target_id} از لیست سفید حذف شد.")


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user = query.from_user
    ensure_player(user)
    if query.data == "profile":
        await query.edit_message_text(
            f"👤 پروفایل {user.first_name}\n🆔 {user.id}\n💰 {get_points(user.id)} پوینت",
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
                "SELECT last_daily FROM players WHERE user_id=?", (user.id,)
            ).fetchone()
            if row and row["last_daily"] == today:
                msg = "⏳ جایزه امروزت رو قبلاً گرفتی."
            else:
                c.execute(
                    "UPDATE players SET points=points+100, last_daily=? WHERE user_id=?",
                    (today, user.id)
                )
                msg = "🎁 ۱۰۰ پوینت گرفتی!"
        await query.edit_message_text(msg, reply_markup=main_menu())
    elif query.data == "top":
        with db() as c:
            rows = c.execute(
                "SELECT first_name, points FROM players ORDER BY points DESC LIMIT 10"
            ).fetchall()
        lines = ["🏆 برترین‌ها"]
        lines += [f"{i}. {r['first_name']} — {r['points']}" for i, r in enumerate(rows, 1)]
        await query.edit_message_text("\n".join(lines), reply_markup=main_menu())


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    log.exception("Unhandled exception:", exc_info=context.error)


def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN تنظیم نشده است. در Railway Variables آن را اضافه کن.")
    init_db()
    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("me", profile_cmd))
    app.add_handler(CommandHandler("balance", balance_cmd))
    app.add_handler(CommandHandler("daily", daily_cmd))
    app.add_handler(CommandHandler("top", top_cmd))
    app.add_handler(CommandHandler("pay", pay_cmd))
    app.add_handler(CommandHandler("guard", guard_command))
    app.add_handler(CommandHandler("warns", warns_cmd))
    app.add_handler(CommandHandler("guardlog", guardlog_cmd))
    app.add_handler(CommandHandler("guardstatus", guardstatus_cmd))
    app.add_handler(CommandHandler("lock", lock_cmd))
    app.add_handler(CommandHandler("unlock", unlock_cmd))
    app.add_handler(CommandHandler("unwarn", unwarn_cmd))
    app.add_handler(CommandHandler("raid", raid_cmd))
    app.add_handler(CommandHandler("trust", trust_cmd))
    app.add_handler(CommandHandler("untrust", untrust_cmd))

    # Specific callbacks must be registered before general menu callbacks.
    app.add_handler(CallbackQueryHandler(captcha_button, pattern=r"^captcha:"))
    app.add_handler(CallbackQueryHandler(guard_button, pattern=r"^guard_(?:toggle_.*|refresh|open)$"))
    app.add_handler(CallbackQueryHandler(button_handler, pattern=r"^(?:profile|balance|daily|top)$"))

    group_filter = filters.ChatType.GROUPS & (
        filters.TEXT | filters.CAPTION | filters.StatusUpdate.NEW_CHAT_MEMBERS
    )
    app.add_handler(MessageHandler(group_filter, guard_message), group=1)
    app.add_error_handler(error_handler)

    log.info("CAT POINT + CAT GUARD is starting...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
