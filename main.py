import os
import re
import time
import random
import sqlite3
import logging
import secrets
from collections import defaultdict, deque
from datetime import datetime, timezone
from types import SimpleNamespace
from urllib.parse import urlparse

from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup,
    ChatPermissions
)
from telegram.constants import ChatType
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, ContextTypes, filters
)

# =====================================================
# CAT POINT + CAT GUARD
# =====================================================

TOKEN = os.getenv("BOT_TOKEN")
DATA_DIR = os.getenv("DATA_DIR", ".")
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "cat_point.db")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)
log = logging.getLogger("CAT-GUARD")

RECENT_MESSAGES = defaultdict(lambda: deque(maxlen=500))
MESSAGE_TIMES = defaultdict(deque)
XP_COOLDOWN = {}
CAPTCHA_PENDING = {}
RAID_MODE = set()
SLOWMODE_CACHE = {}
SLOWMODE_TIMES = {}

# بازی‌های فعال
GAMES = {}
CHALLENGES = {}

SETTINGS = {
    "antispam": "ضداسپم",
    "antilink": "ضدلینک",
    "badwords": "فیلتر کلمات نامناسب",
    "antiad": "ضدتبلیغات",
    "welcome": "خوش‌آمدگویی",
    "antiforward": "ضدفوروارد",
    "antibot": "ضدربات",
    "captcha": "تأیید ورود",
    "raid": "ضدرید"
}

# =====================================================
# دیتابیس
# =====================================================

def db():
    return sqlite3.connect(DB_PATH, timeout=20)


