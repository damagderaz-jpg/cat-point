
import os
import re
import time
import random
import sqlite3
import logging
import asyncio
from collections import defaultdict, deque
from datetime import datetime, timezone

from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup,
    ChatPermissions
)
from telegram.constants import ChatType
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, ContextTypes, filters
)

# ==========================================
# CAT POINT + CAT GUARD
# ==========================================

TOKEN = os.getenv("BOT_TOKEN")
DATA_DIR = os.getenv("DATA_DIR", ".")
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "cat_point.db")

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(message)s",
    level=logging.INFO
)
log = logging.getLogger("CAT-GUARD")

RECENT_MESSAGES = defaultdict(lambda: deque(maxlen=500))
MESSAGE_TIMES = defaultdict(deque)
XP_COOLDOWN = {}
WARN_CACHE = defaultdict(int)
TRUST_CACHE = defaultdict(set)
SLOWMODE_CACHE = {}
CAPTCHA_PENDING = {}
MISSIONS = {}
RAID_MODE = set()

DEFAULT_SETTINGS = {
    "antispam": 1,
    "antilink": 1,
    "badwords": 1,
    "antiad": 1,
    "welcome": 1,
    "antiforward": 0,
    "antibot": 1,
    "captcha": 1,
    "raid": 1
}

# ==========================================
# DATABASE
# ==========================================

def db():
    return sqlite3.connect(DB_PATH)