def init_db():
    con = db()
    cur = con.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS players(
        user_id INTEGER PRIMARY KEY,
        username TEXT DEFAULT '',
        first_name TEXT DEFAULT '',
        points INTEGER DEFAULT 0,
        xp INTEGER DEFAULT 0,
        level INTEGER DEFAULT 1,
        last_daily TEXT
    )
    """)

    columns = {
        row[1] for row in cur.execute("PRAGMA table_info(players)")
    }

    for name, definition in [
        ("xp", "INTEGER DEFAULT 0"),
        ("level", "INTEGER DEFAULT 1"),
        ("last_daily", "TEXT")
    ]:
        if name not in columns:
            cur.execute(
                f"ALTER TABLE players ADD COLUMN {name} {definition}"
            )

    cur.executescript("""
    CREATE TABLE IF NOT EXISTS guard_settings(
        chat_id INTEGER,
        setting TEXT,
        value INTEGER,
        PRIMARY KEY(chat_id,setting)
    );

    CREATE TABLE IF NOT EXISTS guard_warnings(
        chat_id INTEGER,
        user_id INTEGER,
        count INTEGER DEFAULT 0,
        PRIMARY KEY(chat_id,user_id)
    );

    CREATE TABLE IF NOT EXISTS guard_logs(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER,
        text TEXT,
        created_at TEXT
    );

    CREATE TABLE IF NOT EXISTS guard_trusted(
        chat_id INTEGER,
        user_id INTEGER,
        PRIMARY KEY(chat_id,user_id)
    );

    CREATE TABLE IF NOT EXISTS allowed_domains(
        chat_id INTEGER,
        domain TEXT,
        PRIMARY KEY(chat_id,domain)
    );

    CREATE TABLE IF NOT EXISTS inventory(
        user_id INTEGER,
        item TEXT,
        PRIMARY KEY(user_id,item)
    );

    CREATE TABLE IF NOT EXISTS missions(
        user_id INTEGER,
        day TEXT,
        messages INTEGER DEFAULT 0,
        claimed INTEGER DEFAULT 0,
        PRIMARY KEY(user_id,day)
    );

    CREATE TABLE IF NOT EXISTS group_config(
        chat_id INTEGER PRIMARY KEY,
        welcome_text TEXT DEFAULT ''
    );
    """)

    con.commit()
    con.close()


def setting(chat_id, name):
    con = db()
    row = con.execute(
        "SELECT value FROM guard_settings WHERE chat_id=? AND setting=?",
        (chat_id, name)
    ).fetchone()
    con.close()
    return row[0] if row else 1


def set_setting(chat_id, name, value):
    con = db()
    con.execute("""
    INSERT OR REPLACE INTO guard_settings(chat_id,setting,value)
    VALUES(?,?,?)
    """, (chat_id, name, value))
    con.commit()
    con.close()


def log_event(chat_id, message):
    con = db()
    con.execute(
        "INSERT INTO guard_logs(chat_id,text,created_at) VALUES(?,?,?)",
        (chat_id, message, datetime.now(timezone.utc).isoformat())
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
    UPDATE players
    SET username=?,first_name=?
    WHERE user_id=?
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

    xp, old_level = row
    new_level = xp // 100 + 1

    con.execute(
        "UPDATE players SET level=? WHERE user_id=?",
        (new_level, user_id)
    )

    con.commit()
    con.close()
    return new_level > old_level


# =====================================================
# ابزارهای مدیریت
# =====================================================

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
        await update.effective_message.reply_text(
            "این دستور مخصوص گروه است."
        )
        return False

    if not await is_admin(update):
        await update.effective_message.reply_text(
            "⛔ فقط مدیران اجازه استفاده دارند."
        )
        return False

    return True


async def get_target(update):
    msg = update.effective_message

    if msg.reply_to_message:
        return msg.reply_to_message.from_user

    args = msg.text.split() if msg.text else []

    if len(args) > 1 and args[1].isdigit():
        try:
            member = await update.get_bot().get_chat_member(
                update.effective_chat.id,
                int(args[1])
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


# =====================================================
# منوها
# =====================================================

def home_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "👤 پروفایل", callback_data="profile"
            ),
            InlineKeyboardButton(
                "🎁 جایزه روزانه", callback_data="daily"
            )
        ],
        [
            InlineKeyboardButton(
                "🏆 برترین‌ها", callback_data="top"
            ),
            InlineKeyboardButton(
                "🛒 فروشگاه", callback_data="shop"
            )
        ],
        [
            InlineKeyboardButton(
                "🎯 مأموریت‌ها", callback_data="mission"
            ),
            InlineKeyboardButton(
                "🎮 بازی‌ها", callback_data="games"
            )
        ],
        [
            InlineKeyboardButton(
                "🎒 کلکسیون", callback_data="inventory"
            ),
            InlineKeyboardButton(
                "🛡 پنل نگهبان", callback_data="panel"
            )
        ]
    ])


def back_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(
            "🏠 منوی اصلی", callback_data="home"
        )]
    ])


def panel_keyboard(chat_id):
    rows = []

    for key, title in SETTINGS.items():
        status = "🟢 روشن" if setting(chat_id, key) else "🔴 خاموش"

        rows.append([
            InlineKeyboardButton(
                f"{title} | {status}",
                callback_data=f"toggle:{key}"
            )
        ])

    rows.append([
        InlineKeyboardButton(
            "🏠 منوی اصلی", callback_data="home"
        )
    ])

    return InlineKeyboardMarkup(rows)


# =====================================================
# پروفایل و کاربران
# =====================================================

async def start(update, context):
    user = update.effective_user
    ensure_player(user)

    await update.effective_message.reply_text(
        f"🐱 سلام {user.first_name}!\n\n"
        "به دنیای CAT POINT خوش اومدی!\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "⭐ امتیاز جمع کن\n"
        "🎮 بازی کن\n"
        "🛒 آیتم بخر\n"
        "🏆 رتبه خودت رو بالا ببر",
        reply_markup=home_keyboard()
    )


async def help_cmd(update, context):
    await update.effective_message.reply_text(
        "🐱 راهنمای کامل CAT POINT\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "👤 /me یا /پروفایل\n"
        "💰 /balance یا /موجودی\n"
        "🎁 /daily یا /روزانه\n"
        "🏆 /top یا /برترین\n"
        "🛒 /shop یا /فروشگاه\n"
        "🛍 /buy یا /خرید\n"
        "🎒 /inventory یا /کلکسیون\n"
        "🎯 /mission یا /ماموریت\n"
        "🎮 /games یا /بازی\n"
        "🤝 /challenge یا /چالش (با ریپلای)\n\n"
        "🛡 دستورات مدیریت:\n"
        "/panel - پنل امنیتی\n"
        "/warn - اخطار\n"
        "/unwarn - حذف اخطار\n"
        "/mute - سکوت\n"
        "/unmute - رفع سکوت\n"
        "/ban - مسدودسازی\n"
        "/unban - رفع مسدودیت\n"
        "/kick - اخراج\n"
        "/del - حذف پیام\n"
        "/purge - پاکسازی\n"
        "/pin - سنجاق\n"
        "/admins - مدیران\n"
        "/id - شناسه\n"
        "/report - گزارش\n"
        "/lock - قفل گروه\n"
        "/unlock - بازکردن گروه\n"
        "/raid on/off - ضدرید\n"
        "/trust - اعتماد\n"
        "/untrust - حذف اعتماد\n"
        "/allowdomain - دامنه مجاز\n"
        "/unallowdomain - حذف دامنه\n"
        "/setwelcome - متن خوش‌آمد\n"
        "/backup - پشتیبان\n"
        "/slowmode - اسلومود\n"
        "/guardstatus - وضعیت امنیت\n"
        "/guardlog - گزارش امنیت\n"
        "/stats - آمار"
    )


async def profile(update, context):
    user = update.effective_user
    ensure_player(user)

    points, xp, level = get_player(user.id)

    await update.effective_message.reply_text(
        f"👤 پروفایل {user.first_name}\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"💰 امتیاز: {points}\n"
        f"⭐ تجربه: {xp}\n"
        f"🏅 سطح: {level}\n"
        f"🆔 شناسه: {user.id}"
    )


async def balance(update, context):
    ensure_player(update.effective_user)
    points, _, _ = get_player(update.effective_user.id)

    await update.effective_message.reply_text(
        f"💰 موجودی شما: {points} امتیاز"
    )


# =====================================================
# جایزه روزانه و رتبه‌بندی
# =====================================================

def claim_daily(user_id):
    today = datetime.now(timezone.utc).date().isoformat()
    con = db()
    con.execute("BEGIN IMMEDIATE")

    row = con.execute(
        "SELECT last_daily FROM players WHERE user_id=?",
        (user_id,)
    ).fetchone()

    if row and row[0] == today:
        con.rollback()
        con.close()
        return None

    reward = random.randint(50, 200)

    con.execute("""
    UPDATE players
    SET points=points+?,last_daily=?
    WHERE user_id=?
    """, (reward, today, user_id))

    con.commit()
    con.close()
    return reward


async def daily(update, context):
    ensure_player(update.effective_user)
    reward = claim_daily(update.effective_user.id)

    if reward is None:
        await update.effective_message.reply_text(
            "⏳ جایزه امروزت رو قبلاً گرفتی."
        )
        return

    await update.effective_message.reply_text(
        f"🎉 جایزه روزانه دریافت شد!\n"
        f"💰 +{reward} امتیاز"
    )


async def top(update, context):
    con = db()
    rows = con.execute("""
    SELECT first_name,points,level
    FROM players
    ORDER BY points DESC
    LIMIT 10
    """).fetchall()
    con.close()

    text = "🏆 برترین کاربران CAT POINT\n━━━━━━━━━━━━━━━━━━\n"

    for i, row in enumerate(rows, 1):
        text += (
            f"\n{i}. {row[0]} "
            f"| 💰 {row[1]} | سطح {row[2]}"
        )

    await update.effective_message.reply_text(text)


# =====================================================
# فروشگاه پیشرفته
# =====================================================

SHOP = {
    "badge": ("🏷 نشان ویژه", 200, "نشان کلکسیونی"),
    "vip": ("💎 عضویت VIP", 500, "عنوان ویژه"),
    "legend": ("👑 نشان لجند", 1000, "نشان افسانه‌ای"),
    "cat": ("🐱 گربه طلایی", 1500, "آیتم کلکسیونی"),
    "diamond": ("💠 الماس آبی", 2500, "آیتم کمیاب"),
    "crown": ("👑 تاج پادشاهی", 5000, "آیتم فوق‌العاده کمیاب"),
    "gamer": ("🎮 گیمر حرفه‌ای", 750, "نشان مخصوص گیمرها"),
    "shield": ("🛡 سپر طلایی", 1200, "نشان نگهبان"),
    "fire": ("🔥 شعله افسانه‌ای", 1800, "نشان آتشین"),
    "star": ("🌟 ستاره درخشان", 3000, "نشان خاص"),
    "robot": ("🤖 ربات طلایی", 4000, "آیتم ویژه"),
    "king": ("🏆 پادشاه CAT", 8000, "بالاترین نشان فروشگاه")
}


def shop_text():
    text = (
        "🛒 فروشگاه اختصاصی CAT POINT\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "آیتم موردنظرت رو انتخاب کن:\n\n"
    )

    for key, (name, price, description) in SHOP.items():
        text += (
            f"{name}\n"
            f"💰 قیمت: {price} امتیاز\n"
            f"📝 {description}\n"
            "━━━━━━━━━━━━━━━━━━\n"
        )

    return text


def shop_keyboard():
    rows = []

    for key, (name, price, _) in SHOP.items():
        rows.append([
            InlineKeyboardButton(
                f"{name} | {price} امتیاز",
                callback_data=f"buy:{key}"
            )
        ])

    rows.append([
        InlineKeyboardButton(
            "🏠 منوی اصلی", callback_data="home"
        )
    ])

    return InlineKeyboardMarkup(rows)


def purchase(user_id, item):
    if item not in SHOP:
        return "missing", 0

    name, price, _ = SHOP[item]

    con = db()
    con.execute("BEGIN IMMEDIATE")

    exists = con.execute(
        "SELECT 1 FROM inventory WHERE user_id=? AND item=?",
        (user_id, item)
    ).fetchone()

    row = con.execute(
        "SELECT points FROM players WHERE user_id=?",
        (user_id,)
    ).fetchone()

    points = row[0] if row else 0

    if exists:
        con.rollback()
        con.close()
        return "owned", points

    if points < price:
        con.rollback()
        con.close()
        return "poor", points

    con.execute(
        "UPDATE players SET points=points-? WHERE user_id=?",
        (price, user_id)
    )

    con.execute(
        "INSERT INTO inventory(user_id,item) VALUES(?,?)",
        (user_id, item)
    )

    con.commit()
    con.close()

    return "success", points - price


async def shop(update, context):
    await update.effective_message.reply_text(
        shop_text(),
        reply_markup=shop_keyboard()
    )


async def buy(update, context):
    if not context.args:
        await update.effective_message.reply_text(
            "مثال: /buy vip"
        )
        return

    item = context.args[0].lower()
    result, points = purchase(update.effective_user.id, item)

    if result == "missing":
        msg = "❌ محصول وجود نداره."
    elif result == "owned":
        msg = "این آیتم رو قبلاً خریدی."
    elif result == "poor":
        msg = "💸 امتیازت کافی نیست."
    else:
        msg = (
            f"🎉 خرید موفق!\n"
            f"{SHOP[item][0]}\n"
            f"💎 موجودی جدید: {points}"
        )

    await update.effective_message.reply_text(msg)


async def inventory(update, context):
    con = db()
    rows = con.execute(
        "SELECT item FROM inventory WHERE user_id=?",
        (update.effective_user.id,)
    ).fetchall()
    con.close()

    text = "🎒 کلکسیون شما\n━━━━━━━━━━━━━━━━━━\n"

    if not rows:
        text += "هنوز آیتمی نداری."
    else:
        for (item,) in rows:
            text += f"\n{SHOP.get(item, (item,))[0]}"

    await update.effective_message.reply_text(text)


# =====================================================
# انتقال امتیاز
# =====================================================

async def pay(update, context):
    target = await get_target(update)

    if update.effective_message.reply_to_message:
        amount_text = context.args[0] if context.args else ""
    else:
        amount_text = context.args[1] if len(context.args) > 1 else ""

    if not target or not amount_text.isdigit():
        await update.effective_message.reply_text(
            "روش استفاده:\n"
            "روی پیام کاربر ریپلای کن و /pay مقدار بزن."
        )
        return

    amount = int(amount_text)
    sender = update.effective_user

    if amount <= 0 or sender.id == target.id:
        await update.effective_message.reply_text(
            "مقدار یا مقصد نامعتبره."
        )
        return

    ensure_player(sender)
    ensure_player(target)

    con = db()
    con.execute("BEGIN IMMEDIATE")

    points = con.execute(
        "SELECT points FROM players WHERE user_id=?",
        (sender.id,)
    ).fetchone()[0]

    if points < amount:
        con.rollback()
        con.close()
        await update.effective_message.reply_text(
            "موجودی کافی نیست."
        )
        return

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

    await update.effective_message.reply_text(
        f"✅ {amount} امتیاز به {target.first_name} منتقل شد."
    )


# =====================================================
# مأموریت روزانه
# =====================================================

def mission_data(user_id):
    today = datetime.now(timezone.utc).date().isoformat()

    con = db()
    row = con.execute(
        "SELECT messages,claimed FROM missions WHERE user_id=? AND day=?",
        (user_id, today)
    ).fetchone()
    con.close()

    return row or (0, 0)


async def mission(update, context):
    count, claimed = mission_data(update.effective_user.id)

    await update.effective_message.reply_text(
        "🎯 مأموریت روزانه\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"💬 پیام‌ها: {count}/20\n"
        "🎁 جایزه: ۱۰۰ امتیاز\n\n"
        + (
            "✅ جایزه دریافت شده."
            if claimed else
            "برای تکمیل، در گروه فعالیت کن."
        )
    )


# =====================================================
# مدیریت کاربران
# =====================================================

async def warn(update, context):
    if not await admin_required(update):
        return

    target = await get_target(update)

    if not target or await is_admin(update, target.id):
        await update.effective_message.reply_text(
            "کاربر معتبر نیست یا مدیر گروه است."
        )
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

    log_event(
        update.effective_chat.id,
        f"اخطار برای {target.id}: {count}"
    )

    if count >= 3:
        try:
            await update.get_bot().restrict_chat_member(
                update.effective_chat.id,
                target.id,
                ChatPermissions(can_send_messages=False)
            )
            await update.effective_message.reply_text(
                "🔇 سه اخطار؛ کاربر محدود شد."
            )
        except Exception:
            await update.effective_message.reply_text(
                "اخطار ثبت شد؛ محدودسازی ناموفق بود."
            )
    else:
        await update.effective_message.reply_text(
            f"⚠️ اخطار {count}/3 برای {target.first_name} ثبت شد."
        )


async def unwarn(update, context):
    if not await admin_required(update):
        return

    target = await get_target(update)

    if not target:
        await update.effective_message.reply_text(
            "روی پیام کاربر ریپلای کن."
        )
        return

    con = db()
    con.execute(
        "DELETE FROM guard_warnings WHERE chat_id=? AND user_id=?",
        (update.effective_chat.id, target.id)
    )
    con.commit()
    con.close()

    await update.effective_message.reply_text(
        "✅ اخطارهای کاربر پاک شد."
    )


async def mute(update, context):
    if not await admin_required(update):
        return

    target = await get_target(update)

    if not target or await is_admin(update, target.id):
        await update.effective_message.reply_text(
            "کاربر معتبر نیست یا مدیر است."
        )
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

        await update.effective_message.reply_text(
            f"🔇 کاربر {minutes} دقیقه محدود شد."
        )
    except Exception:
        await update.effective_message.reply_text(
            "عملیات ناموفق بود."
        )


async def unmute(update, context):
    if not await admin_required(update):
        return

    target = await get_target(update)

    if not target:
        await update.effective_message.reply_text(
            "روی پیام کاربر ریپلای کن."
        )
        return

    try:
        await update.get_bot().restrict_chat_member(
            update.effective_chat.id,
            target.id,
            ChatPermissions.all_permissions()
        )

        await update.effective_message.reply_text(
            "🔊 محدودیت برداشته شد."
        )
    except Exception:
        await update.effective_message.reply_text(
            "عملیات ناموفق بود."
        )


async def ban(update, context):
    if not await admin_required(update):
        return

    target = await get_target(update)

    if not target or await is_admin(update, target.id):
        await update.effective_message.reply_text(
            "کاربر معتبر نیست یا مدیر است."
        )
        return

    try:
        await update.get_bot().ban_chat_member(
            update.effective_chat.id, target.id
        )
        await update.effective_message.reply_text(
            "🚫 کاربر مسدود شد."
        )
    except Exception:
        await update.effective_message.reply_text(
            "عملیات ناموفق بود."
        )


async def unban(update, context):
    if not await admin_required(update):
        return

    target = await get_target(update)

    if not target:
        await update.effective_message.reply_text(
            "آیدی کاربر رو وارد کن."
        )
        return

    try:
        await update.get_bot().unban_chat_member(
            update.effective_chat.id, target.id
        )
        await update.effective_message.reply_text(
            "✅ مسدودیت برداشته شد."
        )
    except Exception:
        await update.effective_message.reply_text(
            "عملیات ناموفق بود."
        )


async def kick(update, context):
    if not await admin_required(update):
        return

    target = await get_target(update)

    if not target or await is_admin(update, target.id):
        await update.effective_message.reply_text(
            "کاربر معتبر نیست یا مدیر است."
        )
        return

    try:
        await update.get_bot().ban_chat_member(
            update.effective_chat.id, target.id
        )
        await update.get_bot().unban_chat_member(
            update.effective_chat.id, target.id
        )
        await update.effective_message.reply_text(
            "👢 کاربر از گروه خارج شد."
        )
    except Exception:
        await update.effective_message.reply_text(
            "عملیات ناموفق بود."
        )


async def pin(update, context):
    if not await admin_required(update):
        return

    if not update.effective_message.reply_to_message:
        await update.effective_message.reply_text(
            "روی پیام موردنظر ریپلای کن."
        )
        return

    try:
        await update.effective_message.reply_to_message.pin()
        await update.effective_message.reply_text(
            "📌 پیام سنجاق شد."
        )
    except Exception:
        await update.effective_message.reply_text(
            "نتونستم پیام رو سنجاق کنم."
        )


async def admins(update, context):
    members = await update.get_bot().get_chat_administrators(
        update.effective_chat.id
    )

    text = "👮 مدیران گروه\n━━━━━━━━━━━━━━━━━━\n"

    for member in members:
        text += (
            f"\n• {member.user.first_name}"
            f" | {member.user.id}"
        )

    await update.effective_message.reply_text(text)


async def id_cmd(update, context):
    target = (
        update.effective_message.reply_to_message.from_user
        if update.effective_message.reply_to_message
        else update.effective_user
    )

    await update.effective_message.reply_text(
        f"👤 شناسه کاربر: {target.id}\n"
        f"💬 شناسه گروه: {update.effective_chat.id}"
    )


async def report(update, context):
    if not update.effective_message.reply_to_message:
        await update.effective_message.reply_text(
            "برای گزارش روی پیام موردنظر ریپلای کن."
        )
        return

    target = update.effective_message.reply_to_message.from_user

    log_event(
        update.effective_chat.id,
        f"گزارش از {update.effective_user.id} درباره {target.id}"
    )

    await update.effective_message.reply_text(
        f"🚨 گزارش ثبت شد.\n"
        f"کاربر گزارش‌شده: {target.first_name}\n"
        f"شناسه: {target.id}"
    )


# =====================================================
# حذف پیام و پاکسازی
# =====================================================

async def del_cmd(update, context):
    if not await admin_required(update):
        return

    if not await bot_can(update, "can_delete_messages"):
        await update.effective_message.reply_text(
            "ربات اجازه حذف پیام‌ها رو نداره."
        )
        return

    chat_id = update.effective_chat.id
    msg = update.effective_message

    if msg.reply_to_message:
        ids = [
            msg.reply_to_message.message_id,
            msg.message_id
        ]
    else:
        if not context.args or not context.args[0].isdigit():
            await msg.reply_text("مثال: /del 10")
            return

        amount = max(1, min(int(context.args[0]), 100))
        ids = list(RECENT_MESSAGES[chat_id])[-amount:]
        ids.append(msg.message_id)

    deleted = 0

    for mid in reversed(list(dict.fromkeys(ids))):
        try:
            await update.get_bot().delete_message(chat_id, mid)
            deleted += 1
        except Exception:
            pass

    log_event(chat_id, f"حذف پیام: {deleted} مورد")


async def purge(update, context):
    if not await admin_required(update):
        return

    if not context.args or not context.args[0].isdigit():
        await update.effective_message.reply_text(
            "مثال: /purge 30"
        )
        return

    amount = max(1, min(int(context.args[0]), 100))

    if not await bot_can(update, "can_delete_messages"):
        await update.effective_message.reply_text(
            "ربات اجازه حذف پیام‌ها رو نداره."
        )
        return

    chat_id = update.effective_chat.id
    ids = list(RECENT_MESSAGES[chat_id])[-amount:]
    ids.append(update.effective_message.message_id)

    deleted = 0

    for mid in reversed(list(dict.fromkeys(ids))):
        try:
            await update.get_bot().delete_message(chat_id, mid)
            deleted += 1
        except Exception:
            pass

    log_event(chat_id, f"پاکسازی گروهی: {deleted} پیام")


# =====================================================
# قفل گروه و ضدرید
# =====================================================

async def lock(update, context):
    if not await admin_required(update):
        return

    try:
        await update.get_bot().set_chat_permissions(
            update.effective_chat.id,
            ChatPermissions(can_send_messages=False)
        )
        await update.effective_message.reply_text(
            "🔒 گروه قفل شد."
        )
    except Exception:
        await update.effective_message.reply_text(
            "قفل گروه ناموفق بود."
        )


async def unlock(update, context):
    if not await admin_required(update):
        return

    try:
        await update.get_bot().set_chat_permissions(
            update.effective_chat.id,
            ChatPermissions.all_permissions()
        )
        await update.effective_message.reply_text(
            "🔓 گروه باز شد."
        )
    except Exception:
        await update.effective_message.reply_text(
            "بازکردن گروه ناموفق بود."
        )


async def raid(update, context):
    if not await admin_required(update):
        return

    chat_id = update.effective_chat.id
    mode = context.args[0].lower() if context.args else "on"

    if mode in ("on", "روشن", "فعال"):
        RAID_MODE.add(chat_id)
        await update.effective_message.reply_text(
            "🚨 حالت ضدرید فعال شد."
        )
    else:
        RAID_MODE.discard(chat_id)
        await update.effective_message.reply_text(
            "✅ حالت ضدرید خاموش شد."
        )


async def trust(update, context):
    if not await admin_required(update):
        return

    target = await get_target(update)

    if not target:
        await update.effective_message.reply_text(
            "روی پیام کاربر ریپلای کن."
        )
        return

    con = db()
    con.execute(
        "INSERT OR IGNORE INTO guard_trusted(chat_id,user_id) VALUES(?,?)",
        (update.effective_chat.id, target.id)
    )
    con.commit()
    con.close()

    await update.effective_message.reply_text(
        "✅ کاربر به لیست مطمئن‌ها اضافه شد."
    )


async def untrust(update, context):
    if not await admin_required(update):
        return

    target = await get_target(update)

    if not target:
        await update.effective_message.reply_text(
            "روی پیام کاربر ریپلای کن."
        )
        return

    con = db()
    con.execute(
        "DELETE FROM guard_trusted WHERE chat_id=? AND user_id=?",
        (update.effective_chat.id, target.id)
    )
    con.commit()
    con.close()

    await update.effective_message.reply_text(
        "کاربر از لیست مطمئن‌ها حذف شد."
    )


# =====================================================
# دامنه‌های مجاز
# =====================================================

def clean_domain(value):
    value = value.lower().strip()

    if "://" not in value:
        value = "https://" + value

    try:
        domain = urlparse(value).hostname or ""
    except Exception:
        domain = ""

    return domain.removeprefix("www.")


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


async def allowdomain(update, context):
    if not await admin_required(update):
        return

    if not context.args:
        await update.effective_message.reply_text(
            "مثال: /allowdomain example.ir"
        )
        return

    domain = clean_domain(context.args[0])

    if not re.fullmatch(r"[a-z0-9.-]+", domain):
        await update.effective_message.reply_text(
            "دامنه معتبر نیست."
        )
        return

    con = db()
    con.execute(
        "INSERT OR IGNORE INTO allowed_domains(chat_id,domain) VALUES(?,?)",
        (update.effective_chat.id, domain)
    )
    con.commit()
    con.close()

    await update.effective_message.reply_text(
        f"✅ دامنه {domain} مجاز شد."
    )


async def unallowdomain(update, context):
    if not await admin_required(update):
        return

    if not context.args:
        await update.effective_message.reply_text(
            "مثال: /unallowdomain example.ir"
        )
        return

    domain = clean_domain(context.args[0])

    con = db()
    con.execute(
        "DELETE FROM allowed_domains WHERE chat_id=? AND domain=?",
        (update.effective_chat.id, domain)
    )
    con.commit()
    con.close()

    await update.effective_message.reply_text(
        "دامنه از لیست مجاز حذف شد."
    )


# =====================================================
# پنل امنیتی
# =====================================================

async def panel(update, context):
    if not await admin_required(update):
        return

    await update.effective_message.reply_text(
        "🛡 پنل امنیتی CAT GUARD\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "برای روشن یا خاموش‌کردن قابلیت‌ها انتخاب کن:",
        reply_markup=panel_keyboard(update.effective_chat.id)
    )


async def guard_status(update, context):
    chat_id = update.effective_chat.id

    text = "🛡 وضعیت امنیت گروه\n━━━━━━━━━━━━━━━━━━\n"

    for key, title in SETTINGS.items():
        status = "🟢 روشن" if setting(chat_id, key) else "🔴 خاموش"
        text += f"\n{title}: {status}"

    await update.effective_message.reply_text(text)


async def guard_logs(update, context):
    if not await admin_required(update):
        return

    con = db()
    rows = con.execute(
        "SELECT text FROM guard_logs WHERE chat_id=? ORDER BY id DESC LIMIT 15",
        (update.effective_chat.id,)
    ).fetchall()
    con.close()

    text = "📋 گزارش امنیتی\n━━━━━━━━━━━━━━━━━━\n"
    text += "\n".join("• " + row[0] for row in rows)

    await update.effective_message.reply_text(
        text[:4000] if rows else "گزارشی وجود ندارد."
    )


async def stats(update, context):
    con = db()
    count = con.execute(
        "SELECT COUNT(*) FROM players"
    ).fetchone()[0]

    points = con.execute(
        "SELECT SUM(points) FROM players"
    ).fetchone()[0] or 0

    con.close()

    await update.effective_message.reply_text(
        f"📊 آمار CAT POINT\n\n"
        f"👥 کاربران: {count}\n"
        f"💰 مجموع امتیاز: {points}"
    )


# =====================================================
# خوش‌آمدگویی و کپچا
# =====================================================

async def setwelcome(update, context):
    if not await admin_required(update):
        return

    if not context.args:
        await update.effective_message.reply_text(
            "مثال:\n/setwelcome سلام {name} به گروه خوش اومدی!"
        )
        return

    text = " ".join(context.args)

    con = db()
    con.execute("""
    INSERT INTO group_config(chat_id,welcome_text)
    VALUES(?,?)
    ON CONFLICT(chat_id)
    DO UPDATE SET welcome_text=excluded.welcome_text
    """, (update.effective_chat.id, text))
    con.commit()
    con.close()

    await update.effective_message.reply_text(
        "✅ متن خوش‌آمدگویی ذخیره شد."
    )


async def new_members(update, context):
    chat = update.effective_chat

    for user in update.effective_message.new_chat_members:
        if user.is_bot:
            if setting(chat.id, "antibot"):
                try:
                    await context.bot.ban_chat_member(
                        chat.id, user.id
                    )
                except Exception:
                    pass
            continue

        ensure_player(user)

        if setting(chat.id, "welcome"):
            con = db()
            row = con.execute(
                "SELECT welcome_text FROM group_config WHERE chat_id=?",
                (chat.id,)
            ).fetchone()
            con.close()

            template = (
                row[0] if row and row[0]
                else "🐱 به گروه خوش اومدی {name}!"
            )

            await update.effective_message.reply_text(
                template.replace("{name}", user.first_name)
            )

        if setting(chat.id, "captcha"):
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

            options = {answer}

            while len(options) < 4:
                options.add(random.randint(2, 18))

            options = list(options)
            random.shuffle(options)

            keyboard = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        str(options[0]),
                        callback_data=f"cap:{user.id}:{options[0]}"
                    ),
                    InlineKeyboardButton(
                        str(options[1]),
                        callback_data=f"cap:{user.id}:{options[1]}"
                    )
                ],
                [
                    InlineKeyboardButton(
                        str(options[2]),
                        callback_data=f"cap:{user.id}:{options[2]}"
                    ),
                    InlineKeyboardButton(
                        str(options[3]),
                        callback_data=f"cap:{user.id}:{options[3]}"
                    )
                ]
            ])

            await context.bot.send_message(
                chat.id,
                f"🔐 {user.first_name}، برای ورود جواب این سؤال رو انتخاب کن:\n"
                f"{a} + {b} = ؟",
                reply_markup=keyboard
            )


# =====================================================
# بازی‌ها
# =====================================================

def games_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "❌⭕ دوز", callback_data="gameinfo:ttt"
            )
        ],
        [
            InlineKeyboardButton(
                "✊ سنگ کاغذ قیچی", callback_data="gameinfo:rps"
            )
        ],
        [
            InlineKeyboardButton(
                "🧠 دوئل ریاضی", callback_data="gameinfo:math"
            )
        ],
        [
            InlineKeyboardButton(
                "🏠 منوی اصلی", callback_data="home"
            )
        ]
    ])


def challenge_keyboard(game_id):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "✅ قبول چالش",
                callback_data=f"accept:{game_id}"
            ),
            InlineKeyboardButton(
                "❌ رد چالش",
                callback_data=f"reject:{game_id}"
            )
        ]
    ])


async def games_cmd(update, context):
    await update.effective_message.reply_text(
        "🎮 مرکز بازی CAT POINT\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "سه بازی دونفره آماده رقابت!\n\n"
        "برای شروع، روی پیام بازیکن موردنظر ریپلای کن و بنویس:\n"
        "/challenge\n\n"
        "بعد نوع بازی رو انتخاب می‌کنی.",
        reply_markup=games_keyboard()
    )


async def challenge(update, context):
    target = await get_target(update)

    if not update.effective_message.reply_to_message or not target:
        await update.effective_message.reply_text(
            "برای دعوت، روی پیام بازیکن موردنظر ریپلای کن و /challenge بزن."
        )
        return

    user = update.effective_user

    if target.id == user.id or target.is_bot:
        await update.effective_message.reply_text(
            "این بازیکن قابل دعوت نیست."
        )
        return

    game_id = secrets.token_hex(3)

    CHALLENGES[game_id] = {
        "chat_id": update.effective_chat.id,
        "challenger": user.id,
        "target": target.id,
        "challenger_name": user.first_name,
        "target_name": target.first_name,
        "created": time.time()
    }

    await update.effective_message.reply_text(
        f"🎮 دعوت به مسابقه!\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"👤 دعوت‌کننده: {user.first_name}\n"
        f"🎯 بازیکن دوم: {target.first_name}\n\n"
        f"نوع بازی رو انتخاب کن:",
        reply_markup=InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    "❌⭕ دوز",
                    callback_data=f"choose:ttt:{game_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    "✊ سنگ کاغذ قیچی",
                    callback_data=f"choose:rps:{game_id}"
                )
            ],
            [
                InlineKeyboardButton(
                    "🧠 دوئل ریاضی",
                    callback_data=f"choose:math:{game_id}"
                )
            ]
        ])
    )


def ttt_keyboard(game_id, board):
    rows = []

    for r in range(3):
        row = []

        for c in range(3):
            pos = r * 3 + c
            value = board[pos] or "▫️"

            row.append(
                InlineKeyboardButton(
                    value,
                    callback_data=f"tt:{game_id}:{pos}"
                )
            )

        rows.append(row)

    return InlineKeyboardMarkup(rows)


def ttt_winner(board):
    lines = [
        (0, 1, 2), (3, 4, 5), (6, 7, 8),
        (0, 3, 6), (1, 4, 7), (2, 5, 8),
        (0, 4, 8), (2, 4, 6)
    ]

    for a, b, c in lines:
        if board[a] and board[a] == board[b] == board[c]:
            return board[a]

    return None


def math_question():
    a = random.randint(5, 20)
    b = random.randint(2, 15)
    op = random.choice(["+", "-", "×"])

    if op == "+":
        answer = a + b
    elif op == "-":
        answer = a - b
    else:
        answer = a * b

    return f"{a} {op} {b}", answer


def math_keyboard(game_id, answer):
    options = {answer}

    while len(options) < 4:
        options.add(answer + random.randint(-10, 10))

    options = list(options)
    random.shuffle(options)

    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                str(options[0]),
                callback_data=f"ma:{game_id}:{options[0]}"
            ),
            InlineKeyboardButton(
                str(options[1]),
                callback_data=f"ma:{game_id}:{options[1]}"
            )
        ],
        [
            InlineKeyboardButton(
                str(options[2]),
                callback_data=f"ma:{game_id}:{options[2]}"
            ),
            InlineKeyboardButton(
                str(options[3]),
                callback_data=f"ma:{game_id}:{options[3]}"
            )
        ]
    ])


def rps_keyboard(game_id):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "✊ سنگ",
                callback_data=f"rp:{game_id}:r"
            ),
            InlineKeyboardButton(
                "📄 کاغذ",
                callback_data=f"rp:{game_id}:p"
            ),
            InlineKeyboardButton(
                "✂️ قیچی",
                callback_data=f"rp:{game_id}:s"
            )
        ]
    ])


def rps_result(a, b):
    if a == b:
        return 0

    wins = {
        "r": "s",
        "s": "p",
        "p": "r"
    }

    return 1 if wins[a] == b else 2


async def finish_game(context, game_id, winner_id, text):
    game = GAMES.get(game_id)

    if not game:
        return

    if winner_id:
        add_points(winner_id, 50)
        add_xp(winner_id, 15)

    try:
        await context.bot.edit_message_text(
            chat_id=game["chat_id"],
            message_id=game["message_id"],
            text=text + (
                "\n\n🎁 جایزه برنده: ۵۰ امتیاز"
                if winner_id else "\n\n🤝 بازی مساوی شد."
            ),
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "🎮 بازی دوباره", callback_data="games"
                    )
                ],
                [
                    InlineKeyboardButton(
                        "🏠 منوی اصلی", callback_data="home"
                    )
                ]
            ])
        )
    except Exception:
        pass

    GAMES.pop(game_id, None)


# =====================================================
# دکمه‌های اصلی و بازی‌ها
# =====================================================

async def callbacks(update, context):
    query = update.callback_query
    data = query.data
    user = query.from_user
    chat = query.message.chat

    async def show(text, keyboard=None):
        try:
            await query.edit_message_text(
                text,
                reply_markup=keyboard
            )
        except Exception:
            pass

    if data == "home":
        await query.answer()
        await show(
            "🐱 CAT POINT\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "به پنل اصلی خوش اومدی!\n"
            "یکی از بخش‌ها رو انتخاب کن:",
            home_keyboard()
        )
        return

    if data == "profile":
        await query.answer()
        ensure_player(user)
        points, xp, level = get_player(user.id)

        await show(
            f"👤 پروفایل {user.first_name}\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"💰 امتیاز: {points}\n"
            f"⭐ تجربه: {xp}\n"
            f"🏅 سطح: {level}\n"
            f"🆔 شناسه: {user.id}",
            back_keyboard()
        )
        return

    if data == "daily":
        await query.answer()
        ensure_player(user)
        reward = claim_daily(user.id)

        if reward is None:
            text = "⏳ جایزه امروزت رو قبلاً گرفتی."
        else:
            text = (
                "🎉 جایزه روزانه دریافت شد!\n"
                f"💰 +{reward} امتیاز"
            )

        await show(text, back_keyboard())
        return

    if data == "top":
        await query.answer()

        con = db()
        rows = con.execute(
            "SELECT first_name,points,level FROM players "
            "ORDER BY points DESC LIMIT 10"
        ).fetchall()
        con.close()

        text = "🏆 برترین کاربران\n━━━━━━━━━━━━━━━━━━\n"

        for i, row in enumerate(rows, 1):
            text += (
                f"\n{i}. {row[0]} | 💰 {row[1]} "
                f"| سطح {row[2]}"
            )

        await show(text, back_keyboard())
        return

    if data == "shop":
        await query.answer()
        await show(shop_text(), shop_keyboard())
        return

    if data.startswith("buy:"):
        item = data.split(":", 1)[1]

        if item not in SHOP:
            await query.answer(
                "محصول پیدا نشد.",
                show_alert=True
            )
            return

        ensure_player(user)
        result, points = purchase(user.id, item)

        if result == "owned":
            await query.answer(
                "این آیتم رو قبلاً خریدی!",
                show_alert=True
            )
            return

        if result == "poor":
            await query.answer(
                "امتیازت کافی نیست!",
                show_alert=True
            )
            return

        if result != "success":
            await query.answer(
                "خرید ناموفق بود.",
                show_alert=True
            )
            return

        await query.answer("خرید موفق!")

        await show(
            f"🎉 خرید موفق!\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"🎁 {SHOP[item][0]}\n"
            f"💰 موجودی جدید: {points}",
            InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        "🛒 فروشگاه", callback_data="shop"
                    )
                ],
                [
                    InlineKeyboardButton(
                        "🎒 کلکسیون", callback_data="inventory"
                    )
                ],
                [
                    InlineKeyboardButton(
                        "🏠 منوی اصلی", callback_data="home"
                    )
                ]
            ])
        )
        return

    if data == "inventory":
        await query.answer()

        con = db()
        rows = con.execute(
            "SELECT item FROM inventory WHERE user_id=?",
            (user.id,)
        ).fetchall()
        con.close()

        text = "🎒 کلکسیون شما\n━━━━━━━━━━━━━━━━━━\n"

        if not rows:
            text += "هنوز آیتمی نداری."
        else:
            for (item,) in rows:
                text += f"\n{SHOP.get(item, (item,))[0]}"

        await show(text, back_keyboard())
        return

    if data == "mission":
        await query.answer()
        count, claimed = mission_data(user.id)

        await show(
            "🎯 مأموریت روزانه\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"💬 پیام‌ها: {count}/20\n"
            "🎁 جایزه: ۱۰۰ امتیاز\n\n"
            + (
                "✅ جایزه دریافت شده!"
                if claimed else
                "برای تکمیل در گروه فعالیت کن."
            ),
            back_keyboard()
        )
        return

    if data == "games":
        await query.answer()

        await show(
            "🎮 مرکز بازی CAT POINT\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "برای دعوت بازیکن، روی پیامش ریپلای کن و /challenge بزن.\n\n"
            "انتخاب بازی:",
            games_keyboard()
        )
        return

    if data.startswith("gameinfo:"):
        await query.answer()
        kind = data.split(":")[1]

        descriptions = {
            "ttt": "❌⭕ دوز\nسه علامت پشت سر هم بساز و برنده شو!",
            "rps": "✊ سنگ کاغذ قیچی\nانتخابت رو مخفیانه ثبت کن و با حریف رقابت کن!",
            "math": "🧠 دوئل ریاضی\nاولین بازیکنی که جواب درست بده برنده می‌شه!"
        }

        await show(
            descriptions.get(kind, "بازی انتخاب شد."),
            back_keyboard()
        )
        return

    if data == "panel":
        member = await context.bot.get_chat_member(
            chat.id, user.id
        )

        if member.status not in ("administrator", "creator"):
            await query.answer(
                "فقط مدیران می‌تونن وارد پنل بشن!",
                show_alert=True
            )
            return

        await query.answer()
        await show(
            "🛡 پنل امنیتی CAT GUARD\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "وضعیت قابلیت‌ها رو انتخاب کن:",
            panel_keyboard(chat.id)
        )
        return

    if data.startswith("toggle:"):
        member = await context.bot.get_chat_member(
            chat.id, user.id
        )

        if member.status not in ("administrator", "creator"):
            await query.answer(
                "فقط مدیران!",
                show_alert=True
            )
            return

        key = data.split(":", 1)[1]

        if key not in SETTINGS:
            await query.answer("گزینه نامعتبره.")
            return

        set_setting(
            chat.id,
            key,
            0 if setting(chat.id, key) else 1
        )

        await query.answer("وضعیت تغییر کرد.")

        await show(
            "🛡 پنل امنیتی CAT GUARD\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "وضعیت قابلیت‌ها:",
            panel_keyboard(chat.id)
        )
        return

    # کپچا
    if data.startswith("cap:"):
        _, uid, answer = data.split(":")
        uid = int(uid)

        if user.id != uid:
            await query.answer(
                "این کپچا برای شما نیست.",
                show_alert=True
            )
            return

        expected = CAPTCHA_PENDING.get((chat.id, uid))

        if expected is not None and int(answer) == expected:
            CAPTCHA_PENDING.pop((chat.id, uid), None)

            try:
                await context.bot.restrict_chat_member(
                    chat.id,
                    uid,
                    ChatPermissions.all_permissions()
                )
            except Exception:
                pass

            await query.answer("ورود تأیید شد!")
            await show(
                "✅ ورود تأیید شد. خوش اومدی!"
            )
        else:
            await query.answer(
                "پاسخ درست نیست.",
                show_alert=True
            )

        return

    # انتخاب نوع بازی
    if data.startswith("choose:"):
        _, kind, challenge_id = data.split(":")

        challenge_data = CHALLENGES.get(challenge_id)

        if not challenge_data:
            await query.answer(
                "این دعوت منقضی شده.",
                show_alert=True
            )
            return

        if user.id != challenge_data["challenger"]:
            await query.answer(
                "فقط دعوت‌کننده می‌تونه نوع بازی رو انتخاب کنه.",
                show_alert=True
            )
            return

        challenge_data["kind"] = kind

        await query.answer("دعوت ارسال شد!")

        await show(
            f"🎮 دعوت به بازی\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"👤 {challenge_data['challenger_name']}\n"
            f"🎯 {challenge_data['target_name']}\n\n"
            "بازیکن دوم باید دعوت رو قبول کنه:",
            challenge_keyboard(challenge_id)
        )
        return

    # قبول دعوت
    if data.startswith("accept:"):
        game_id = data.split(":")[1]
        item = CHALLENGES.get(game_id)

        if not item:
            await query.answer(
                "دعوت پیدا نشد یا منقضی شده.",
                show_alert=True
            )
            return

        if user.id != item["target"]:
            await query.answer(
                "این دعوت برای شما نیست.",
                show_alert=True
            )
            return

        kind = item.get("kind")

        game = {
            "chat_id": chat.id,
            "message_id": query.message.message_id,
            "p1": item["challenger"],
            "p2": item["target"],
            "n1": item["challenger_name"],
            "n2": item["target_name"],
            "kind": kind
        }

        GAMES[game_id] = game
        CHALLENGES.pop(game_id, None)

        await query.answer("بازی شروع شد!")

        if kind == "ttt":
            game["board"] = [None] * 9
            game["turn"] = game["p1"]

            await show(
                f"❌⭕ بازی دوز\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"❌ {game['n1']}\n"
                f"⭕ {game['n2']}\n\n"
                f"نوبت: {game['n1']}",
                ttt_keyboard(game_id, game["board"])
            )

        elif kind == "rps":
            game["choices"] = {}

            await show(
                f"✊ سنگ کاغذ قیچی\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"👤 {game['n1']} و {game['n2']}\n\n"
                "هر دو بازیکن انتخاب خودشون رو ثبت کنن:",
                rps_keyboard(game_id)
            )

        elif kind == "math":
            question, answer = math_question()
            game["answer"] = answer

            await show(
                f"🧠 دوئل ریاضی\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"👤 {game['n1']}\n"
                f"👤 {game['n2']}\n\n"
                f"سؤال:\n{question} = ؟\n\n"
                "هرکس زودتر جواب درست بده برنده است.",
                math_keyboard(game_id, answer)
            )

        return

    if data.startswith("reject:"):
        game_id = data.split(":")[1]
        item = CHALLENGES.get(game_id)

        if not item or user.id != item["target"]:
            await query.answer(
                "این دعوت برای شما نیست.",
                show_alert=True
            )
            return

        CHALLENGES.pop(game_id, None)
        await query.answer("دعوت رد شد.")
        await show("❌ دعوت بازی رد شد.")
        return

    # حرکت دوز
    if data.startswith("tt:"):
        _, game_id, pos = data.split(":")
        pos = int(pos)
        game = GAMES.get(game_id)

        if not game or game["kind"] != "ttt":
            await query.answer("بازی وجود نداره.")
            return

        if user.id not in (game["p1"], game["p2"]):
            await query.answer(
                "شما بازیکن این مسابقه نیستی.",
                show_alert=True
            )
            return

        if user.id != game["turn"]:
            await query.answer(
                "هنوز نوبت شما نیست.",
                show_alert=True
            )
            return

        if game["board"][pos]:
            await query.answer(
                "این خانه قبلاً انتخاب شده.",
                show_alert=True
            )
            return

        mark = "❌" if user.id == game["p1"] else "⭕"
        game["board"][pos] = mark

        winner = ttt_winner(game["board"])

        if winner:
            winner_id = (
                game["p1"] if winner == "❌"
                else game["p2"]
            )

            winner_name = (
                game["n1"] if winner == "❌"
                else game["n2"]
            )

            await query.answer("بازی تمام شد!")

            await finish_game(
                context,
                game_id,
                winner_id,
                f"🏆 {winner_name} برنده بازی دوز شد!"
            )
            return

        if all(game["board"]):
            await query.answer("مساوی!")
            await finish_game(
                context,
                game_id,
                None,
                "🤝 بازی دوز مساوی شد!"
            )
            return

        game["turn"] = (
            game["p2"]
            if user.id == game["p1"]
            else game["p1"]
        )

        next_name = (
            game["n2"]
            if game["turn"] == game["p2"]
            else game["n1"]
        )

        await query.answer("حرکت ثبت شد.")

        await show(
            f"❌⭕ بازی دوز\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"نوبت: {next_name}",
            ttt_keyboard(game_id, game["board"])
        )
        return

    # سنگ کاغذ قیچی
    if data.startswith("rp:"):
        _, game_id, choice = data.split(":")
        game = GAMES.get(game_id)

        if not game or game["kind"] != "rps":
            await query.answer("بازی پیدا نشد.")
            return

        if user.id not in (game["p1"], game["p2"]):
            await query.answer(
                "شما بازیکن این مسابقه نیستی.",
                show_alert=True
            )
            return

        if user.id in game["choices"]:
            await query.answer(
                "انتخابت قبلاً ثبت شده.",
                show_alert=True
            )
            return

        game["choices"][user.id] = choice

        await query.answer("انتخاب ثبت شد!")

        if len(game["choices"]) < 2:
            await show(
                "✊ انتخاب ثبت شد!\n"
                "منتظر انتخاب بازیکن دوم بمون..."
            )
            return

        result = rps_result(
            game["choices"][game["p1"]],
            game["choices"][game["p2"]]
        )

        names = {
            "r": "سنگ",
            "p": "کاغذ",
            "s": "قیچی"
        }

        c1 = names[game["choices"][game["p1"]]]
        c2 = names[game["choices"][game["p2"]]]

        if result == 0:
            await finish_game(
                context,
                game_id,
                None,
                f"🤝 مساوی!\n"
                f"{game['n1']}: {c1}\n"
                f"{game['n2']}: {c2}"
            )
        else:
            winner_id = (
                game["p1"] if result == 1
                else game["p2"]
            )

            winner_name = (
                game["n1"] if result == 1
                else game["n2"]
            )

            await finish_game(
                context,
                game_id,
                winner_id,
                f"🏆 {winner_name} برنده شد!\n"
                f"{game['n1']}: {c1}\n"
                f"{game['n2']}: {c2}"
            )

        return

    # دوئل ریاضی
    if data.startswith("ma:"):
        _, game_id, answer = data.split(":")
        game = GAMES.get(game_id)

        if not game or game["kind"] != "math":
            await query.answer("بازی پیدا نشد.")
            return

        if user.id not in (game["p1"], game["p2"]):
            await query.answer(
                "شما بازیکن این مسابقه نیستی.",
                show_alert=True
            )
            return

        if int(answer) == game["answer"]:
            winner_name = (
                game["n1"] if user.id == game["p1"]
                else game["n2"]
            )

            await query.answer("جواب درست!")

            await finish_game(
                context,
                game_id,
                user.id,
                f"🧠 جواب درست بود!\n🏆 {winner_name} برنده دوئل شد!"
            )
        else:
            await query.answer(
                "جواب اشتباهه! دوباره تلاش کن.",
                show_alert=True
            )

        return


# =====================================================
# نگهبان پیام‌ها
# =====================================================

URL_PATTERN = re.compile(
    r"(?:https?://|www\.)[^\s]+|(?:t\.me/)[^\s]+",
    re.IGNORECASE
)

BAD_WORDS = [
    # کلمات دلخواه خودت را اینجا اضافه کن
]


def normalize_text(text):
    text = text.lower()

    replacements = {
        "ي": "ی",
        "ك": "ک",
        "۰": "0",
        "۱": "1",
        "۲": "2",
        "۳": "3",
        "۴": "4",
        "۵": "5",
        "۶": "6",
        "۷": "7",
        "۸": "8",
        "۹": "9",
        "‌": " ",
        "ـ": ""
    }

    for old, new in replacements.items():
        text = text.replace(old, new)

    return re.sub(r"\s+", " ", text).strip()


async def guard_message(update, context):
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user

    if not message or not user or chat.type == ChatType.PRIVATE:
        return

    RECENT_MESSAGES[chat.id].append(message.message_id)

    if user.is_bot:
        return

    ensure_player(user)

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
    normalized = normalize_text(text)
    now = time.time()
    key = (chat.id, user.id)

    # اسلومود
    delay = SLOWMODE_CACHE.get(chat.id, 0)

    if delay:
        previous = SLOWMODE_TIMES.get(key, 0)

        if now - previous < delay:
            try:
                await message.delete()
            except Exception:
                pass
            return

        SLOWMODE_TIMES[key] = now

    # تجربه
    if now - XP_COOLDOWN.get(key, 0) > 60:
        XP_COOLDOWN[key] = now

        if add_xp(user.id, random.randint(3, 8)):
            try:
                await message.reply_text(
                    "🎉 تبریک! سطح جدید گرفتی!"
                )
            except Exception:
                pass

    # مأموریت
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

    if row and row[0] >= 20 and not row[1]:
        con.execute(
            "UPDATE missions SET claimed=1 WHERE user_id=? AND day=?",
            (user.id, today)
        )

        con.execute(
            "UPDATE players SET points=points+100 WHERE user_id=?",
            (user.id,)
        )

        try:
            await message.reply_text(
                "🎯 مأموریت کامل شد! ۱۰۰ امتیاز گرفتی."
            )
        except Exception:
            pass

    con.commit()
    con.close()

    # ضدرید
    if chat.id in RAID_MODE and setting(chat.id, "raid"):
        try:
            await message.delete()
        except Exception:
            pass
        return

    # ضداسپم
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

                log_event(chat.id, f"ضداسپم: {user.id}")
            except Exception:
                pass

            return

    # ضدلینک
    if setting(chat.id, "antilink"):
        links = URL_PATTERN.findall(text)

        if any(
            not domain_allowed(chat.id, link)
            for link in links
        ):
            try:
                await message.delete()
                log_event(chat.id, f"حذف لینک از {user.id}")
            except Exception:
                pass
            return

    # فیلتر کلمات
    if setting(chat.id, "badwords"):
        if any(
            normalize_text(word) in normalized
            for word in BAD_WORDS
        ):
            try:
                await message.delete()
                log_event(chat.id, f"فیلتر کلمات: {user.id}")
            except Exception:
                pass
            return

    # ضدتبلیغات
    if setting(chat.id, "antiad"):
        if len(URL_PATTERN.findall(text)) >= 3:
            try:
                await message.delete()
                log_event(chat.id, f"ضدتبلیغات: {user.id}")
            except Exception:
                pass
            return

    # ضد فوروارد
    if setting(chat.id, "antiforward"):
        if message.forward_origin:
            try:
                await message.delete()
            except Exception:
                pass


# =====================================================
# اسلومود و بکاپ
# =====================================================

async def slowmode(update, context):
    if not await admin_required(update):
        return

    if not context.args or not context.args[0].isdigit():
        await update.effective_message.reply_text(
            "مثال: /slowmode 10\nخاموش: /slowmode 0"
        )
        return

    seconds = max(0, min(int(context.args[0]), 3600))
    SLOWMODE_CACHE[update.effective_chat.id] = seconds

    await update.effective_message.reply_text(
        f"🐢 اسلومود روی {seconds} ثانیه تنظیم شد."
    )


async def backup(update, context):
    if not await admin_required(update):
        return

    try:
        with open(DB_PATH, "rb") as file:
            await context.bot.send_document(
                update.effective_chat.id,
                document=file,
                filename="cat_point_backup.db",
                caption="💾 پشتیبان دیتابیس CAT POINT"
            )
    except Exception:
        await update.effective_message.reply_text(
            "ساخت پشتیبان ناموفق بود."
        )


# =====================================================
# دستورهای فارسی
# =====================================================

PERSIAN_COMMANDS = {
    "شروع": start,
    "راهنما": help_cmd,
    "پروفایل": profile,
    "موجودی": balance,
    "روزانه": daily,
    "برترین": top,
    "انتقال": pay,
    "فروشگاه": shop,
    "خرید": buy,
    "کلکسیون": inventory,
    "ماموریت": mission,
    "بازی": games_cmd,
    "چالش": challenge,
    "پنل": panel,
    "آمار": stats,
    "وضعیت": guard_status,
    "گزارشات": guard_logs,
    "اخطار": warn,
    "حذف_اخطار": unwarn,
    "سکوت": mute,
    "آزاد": unmute,
    "مسدود": ban,
    "رفع_مسدود": unban,
    "اخراج": kick,
    "حذف": del_cmd,
    "پاکسازی": purge,
    "سنجاق": pin,
    "مدیران": admins,
    "آیدی": id_cmd,
    "گزارش": report,
    "قفل": lock,
    "بازکردن": unlock,
    "ضدرید": raid,
    "اعتماد": trust,
    "بی_اعتماد": untrust,
    "دامنه_مجاز": allowdomain,
    "حذف_دامنه": unallowdomain,
    "خوشامد": setwelcome,
    "پشتیبان": backup,
    "اسلومود": slowmode
}


async def persian_command_router(update, context):
    message = update.effective_message

    if not message or not message.text:
        return

    parts = message.text.strip().split()

    if not parts:
        return

    command = parts[0].split("@")[0].lstrip("/")

    if command not in PERSIAN_COMMANDS:
        return

    handler = PERSIAN_COMMANDS[command]

    fake_context = SimpleNamespace(
        bot=context.bot,
        args=parts[1:]
    )

    await handler(update, fake_context)


# =====================================================
# خطاها و اجرای ربات
# =====================================================

async def error_handler(update, context):
    log.exception("Bot error: %s", context.error)


def main():
    if not TOKEN:
        raise RuntimeError(
            "متغیر BOT_TOKEN تنظیم نشده است."
        )

    init_db()

    app = Application.builder().token(TOKEN).build()

    # دستورهای انگلیسی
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
        "inventory": inventory,
        "mission": mission,
        "games": games_cmd,
        "challenge": challenge,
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
        "id": id_cmd,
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
        app.add_handler(
            CommandHandler(name, handler),
            group=0
        )

    # دستورهای فارسی با مسیریاب متن
    app.add_handler(
        MessageHandler(
            filters.TEXT & filters.Regex(r"^/"),
            persian_command_router
        ),
        group=0
    )

    # دکمه‌ها
    app.add_handler(
        CallbackQueryHandler(callbacks),
        group=0
    )

    # اعضای جدید
    app.add_handler(
        MessageHandler(
            filters.StatusUpdate.NEW_CHAT_MEMBERS,
            new_members
        ),
        group=1
    )

    # نگهبان پیام‌ها
    app.add_handler(
        MessageHandler(
            filters.ChatType.GROUPS
            & ~filters.StatusUpdate.ALL,
            guard_message
        ),
        group=1
    )

    app.add_error_handler(error_handler)

    log.info("CAT POINT + CAT GUARD started")

    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