def init_db():
    con = db()
    cur = con.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS players(
        user_id INTEGER PRIMARY KEY,
        username TEXT,
        first_name TEXT,
        points INTEGER DEFAULT 0,
        xp INTEGER DEFAULT 0,
        level INTEGER DEFAULT 1,
        last_daily TEXT
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS guard_settings(
        chat_id INTEGER,
        setting TEXT,
        value INTEGER,
        PRIMARY KEY(chat_id, setting)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS guard_warnings(
        chat_id INTEGER,
        user_id INTEGER,
        count INTEGER DEFAULT 0,
        PRIMARY KEY(chat_id, user_id)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS guard_logs(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER,
        text TEXT,
        created_at TEXT
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS guard_trusted(
        chat_id INTEGER,
        user_id INTEGER,
        PRIMARY KEY(chat_id, user_id)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS allowed_domains(
        chat_id INTEGER,
        domain TEXT,
        PRIMARY KEY(chat_id, domain)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS inventory(
        user_id INTEGER,
        item TEXT,
        PRIMARY KEY(user_id, item)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS missions(
        user_id INTEGER,
        day TEXT,
        messages INTEGER DEFAULT 0,
        claimed INTEGER DEFAULT 0,
        PRIMARY KEY(user_id, day)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS group_config(
        chat_id INTEGER PRIMARY KEY,
        welcome_text TEXT DEFAULT ''
    )
    """)

    con.commit()
    con.close()

def setting(chat_id, name):
    con = db()
    cur = con.cursor()
    cur.execute(
        "SELECT value FROM guard_settings WHERE chat_id=? AND setting=?",
        (chat_id, name)
    )
    row = cur.fetchone()
    con.close()
    return row[0] if row else DEFAULT_SETTINGS.get(name, 0)

def set_setting(chat_id, name, value):
    con = db()
    con.execute("""
    INSERT OR REPLACE INTO guard_settings(chat_id,setting,value)
    VALUES(?,?,?)
    """, (chat_id, name, value))
    con.commit()
    con.close()

def log_event(chat_id, text):
    con = db()
    con.execute(
        "INSERT INTO guard_logs(chat_id,text,created_at) VALUES(?,?,?)",
        (chat_id, text, datetime.now(timezone.utc).isoformat())
    )
    con.commit()
    con.close()

def ensure_player(user):
    con = db()
    con.execute("""
    INSERT OR IGNORE INTO players(user_id,username,first_name)
    VALUES(?,?,?)
    """, (user.id, user.username or "", user.first_name or ""))
    con.execute("""
    UPDATE players SET username=?,first_name=? WHERE user_id=?
    """, (user.username or "", user.first_name or "", user.id))
    con.commit()
    con.close()

def get_player(user_id):
    con = db()
    row = con.execute(
        "SELECT points,xp,level FROM players WHERE user_id=?",
        (user_id,)
    ).fetchone()
    con.close()
    return row or (0, 0, 1)

def add_points(user_id, amount):
    con = db()
    con.execute(
        "UPDATE players SET points=points+? WHERE user_id=?",
        (amount, user_id)
    )
    con.commit()
    con.close()

def add_xp(user_id, amount):
    con = db()
    con.execute(
        "UPDATE players SET xp=xp+? WHERE user_id=?",
        (amount, user_id)
    )
    row = con.execute(
        "SELECT xp,level FROM players WHERE user_id=?",
        (user_id,)
    ).fetchone()

    xp, level = row
    new_level = max(1, xp // 100 + 1)

    if new_level > level:
        con.execute(
            "UPDATE players SET level=? WHERE user_id=?",
            (new_level, user_id)
        )

    con.commit()
    con.close()
    return new_level > level

# ==========================================
# HELPERS
# ==========================================

async def is_admin(update, user_id=None):
    chat = update.effective_chat
    user_id = user_id or update.effective_user.id

    try:
        member = await update.get_bot().get_chat_member(
            chat.id, user_id
        )
        return member.status in ("administrator", "creator")
    except Exception:
        return False

async def admin_required(update):
    if update.effective_chat.type == ChatType.PRIVATE:
        await update.message.reply_text("این دستور مخصوص گروه است.")
        return False

    if not await is_admin(update):
        await update.message.reply_text("فقط مدیران می‌توانند این دستور را اجرا کنند.")
        return False

    return True

async def get_target(update):
    if update.message.reply_to_message:
        return update.message.reply_to_message.from_user

    args = update.message.text.split()
    if len(args) > 1 and args[1].isdigit():
        try:
            member = await update.get_bot().get_chat_member(
                update.effective_chat.id, int(args[1])
            )
            return member.user
        except Exception:
            pass

    return None

async def bot_can(update, permission):
    try:
        member = await update.get_bot().get_chat_member(
            update.effective_chat.id,
            update.get_bot().id
        )
        return member.status == "creator" or (
            member.status == "administrator"
            and bool(getattr(member, permission, False))
        )
    except Exception:
        return False

# ==========================================
# MAIN MENU
# ==========================================

def main_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("👤 پروفایل", callback_data="profile"),
            InlineKeyboardButton("🎁 جایزه روزانه", callback_data="daily")
        ],
        [
            InlineKeyboardButton("🏆 جدول امتیازات", callback_data="top"),
            InlineKeyboardButton("🛒 فروشگاه", callback_data="shop")
        ],
        [
            InlineKeyboardButton("🛡 پنل نگهبان", callback_data="panel")
        ]
    ])

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    ensure_player(user)
    await update.message.reply_text(
        f"🐱 سلام {user.first_name}!\n\n"
        "به CAT POINT خوش اومدی!\n"
        "برای دیدن امکانات از دکمه‌ها استفاده کن.",
        reply_markup=main_keyboard()
    )

async def help_cmd(update, context):
    text = """
🐱 CAT POINT + CAT GUARD

👤 بخش کاربران:
/me
/balance
/daily
/top
/pay
/shop
/buy
/mission

🛡 مدیریت گروه:
/panel
/stats
/guard
/guardstatus
/guardlog
/warn
/unwarn
/mute
/unmute
/ban
/unban
/kick
/del
/purge
/pin
/slowmode
/admins
/id
/report
/lock
/unlock
/raid
/trust
/untrust
/allowdomain
/unallowdomain
/setwelcome
/backup
"""
    await update.message.reply_text(text)

async def profile(update, context):
    user = update.effective_user
    ensure_player(user)
    points, xp, level = get_player(user.id)

    await update.message.reply_text(
        f"👤 پروفایل {user.first_name}\n\n"
        f"💰 امتیاز: {points}\n"
        f"⭐ XP: {xp}\n"
        f"🏅 لول: {level}\n"
        f"🆔 آیدی: {user.id}"
    )

async def balance(update, context):
    ensure_player(update.effective_user)
    points, _, _ = get_player(update.effective_user.id)
    await update.message.reply_text(f"💰 موجودی شما: {points}")

async def daily(update, context):
    user = update.effective_user
    ensure_player(user)
    today = datetime.now(timezone.utc).date().isoformat()

    con = db()
    row = con.execute(
        "SELECT last_daily FROM players WHERE user_id=?",
        (user.id,)
    ).fetchone()

    if row and row[0] == today:
        con.close()
        await update.message.reply_text("⏳ جایزه امروزت رو قبلاً گرفتی.")
        return

    reward = random.randint(50, 200)
    con.execute(
        "UPDATE players SET points=points+?,last_daily=? WHERE user_id=?",
        (reward, today, user.id)
    )
    con.commit()
    con.close()

    await update.message.reply_text(
        f"🎁 جایزه روزانه دریافت شد!\n💰 +{reward} امتیاز"
    )

async def top(update, context):
    con = db()
    rows = con.execute("""
    SELECT first_name,points,level
    FROM players ORDER BY points DESC LIMIT 10
    """).fetchall()
    con.close()

    text = "🏆 برترین کاربران CAT POINT\n\n"
    for i, row in enumerate(rows, 1):
        text += f"{i}. {row[0]} — 💰 {row[1]} | Lv.{row[2]}\n"

    await update.message.reply_text(text)

async def pay(update, context):
    if len(context.args) < 2:
        await update.message.reply_text(
            "روش استفاده:\n/pay آیدی مقدار\nیا روی پیام کاربر ریپلای کن و بنویس /pay مقدار"
        )
        return

    target = await get_target(update)
    if update.message.reply_to_message:
        amount_text = context.args[0]
    else:
        amount_text = context.args[1]

    if not target or not amount_text.isdigit():
        await update.message.reply_text("اطلاعات انتقال درست نیست.")
        return

    amount = int(amount_text)
    sender = update.effective_user

    if amount <= 0 or target.id == sender.id:
        await update.message.reply_text("مقدار یا مقصد نامعتبر است.")
        return

    ensure_player(sender)
    ensure_player(target)

    points, _, _ = get_player(sender.id)
    if points < amount:
        await update.message.reply_text("موجودی کافی نیست.")
        return

    con = db()
    con.execute(
        "UPDATE players SET points=points-? WHERE user_id=?",
        (amount, sender.id)
    )
    con.execute(
        "UPDATE players SET points=points+? WHERE user_id=?",
        (amount, target.id)
    )
    con.commit()
    con.close()

    await update.message.reply_text(
        f"✅ {amount} امتیاز به {target.first_name} منتقل شد."
    )

# ==========================================
# SHOP + MISSIONS
# ==========================================

SHOP = {
    "badge": 200,
    "vip": 500,
    "legend": 1000
}

async def shop(update, context):
    await update.message.reply_text(
        "🛒 فروشگاه CAT POINT\n\n"
        "🏷 badge — 200 امتیاز\n"
        "💎 vip — 500 امتیاز\n"
        "👑 legend — 1000 امتیاز\n\n"
        "خرید:\n/buy badge"
    )

async def buy(update, context):
    if not context.args:
        await update.message.reply_text("مثال: /buy badge")
        return

    item = context.args[0].lower()
    if item not in SHOP:
        await update.message.reply_text("این آیتم وجود ندارد.")
        return

    user = update.effective_user
    ensure_player(user)
    points, _, _ = get_player(user.id)
    price = SHOP[item]

    if points < price:
        await update.message.reply_text("امتیاز کافی نداری.")
        return

    con = db()
    exists = con.execute(
        "SELECT 1 FROM inventory WHERE user_id=? AND item=?",
        (user.id, item)
    ).fetchone()

    if exists:
        con.close()
        await update.message.reply_text("این آیتم رو قبلاً خریدی.")
        return

    con.execute(
        "UPDATE players SET points=points-? WHERE user_id=?",
        (price, user.id)
    )
    con.execute(
        "INSERT INTO inventory(user_id,item) VALUES(?,?)",
        (user.id, item)
    )
    con.commit()
    con.close()

    await update.message.reply_text(f"✅ آیتم {item} خریداری شد!")

async def mission(update, context):
    user = update.effective_user
    ensure_player(user)
    today = datetime.now(timezone.utc).date().isoformat()

    con = db()
    row = con.execute(
        "SELECT messages,claimed FROM missions WHERE user_id=? AND day=?",
        (user.id, today)
    ).fetchone()
    con.close()

    count, claimed = row if row else (0, 0)

    await update.message.reply_text(
        "🎯 مأموریت روزانه\n\n"
        f"💬 پیام‌های ثبت‌شده: {count}/20\n"
        f"🎁 جایزه: 100 امتیاز\n"
        + ("✅ دریافت شده" if claimed else "برای دریافت جایزه پس از تکمیل: /mission")
    )

# ==========================================
# ADMIN COMMANDS
# ==========================================

async def warn(update, context):
    if not await admin_required(update):
        return

    target = await get_target(update)
    if not target:
        await update.message.reply_text("روی پیام کاربر ریپلای کن.")
        return

    if await is_admin(update, target.id):
        await update.message.reply_text("نمی‌توان به مدیر گروه اخطار داد.")
        return

    con = db()
    con.execute("""
    INSERT INTO guard_warnings(chat_id,user_id,count)
    VALUES(?,?,1)
    ON CONFLICT(chat_id,user_id)
    DO UPDATE SET count=count+1
    """, (update.effective_chat.id, target.id))
    count = con.execute(
        "SELECT count FROM guard_warnings WHERE chat_id=? AND user_id=?",
        (update.effective_chat.id, target.id)
    ).fetchone()[0]
    con.commit()
    con.close()

    log_event(update.effective_chat.id, f"WARN {target.id}: {count}")

    if count >= 3:
        try:
            await update.get_bot().restrict_chat_member(
                update.effective_chat.id,
                target.id,
                ChatPermissions(can_send_messages=False)
            )
            await update.message.reply_text(
                f"🔇 {target.first_name} به دلیل ۳ اخطار محدود شد."
            )
        except Exception:
            await update.message.reply_text("اخطار ثبت شد؛ محدودسازی انجام نشد.")
    else:
        await update.message.reply_text(
            f"⚠️ اخطار برای {target.first_name} ثبت شد. ({count}/3)"
        )

async def unwarn(update, context):
    if not await admin_required(update):
        return
    target = await get_target(update)
    if not target:
        await update.message.reply_text("روی پیام کاربر ریپلای کن.")
        return

    con = db()
    con.execute(
        "DELETE FROM guard_warnings WHERE chat_id=? AND user_id=?",
        (update.effective_chat.id, target.id)
    )
    con.commit()
    con.close()
    await update.message.reply_text("✅ اخطارهای کاربر پاک شد.")

async def mute(update, context):
    if not await admin_required(update):
        return
    target = await get_target(update)
    if not target or await is_admin(update, target.id):
        await update.message.reply_text("کاربر معتبر نیست یا مدیر است.")
        return

    minutes = 10
    if context.args and context.args[0].isdigit():
        minutes = max(1, min(int(context.args[0]), 10080))

    try:
        await update.get_bot().restrict_chat_member(
            update.effective_chat.id,
            target.id,
            ChatPermissions(can_send_messages=False),
            until_date=int(time.time()) + minutes * 60
        )
        await update.message.reply_text(
            f"🔇 {target.first_name} برای {minutes} دقیقه محدود شد."
        )
    except Exception:
        await update.message.reply_text("نتونستم کاربر رو محدود کنم.")

async def unmute(update, context):
    if not await admin_required(update):
        return
    target = await get_target(update)
    if not target:
        await update.message.reply_text("روی پیام کاربر ریپلای کن.")
        return

    try:
        await update.get_bot().restrict_chat_member(
            update.effective_chat.id,
            target.id,
            ChatPermissions.all_permissions()
        )
        await update.message.reply_text("🔊 محدودیت کاربر برداشته شد.")
    except Exception:
        await update.message.reply_text("عملیات ناموفق بود.")

async def ban(update, context):
    if not await admin_required(update):
        return
    target = await get_target(update)
    if not target or await is_admin(update, target.id):
        await update.message.reply_text("کاربر معتبر نیست یا مدیر است.")
        return

    try:
        await update.get_bot().ban_chat_member(
            update.effective_chat.id, target.id
        )
        await update.message.reply_text("🚫 کاربر مسدود شد.")
    except Exception:
        await update.message.reply_text("نتونستم کاربر رو مسدود کنم.")

async def unban(update, context):
    if not await admin_required(update):
        return
    target = await get_target(update)
    if not target:
        await update.message.reply_text("آیدی کاربر رو وارد کن.")
        return

    try:
        await update.get_bot().unban_chat_member(
            update.effective_chat.id, target.id
        )
        await update.message.reply_text("✅ مسدودیت برداشته شد.")
    except Exception:
        await update.message.reply_text("عملیات ناموفق بود.")

async def kick(update, context):
    if not await admin_required(update):
        return
    target = await get_target(update)
    if not target or await is_admin(update, target.id):
        await update.message.reply_text("کاربر معتبر نیست یا مدیر است.")
        return

    try:
        await update.get_bot().ban_chat_member(
            update.effective_chat.id, target.id
        )
        await update.get_bot().unban_chat_member(
            update.effective_chat.id, target.id
        )
        await update.message.reply_text("👢 کاربر از گروه خارج شد.")
    except Exception:
        await update.message.reply_text("عملیات ناموفق بود.")

async def pin(update, context):
    if not await admin_required(update):
        return
    if not update.message.reply_to_message:
        await update.message.reply_text("روی پیام موردنظر ریپلای کن.")
        return
    try:
        await update.message.reply_to_message.pin()
        await update.message.reply_text("📌 پیام سنجاق شد.")
    except Exception:
        await update.message.reply_text("نتونستم پیام رو سنجاق کنم.")

async def admins(update, context):
    members = await update.get_bot().get_chat_administrators(
        update.effective_chat.id
    )
    text = "👮 مدیران گروه:\n\n"
    for member in members:
        text += f"• {member.user.first_name} — {member.user.id}\n"
    await update.message.reply_text(text)

async def user_id_cmd(update, context):
    target = update.message.reply_to_message.from_user if update.message.reply_to_message else update.effective_user
    await update.message.reply_text(
        f"👤 User ID: {target.id}\n💬 Chat ID: {update.effective_chat.id}"
    )

async def report(update, context):
    if not update.message.reply_to_message:
        await update.message.reply_text("برای گزارش، روی پیام موردنظر ریپلای کن.")
        return

    target = update.message.reply_to_message.from_user
    await update.message.reply_text(
        f"🚨 گزارش ثبت شد.\n"
        f"گزارش‌دهنده: {update.effective_user.first_name}\n"
        f"کاربر گزارش‌شده: {target.first_name}\n"
        f"آیدی: {target.id}"
    )
    log_event(
        update.effective_chat.id,
        f"REPORT by {update.effective_user.id} about {target.id}"
    )

# ==========================================
# DELETE MESSAGES
# ==========================================

async def del_cmd(update, context):
    if not await admin_required(update):
        return

    if not await bot_can(update, "can_delete_messages"):
        await update.message.reply_text("ربات اجازه حذف پیام‌ها رو نداره.")
        return

    chat_id = update.effective_chat.id
    ids = []

    if update.message.reply_to_message:
        ids = [
            update.message.reply_to_message.message_id,
            update.message.message_id
        ]
    else:
        if not context.args or not context.args[0].isdigit():
            await update.message.reply_text(
                "روش استفاده:\n/del 10\nیا روی پیام ریپلای کن و /del بزن."
            )
            return

        amount = max(1, min(int(context.args[0]), 100))
        ids = list(RECENT_MESSAGES[chat_id])[-amount:]
        ids.append(update.message.message_id)

    deleted = 0
    failed = 0

    for message_id in reversed(list(dict.fromkeys(ids))):
        try:
            await update.get_bot().delete_message(chat_id, message_id)
            deleted += 1
        except Exception:
            failed += 1

    log_event(chat_id, f"DELETE requested={len(ids)} deleted={deleted}")
    # پیام فرمان هم ممکن است حذف شده باشد؛ نتیجه در لاگ ذخیره می‌شود.

async def purge(update, context):
    if not await admin_required(update):
        return

    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("مثال: /purge 30")
        return

    await del_cmd(update, context)

# ==========================================
# LOCK / RAID / TRUST
# ==========================================

async def lock(update, context):
    if not await admin_required(update):
        return
    try:
        await update.get_bot().set_chat_permissions(
            update.effective_chat.id,
            ChatPermissions(can_send_messages=False)
        )
        await update.message.reply_text("🔒 گروه قفل شد.")
    except Exception:
        await update.message.reply_text("نتونستم گروه رو قفل کنم.")

async def unlock(update, context):
    if not await admin_required(update):
        return
    try:
        await update.get_bot().set_chat_permissions(
            update.effective_chat.id,
            ChatPermissions.all_permissions()
        )
        await update.message.reply_text("🔓 گروه باز شد.")
    except Exception:
        await update.message.reply_text("نتونستم گروه رو باز کنم.")

async def raid(update, context):
    if not await admin_required(update):
        return

    chat_id = update.effective_chat.id
    mode = context.args[0].lower() if context.args else "on"

    if mode == "on":
        RAID_MODE.add(chat_id)
        await update.message.reply_text("🚨 حالت ضدرید فعال شد.")
    else:
        RAID_MODE.discard(chat_id)
        await update.message.reply_text("✅ حالت ضدرید غیرفعال شد.")

async def trust(update, context):
    if not await admin_required(update):
        return
    target = await get_target(update)
    if not target:
        await update.message.reply_text("روی پیام کاربر ریپلای کن.")
        return

    con = db()
    con.execute(
        "INSERT OR IGNORE INTO guard_trusted(chat_id,user_id) VALUES(?,?)",
        (update.effective_chat.id, target.id)
    )
    con.commit()
    con.close()
    await update.message.reply_text("✅ کاربر به لیست مطمئن‌ها اضافه شد.")

async def untrust(update, context):
    if not await admin_required(update):
        return
    target = await get_target(update)
    if not target:
        await update.message.reply_text("روی پیام کاربر ریپلای کن.")
        return

    con = db()
    con.execute(
        "DELETE FROM guard_trusted WHERE chat_id=? AND user_id=?",
        (update.effective_chat.id, target.id)
    )
    con.commit()
    con.close()
    await update.message.reply_text("کاربر از لیست مطمئن‌ها حذف شد.")

# ==========================================
# DOMAIN WHITELIST
# ==========================================

def clean_domain(value):
    value = value.lower().strip()
    value = re.sub(r"^https?://", "", value)
    value = value.split("/")[0].split(":")[0]
    return value.lstrip("www.")

async def allowdomain(update, context):
    if not await admin_required(update):
        return
    if not context.args:
        await update.message.reply_text("مثال: /allowdomain example.com")
        return

    domain = clean_domain(context.args[0])
    con = db()
    con.execute(
        "INSERT OR IGNORE INTO allowed_domains(chat_id,domain) VALUES(?,?)",
        (update.effective_chat.id, domain)
    )
    con.commit()
    con.close()
    await update.message.reply_text(f"✅ دامنه {domain} مجاز شد.")

async def unallowdomain(update, context):
    if not await admin_required(update):
        return
    if not context.args:
        await update.message.reply_text("مثال: /unallowdomain example.com")
        return

    domain = clean_domain(context.args[0])
    con = db()
    con.execute(
        "DELETE FROM allowed_domains WHERE chat_id=? AND domain=?",
        (update.effective_chat.id, domain)
    )
    con.commit()
    con.close()
    await update.message.reply_text("دامنه حذف شد.")

def domain_allowed(chat_id, url):
    domain = clean_domain(url)
    con = db()
    rows = con.execute(
        "SELECT domain FROM allowed_domains WHERE chat_id=?",
        (chat_id,)
    ).fetchall()
    con.close()

    return any(
        domain == row[0] or domain.endswith("." + row[0])
        for row in rows
    )

# ==========================================
# GUARD SETTINGS PANEL
# ==========================================

async def panel(update, context):
    if not await admin_required(update):
        return

    chat_id = update.effective_chat.id
    buttons = []

    for name in DEFAULT_SETTINGS:
        status = "🟢" if setting(chat_id, name) else "🔴"
        buttons.append([
            InlineKeyboardButton(
                f"{status} {name}",
                callback_data=f"toggle:{name}"
            )
        ])

    await update.message.reply_text(
        "🛡 پنل امنیتی CAT GUARD",
        reply_markup=InlineKeyboardMarkup(buttons)
    )

async def guard_status(update, context):
    chat_id = update.effective_chat.id
    text = "🛡 وضعیت امنیت گروه\n\n"
    for name in DEFAULT_SETTINGS:
        status = "فعال ✅" if setting(chat_id, name) else "خاموش ❌"
        text += f"{name}: {status}\n"
    await update.message.reply_text(text)

async def guard_logs(update, context):
    if not await admin_required(update):
        return
    con = db()
    rows = con.execute(
        "SELECT text,created_at FROM guard_logs WHERE chat_id=? ORDER BY id DESC LIMIT 15",
        (update.effective_chat.id,)
    ).fetchall()
    con.close()

    text = "📋 گزارش امنیتی:\n\n"
    for item, date in rows:
        text += f"• {item}\n"
    await update.message.reply_text(text[:4000])

async def stats(update, context):
    con = db()
    players = con.execute("SELECT COUNT(*) FROM players").fetchone()[0]
    total = con.execute("SELECT SUM(points) FROM players").fetchone()[0] or 0
    con.close()

    await update.message.reply_text(
        f"📊 آمار CAT POINT\n\n"
        f"👥 کاربران ثبت‌شده: {players}\n"
        f"💰 مجموع امتیازها: {total}"
    )

# ==========================================
# WELCOME + CUSTOM WELCOME
# ==========================================

async def setwelcome(update, context):
    if not await admin_required(update):
        return
    if not context.args:
        await update.message.reply_text("مثال: /setwelcome سلام {name} به گروه خوش اومدی!")
        return

    welcome_text = " ".join(context.args)
    con = db()
    con.execute("""
    INSERT INTO group_config(chat_id,welcome_text)
    VALUES(?,?)
    ON CONFLICT(chat_id)
    DO UPDATE SET welcome_text=excluded.welcome_text
    """, (update.effective_chat.id, welcome_text))
    con.commit()
    con.close()
    await update.message.reply_text("✅ متن خوش‌آمدگویی ذخیره شد.")

async def new_members(update, context):
    chat = update.effective_chat
    if not setting(chat.id, "welcome"):
        return

    con = db()
    row = con.execute(
        "SELECT welcome_text FROM group_config WHERE chat_id=?",
        (chat.id,)
    ).fetchone()
    con.close()

    template = row[0] if row and row[0] else "🐱 به گروه خوش اومدی {name}!"
    for user in update.message.new_chat_members:
        ensure_player(user)
        await update.message.reply_text(
            template.replace("{name}", user.first_name)
        )

# ==========================================
# CAPTCHA
# ==========================================

async def captcha_member(update, context):
    chat = update.effective_chat

    if not setting(chat.id, "captcha"):
        return

    for user in update.message.new_chat_members:
        if user.is_bot:
            continue

        a = random.randint(1, 9)
        b = random.randint(1, 9)
        answer = a + b
        CAPTCHA_PENDING[(chat.id, user.id)] = answer

        try:
            await context.bot.restrict_chat_member(
                chat.id,
                user.id,
                ChatPermissions(can_send_messages=False)
            )
        except Exception:
            pass

        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton(
                f"🔢 جواب: {a+b}",
                callback_data=f"captcha:{user.id}:{answer}"
            )
        ], [
            InlineKeyboardButton(
                "❌ اشتباه",
                callback_data=f"captcha_fail:{user.id}"
            )
        ]])

        await context.bot.send_message(
            chat.id,
            f"🔐 {user.first_name} برای تأیید ورود روی جواب درست بزن.",
            reply_markup=keyboard
        )

# ==========================================
# CALLBACKS
# ==========================================

async def callbacks(update, context):
    query = update.callback_query
    await query.answer()
    data = query.data
    user = query.from_user

    if data == "profile":
        ensure_player(user)
        points, xp, level = get_player(user.id)
        await query.message.reply_text(
            f"👤 {user.first_name}\n💰 {points}\n⭐ XP: {xp}\n🏅 Level: {level}"
        )

    elif data == "daily":
        await query.message.reply_text("برای جایزه روزانه دستور /daily رو بزن.")

    elif data == "top":
        await query.message.reply_text("برای جدول امتیازات دستور /top رو بزن.")

    elif data == "shop":
        await query.message.reply_text(
            "🛒 فروشگاه:\n/buy badge\n/buy vip\n/buy legend"
        )

    elif data == "panel":
        await query.message.reply_text("برای پنل مدیریت دستور /panel رو بزن.")

    elif data.startswith("toggle:"):
        if not await is_admin(
            type("obj", (), {
                "effective_chat": query.message.chat,
                "effective_user": user,
                "get_bot": lambda self: context.bot
            })()
        ):
            await query.answer("فقط مدیران!", show_alert=True)
            return

        name = data.split(":", 1)[1]
        value = 0 if setting(query.message.chat.id, name) else 1
        set_setting(query.message.chat.id, name, value)
        await query.edit_message_text(
            f"تنظیم {name}: {'فعال شد ✅' if value else 'خاموش شد ❌'}"
        )

    elif data.startswith("captcha:"):
        _, uid, answer = data.split(":")
        if user.id != int(uid):
            await query.answer("این کپچا برای شما نیست.", show_alert=True)
            return

        expected = CAPTCHA_PENDING.get((query.message.chat.id, user.id))
        if expected is not None and int(answer) == expected:
            CAPTCHA_PENDING.pop((query.message.chat.id, user.id), None)
            await context.bot.restrict_chat_member(
                query.message.chat.id,
                user.id,
                ChatPermissions.all_permissions()
            )
            await query.edit_message_text("✅ ورود تأیید شد.")
        else:
            await query.answer("پاسخ درست نیست.", show_alert=True)

    elif data.startswith("captcha_fail:"):
        _, uid = data.split(":")
        if user.id != int(uid):
            return
        await query.answer("پاسخ درست رو انتخاب کن.", show_alert=True)

# ==========================================
# MESSAGE GUARD
# ==========================================

BAD_WORDS = [
    "spamword1",
    "spamword2"
]

URL_PATTERN = re.compile(
    r"(https?://\S+|www\.\S+|t\.me/\S+)",
    re.IGNORECASE
)

async def guard_message(update, context):
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user

    if not message or not user or chat.type == ChatType.PRIVATE:
        return

    RECENT_MESSAGES[chat.id].append(message.message_id)
    ensure_player(user)

    if user.is_bot:
        return

    if await is_admin(update, user.id):
        return

    con = db()
    trusted = con.execute(
        "SELECT 1 FROM guard_trusted WHERE chat_id=? AND user_id=?",
        (chat.id, user.id)
    ).fetchone()
    con.close()

    if trusted:
        return

    text = message.text or message.caption or ""

    # XP and mission tracking
    now = time.time()
    key = (chat.id, user.id)

    if now - XP_COOLDOWN.get(key, 0) > 60:
        XP_COOLDOWN[key] = now
        level_up = add_xp(user.id, random.randint(3, 8))
        if level_up:
            try:
                await message.reply_text("🎉 تبریک! لول جدید گرفتی!")
            except Exception:
                pass

    today = datetime.now(timezone.utc).date().isoformat()
    con = db()
    con.execute("""
    INSERT INTO missions(user_id,day,messages)
    VALUES(?,?,1)
    ON CONFLICT(user_id,day)
    DO UPDATE SET messages=messages+1
    """, (user.id, today))
    row = con.execute(
        "SELECT messages,claimed FROM missions WHERE user_id=? AND day=?",
        (user.id, today)
    ).fetchone()
    con.commit()
    con.close()

    if row and row[0] >= 20 and not row[1]:
        con = db()
        con.execute(
            "UPDATE missions SET claimed=1 WHERE user_id=? AND day=?",
            (user.id, today)
        )
        con.execute(
            "UPDATE players SET points=points+100 WHERE user_id=?",
            (user.id,)
        )
        con.commit()
        con.close()
        await message.reply_text("🎯 مأموریت تکمیل شد! ۱۰۰ امتیاز گرفتی.")

    # Raid protection
    if chat.id in RAID_MODE and setting(chat.id, "raid"):
        try:
            await message.delete()
        except Exception:
            pass
        return

    # Anti spam
    if setting(chat.id, "antispam"):
        queue = MESSAGE_TIMES[key]
        queue.append(now)

        while queue and now - queue[0] > 8:
            queue.popleft()

        if len(queue) >= 6:
            try:
                await message.delete()
                await context.bot.restrict_chat_member(
                    chat.id,
                    user.id,
                    ChatPermissions(can_send_messages=False),
                    until_date=int(time.time()) + 60
                )
                log_event(chat.id, f"ANTISPAM {user.id}")
            except Exception:
                pass
            return

    # Anti links
    if setting(chat.id, "antilink") and URL_PATTERN.search(text):
        links = URL_PATTERN.findall(text)
        if any(not domain_allowed(chat.id, link) for link in links):
            try:
                await message.delete()
                log_event(chat.id, f"ANTILINK {user.id}")
            except Exception:
                pass
            return

    # Bad words
    if setting(chat.id, "badwords") and text:
        if any(word in text.lower() for word in BAD_WORDS):
            try:
                await message.delete()
                log_event(chat.id, f"BADWORD {user.id}")
            except Exception:
                pass
            return

    # Anti advertisement
    if setting(chat.id, "antiad") and text:
        if len(URL_PATTERN.findall(text)) >= 3:
            try:
                await message.delete()
                log_event(chat.id, f"ANTIAD {user.id}")
            except Exception:
                pass
            return

    # Anti forwarded messages
    if setting(chat.id, "antiforward"):
        if message.forward_origin:
            try:
                await message.delete()
            except Exception:
                pass

# ==========================================
# SLOWMODE
# ==========================================

async def slowmode(update, context):
    if not await admin_required(update):
        return

    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("مثال: /slowmode 10\nبرای خاموش کردن: /slowmode 0")
        return

    seconds = max(0, min(int(context.args[0]), 3600))
    SLOWMODE_CACHE[update.effective_chat.id] = seconds
    await update.message.reply_text(
        f"🐢 اسلومود برنامه‌ای روی {seconds} ثانیه تنظیم شد."
    )

# ==========================================
# BACKUP
# ==========================================

async def backup(update, context):
    if not await admin_required(update):
        return

    try:
        await context.bot.send_document(
            update.effective_chat.id,
            document=open(DB_PATH, "rb"),
            filename="cat_point_backup.db",
            caption="💾 بکاپ دیتابیس CAT POINT"
        )
    except Exception:
        await update.message.reply_text("ساخت بکاپ ناموفق بود.")

# ==========================================
# APPLICATION
# ==========================================

async def error_handler(update, context):
    log.exception("Bot error: %s", context.error)

def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN تنظیم نشده است.")

    init_db()

    app = Application.builder().token(TOKEN).build()

    commands = {
        "start": start,
        "help": help_cmd,
        "me": profile,
        "balance": balance,
        "daily": daily,
        "top": top,
        "pay": pay,
        "shop": shop,
        "buy": buy,
        "mission": mission,
        "panel": panel,
        "stats": stats,
        "guardstatus": guard_status,
        "guardlog": guard_logs,
        "warn": warn,
        "unwarn": unwarn,
        "mute": mute,
        "unmute": unmute,
        "ban": ban,
        "unban": unban,
        "kick": kick,
        "del": del_cmd,
        "purge": purge,
        "pin": pin,
        "admins": admins,
        "id": user_id_cmd,
        "report": report,
        "lock": lock,
        "unlock": unlock,
        "raid": raid,
        "trust": trust,
        "untrust": untrust,
        "allowdomain": allowdomain,
        "unallowdomain": unallowdomain,
        "setwelcome": setwelcome,
        "backup": backup,
        "slowmode": slowmode
    }

    for name, handler in commands.items():
        app.add_handler(CommandHandler(name, handler), group=0)

    app.add_handler(CallbackQueryHandler(callbacks), group=0)

    # Track every group message, including media
    app.add_handler(
        MessageHandler(
            filters.ChatType.GROUPS & ~filters.StatusUpdate.ALL,
            guard_message
        ),
        group=1
    )

    app.add_handler(
        MessageHandler(
            filters.StatusUpdate.NEW_CHAT_MEMBERS,
            new_members
        ),
        group=1
    )

    app.add_error_handler(error_handler)

    log.info("CAT POINT + CAT GUARD started.")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
