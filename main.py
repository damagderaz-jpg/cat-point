
import os
import re
import time
import random
import sqlite3
import logging
import secrets
from datetime import datetime, timezone
from collections import defaultdict, deque
from urllib.parse import urlparse

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ChatPermissions
)
from telegram.constants import ChatType
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters
)

try:
    from openai import AsyncOpenAI
except ImportError:
    AsyncOpenAI = None


# ==========================================
# CONFIG
# ==========================================

TOKEN = os.getenv("BOT_TOKEN", "")
OWNER_ID = int(os.getenv("OWNER_ID", "0") or 0)
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
AI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")

DATA_DIR = os.getenv("DATA_DIR", ".")
os.makedirs(DATA_DIR, exist_ok=True)

DB_PATH = os.path.join(DATA_DIR, "cat_point.db")

MAX_POINTS = 1_000_000_000

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)

log = logging.getLogger("CAT-GUARD")

ai_client = (
    AsyncOpenAI(api_key=OPENAI_API_KEY)
    if OPENAI_API_KEY and AsyncOpenAI
    else None
)

RECENT_MESSAGES = defaultdict(lambda: deque(maxlen=500))
MESSAGE_TIMES = defaultdict(deque)
USER_AI_TIMES = {}
CAPTCHA_PENDING = {}
RAID_MODE = set()
GAMES = {}

SETTINGS = {
    "antispam": "ضداسپم",
    "antilink": "ضدلینک",
    "badwords": "فیلتر کلمات",
    "antiad": "ضدتبلیغات",
    "welcome": "خوش‌آمدگویی",
    "antiforward": "ضدفوروارد",
    "antibot": "ضدربات",
    "captcha": "تأیید ورود",
    "raid": "ضدرید"
}

SHOP = {
    "badge": ("🏷 نشان ویژه", 200),
    "vip": ("💎 عضویت VIP", 500),
    "legend": ("👑 نشان لجند", 1000),
    "cat": ("🐱 گربه طلایی", 1500),
    "diamond": ("💠 الماس آبی", 2500),
    "crown": ("👑 تاج پادشاهی", 5000),
    "gamer": ("🎮 گیمر حرفه‌ای", 750),
    "shield": ("🛡 سپر طلایی", 1200),
    "fire": ("🔥 شعله افسانه‌ای", 1800),
    "star": ("🌟 ستاره درخشان", 3000),
    "robot": ("🤖 ربات طلایی", 4000),
    "king": ("🏆 پادشاه CAT", 8000),
    "dragon": ("🐉 اژدهای افسانه‌ای", 12000),
    "moon": ("🌙 ماه نقره‌ای", 2200),
    "phoenix": ("🔥 ققنوس طلایی", 15000),
    "ghost": ("👻 روح مرموز", 3500),
    "unicorn": ("🦄 تک‌شاخ جادویی", 6500),
    "tiger": ("🐯 ببر سلطنتی", 9000),
    "galaxy": ("🌌 کهکشان", 20000),
    "hacker": ("💻 هکر افسانه‌ای", 5500),
    "boss": ("⚡ رئیس نهایی", 25000)
}

BAD_WORDS = [
    "spamword_example"
]

URL_PATTERN = re.compile(
    r"(?:https?://|www\.)[^\s]+|(?:t\.me/)[^\s]+",
    re.I
)


# ==========================================
# DATABASE
# ==========================================

def db():
    return sqlite3.connect(DB_PATH, timeout=20)


def is_owner(uid):
    return OWNER_ID != 0 and uid == OWNER_ID


def init_db():
    con = db()

    con.executescript("""
    CREATE TABLE IF NOT EXISTS players(
        user_id INTEGER PRIMARY KEY,
        username TEXT DEFAULT '',
        first_name TEXT DEFAULT '',
        points INTEGER DEFAULT 0,
        xp INTEGER DEFAULT 0,
        level INTEGER DEFAULT 1,
        last_daily TEXT
    );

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

    CREATE TABLE IF NOT EXISTS pets(
        user_id INTEGER PRIMARY KEY,
        name TEXT DEFAULT 'گربه',
        level INTEGER DEFAULT 1,
        xp INTEGER DEFAULT 0,
        hunger INTEGER DEFAULT 80,
        happiness INTEGER DEFAULT 70
    );
    """)

    con.commit()
    con.close()


def ensure_uid(uid):
    con = db()
    con.execute(
        "INSERT OR IGNORE INTO players(user_id) VALUES(?)",
        (uid,)
    )
    con.commit()
    con.close()


def ensure_player(user):
    ensure_uid(user.id)

    con = db()
    con.execute(
        """
        UPDATE players
        SET username=?,first_name=?
        WHERE user_id=?
        """,
        (user.username or "", user.first_name or "", user.id)
    )
    con.commit()
    con.close()


def get_player(uid):
    ensure_uid(uid)

    con = db()
    row = con.execute(
        "SELECT points,xp,level FROM players WHERE user_id=?",
        (uid,)
    ).fetchone()
    con.close()

    return row or (0, 0, 1)


def add_points(uid, amount):
    ensure_uid(uid)

    con = db()
    con.execute(
        """
        UPDATE players
        SET points=MIN(?,MAX(0,points+?))
        WHERE user_id=?
        """,
        (MAX_POINTS, amount, uid)
    )
    con.commit()
    con.close()


def add_xp(uid, amount):
    ensure_uid(uid)

    con = db()
    con.execute(
        "UPDATE players SET xp=xp+? WHERE user_id=?",
        (amount, uid)
    )

    xp, old_level = con.execute(
        "SELECT xp,level FROM players WHERE user_id=?",
        (uid,)
    ).fetchone()

    new_level = xp // 100 + 1
    bonus = max(0, new_level - old_level) * 25

    con.execute(
        """
        UPDATE players
        SET level=?,points=MIN(?,points+?)
        WHERE user_id=?
        """,
        (new_level, MAX_POINTS, bonus, uid)
    )

    con.commit()
    con.close()

    return new_level > old_level


def setting(cid, key):
    con = db()
    row = con.execute(
        """
        SELECT value FROM guard_settings
        WHERE chat_id=? AND setting=?
        """,
        (cid, key)
    ).fetchone()
    con.close()

    return row[0] if row else 1


def set_setting(cid, key, value):
    con = db()
    con.execute(
        """
        INSERT OR REPLACE INTO guard_settings
        VALUES(?,?,?)
        """,
        (cid, key, value)
    )
    con.commit()
    con.close()


def log_event(cid, message):
    con = db()
    con.execute(
        """
        INSERT INTO guard_logs(chat_id,text,created_at)
        VALUES(?,?,?)
        """,
        (
            cid,
            message[:1000],
            datetime.now(timezone.utc).isoformat()
        )
    )
    con.commit()
    con.close()


def trusted(cid, uid):
    con = db()
    row = con.execute(
        """
        SELECT 1 FROM guard_trusted
        WHERE chat_id=? AND user_id=?
        """,
        (cid, uid)
    ).fetchone()
    con.close()

    return bool(row)


# ==========================================
# PERMISSIONS
# ==========================================

async def is_admin(update, uid=None):
    try:
        member = await update.get_bot().get_chat_member(
            update.effective_chat.id,
            uid or update.effective_user.id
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


async def bot_can(update, permission):
    try:
        member = await update.get_bot().get_chat_member(
            update.effective_chat.id,
            update.get_bot().id
        )

        return (
            member.status == "creator"
            or (
                member.status == "administrator"
                and bool(getattr(member, permission, False))
            )
        )
    except Exception:
        return False


async def get_target(update):
    msg = update.effective_message

    if msg.reply_to_message:
        return msg.reply_to_message.from_user

    parts = (msg.text or "").split()

    if len(parts) > 1 and parts[1].isdigit():
        try:
            member = await update.get_bot().get_chat_member(
                update.effective_chat.id,
                int(parts[1])
            )
            return member.user
        except Exception:
            return None

    return None


# ==========================================
# KEYBOARDS
# ==========================================

def home_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("👤 پروفایل", callback_data="profile"),
            InlineKeyboardButton("🎁 روزانه", callback_data="daily")
        ],
        [
            InlineKeyboardButton("🏆 برترین‌ها", callback_data="top"),
            InlineKeyboardButton("🛒 فروشگاه", callback_data="shop")
        ],
        [
            InlineKeyboardButton("🎯 مأموریت", callback_data="mission"),
            InlineKeyboardButton("🎮 بازی", callback_data="games")
        ],
        [
            InlineKeyboardButton("🎒 کلکسیون", callback_data="inventory"),
            InlineKeyboardButton("🐾 پت من", callback_data="pet")
        ],
        [
            InlineKeyboardButton("🧠 CAT AI", callback_data="aihelp")
        ],
        [
            InlineKeyboardButton("🛡 پنل نگهبان", callback_data="panel")
        ]
    ])


def back_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "🏠 منوی اصلی",
                callback_data="home"
            )
        ]
    ])


def panel_keyboard(cid):
    rows = []

    for key, name in SETTINGS.items():
        status = "🟢 روشن" if setting(cid, key) else "🔴 خاموش"

        rows.append([
            InlineKeyboardButton(
                f"{name} | {status}",
                callback_data=f"toggle:{key}"
            )
        ])

    rows.append([
        InlineKeyboardButton(
            "🏠 منوی اصلی",
            callback_data="home"
        )
    ])

    return InlineKeyboardMarkup(rows)


def shop_keyboard():
    rows = []

    for key, (name, price) in SHOP.items():
        rows.append([
            InlineKeyboardButton(
                f"{name} | {price:,} سکه",
                callback_data=f"buy:{key}"
            )
        ])

    rows.append([
        InlineKeyboardButton("🏠 منوی اصلی", callback_data="home")
    ])

    return InlineKeyboardMarkup(rows)


def pet_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "🍗 غذا دادن | ۳۰ سکه",
                callback_data="petfeed"
            )
        ],
        [
            InlineKeyboardButton(
                "🎾 بازی با پت",
                callback_data="petplay"
            )
        ],
        [
            InlineKeyboardButton(
                "🏠 منوی اصلی",
                callback_data="home"
            )
        ]
    ])


# ==========================================
# ECONOMY
# ==========================================

def claim_daily(uid):
    today = datetime.now(timezone.utc).date().isoformat()

    con = db()
    con.execute("BEGIN IMMEDIATE")

    row = con.execute(
        "SELECT last_daily FROM players WHERE user_id=?",
        (uid,)
    ).fetchone()

    if row and row[0] == today:
        con.rollback()
        con.close()
        return None

    prize = random.randint(50, 200)

    con.execute(
        """
        UPDATE players
        SET points=MIN(?,points+?),last_daily=?
        WHERE user_id=?
        """,
        (MAX_POINTS, prize, today, uid)
    )

    con.commit()
    con.close()

    return prize


def purchase(uid, item):
    if item not in SHOP:
        return "missing", 0

    price = SHOP[item][1]

    con = db()
    con.execute("BEGIN IMMEDIATE")

    row = con.execute(
        "SELECT points FROM players WHERE user_id=?",
        (uid,)
    ).fetchone()

    points = row[0] if row else 0

    exists = con.execute(
        "SELECT 1 FROM inventory WHERE user_id=? AND item=?",
        (uid, item)
    ).fetchone()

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
        (price, uid)
    )

    con.execute(
        "INSERT INTO inventory VALUES(?,?)",
        (uid, item)
    )

    con.commit()
    con.close()

    return "success", points - price


def inventory_text(uid):
    con = db()
    rows = con.execute(
        "SELECT item FROM inventory WHERE user_id=?",
        (uid,)
    ).fetchall()
    con.close()

    if not rows:
        return "🎒 کلکسیون خالی است."

    return (
        "🎒 کلکسیون CAT POINT\n\n"
        + "\n".join(
            SHOP.get(item[0], (item[0], 0))[0]
            for item in rows
        )
    )


# ==========================================
# PET
# ==========================================

def ensure_pet(uid):
    ensure_uid(uid)

    con = db()
    con.execute(
        "INSERT OR IGNORE INTO pets(user_id) VALUES(?)",
        (uid,)
    )

    row = con.execute(
        """
        SELECT name,level,xp,hunger,happiness
        FROM pets WHERE user_id=?
        """,
        (uid,)
    ).fetchone()

    con.commit()
    con.close()

    return row


def pet_text(uid):
    name, level, xp, hunger, happiness = ensure_pet(uid)

    hunger_bar = "🟩" * (hunger // 20) + "⬜" * (5 - hunger // 20)
    happy_bar = "🟨" * (happiness // 20) + "⬜" * (5 - happiness // 20)

    return (
        "🐾 پت اختصاصی شما\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"🐱 اسم: {name}\n"
        f"⭐ سطح: {level}\n"
        f"✨ تجربه: {xp}\n\n"
        f"🍗 گرسنگی: {hunger}/100\n"
        f"{hunger_bar}\n\n"
        f"💖 خوشحالی: {happiness}/100\n"
        f"{happy_bar}"
    )


async def feed_pet(uid):
    ensure_pet(uid)

    con = db()
    con.execute("BEGIN IMMEDIATE")

    points = con.execute(
        "SELECT points FROM players WHERE user_id=?",
        (uid,)
    ).fetchone()[0]

    hunger = con.execute(
        "SELECT hunger FROM pets WHERE user_id=?",
        (uid,)
    ).fetchone()[0]

    if points < 30:
        con.rollback()
        con.close()
        return "💸 برای غذا دادن ۳۰ سکه لازم داری."

    if hunger >= 100:
        con.rollback()
        con.close()
        return "🐱 پتت کاملاً سیر است."

    con.execute(
        "UPDATE players SET points=points-30 WHERE user_id=?",
        (uid,)
    )

    con.execute(
        """
        UPDATE pets
        SET hunger=MIN(100,hunger+30),
            happiness=MIN(100,happiness+5)
        WHERE user_id=?
        """,
        (uid,)
    )

    con.commit()
    con.close()

    return "🍗 پتت غذا خورد! ۳۰ سکه کم شد."


async def play_pet(uid):
    ensure_pet(uid)

    con = db()
    con.execute("BEGIN IMMEDIATE")

    xp, happiness, hunger = con.execute(
        "SELECT xp,happiness,hunger FROM pets WHERE user_id=?",
        (uid,)
    ).fetchone()

    if hunger < 10:
        con.rollback()
        con.close()
        return "🍗 پتت گرسنه است؛ اول بهش غذا بده."

    xp += 10
    level = xp // 100 + 1

    con.execute(
        """
        UPDATE pets
        SET xp=?,
            level=?,
            happiness=MIN(100,happiness+20),
            hunger=MAX(0,hunger-5)
        WHERE user_id=?
        """,
        (xp, level, uid)
    )

    con.commit()
    con.close()

    return f"🎾 بازی انجام شد!\n✨ +۱۰ تجربه\n⭐ سطح پت: {level}"


# ==========================================
# USER COMMANDS
# ==========================================

async def start(update, context):
    user = update.effective_user
    ensure_player(user)

    await update.effective_message.reply_text(
        f"🐱 سلام {user.first_name}!\n"
        "به CAT POINT خوش اومدی!\n"
        "امتیاز جمع کن، بازی کن و آیتم بخر.",
        reply_markup=home_keyboard()
    )


async def help_cmd(update, context):
    await update.effective_message.reply_text(
        "🐱 راهنمای CAT GUARD\n\n"
        "اقتصاد:\n"
        "/me /balance /daily /top /shop /buy /inventory /pay\n"
        "/mission /pet /feed /playpet /renamepet\n\n"
        "هوش مصنوعی:\n"
        "/ai سوال شما\n\n"
        "مدیریت گروه:\n"
        "/panel /warn /unwarn /mute /unmute\n"
        "/ban /unban /kick /del /purge /pin\n"
        "/admins /id /report /lock /unlock /raid\n"
        "/trust /untrust /allowdomain /unallowdomain\n"
        "/setwelcome /guardstatus /guardlog /stats\n\n"
        "مالک:\n"
        "/ownerpanel /rich /addpoints /setpoints\n"
        "/removepoints /economy"
    )


async def profile(update, context):
    user = update.effective_user
    ensure_player(user)

    points, xp, level = get_player(user.id)

    await update.effective_message.reply_text(
        f"👤 {user.first_name}\n"
        f"💰 سکه: {points:,}\n"
        f"⭐ تجربه: {xp}\n"
        f"🏅 سطح: {level}\n"
        f"🆔 {user.id}"
    )


async def balance(update, context):
    ensure_player(update.effective_user)

    points = get_player(update.effective_user.id)[0]

    await update.effective_message.reply_text(
        f"💰 موجودی: {points:,} سکه"
    )


async def daily(update, context):
    ensure_player(update.effective_user)

    prize = claim_daily(update.effective_user.id)

    await update.effective_message.reply_text(
        "⏳ جایزه امروز را قبلاً گرفتی."
        if prize is None
        else f"🎉 جایزه روزانه: +{prize} سکه"
    )


async def top(update, context):
    con = db()
    rows = con.execute(
        """
        SELECT first_name,points,level
        FROM players
        ORDER BY points DESC
        LIMIT 10
        """
    ).fetchall()
    con.close()

    text = "🏆 برترین کاربران\n━━━━━━━━━━━━━━━━━━\n"

    for i, (name, points, level) in enumerate(rows, 1):
        text += f"\n{i}. {name or 'کاربر'} | 💰 {points:,} | سطح {level}"

    await update.effective_message.reply_text(text)


async def shop(update, context):
    text = "🛒 فروشگاه CAT POINT\n━━━━━━━━━━━━━━━━━━\n"

    for name, price in SHOP.values():
        text += f"\n{name} — {price:,} سکه"

    await update.effective_message.reply_text(
        text,
        reply_markup=shop_keyboard()
    )


async def buy(update, context):
    if not context.args:
        await update.effective_message.reply_text(
            "مثال: /buy vip"
        )
        return

    ensure_player(update.effective_user)

    item = context.args[0].lower()
    result, points = purchase(update.effective_user.id, item)

    messages = {
        "missing": "❌ محصول وجود ندارد.",
        "owned": "این آیتم را قبلاً خریدی.",
        "poor": "💸 سکه کافی نیست.",
    }

    text = messages.get(
        result,
        f"🎉 خرید موفق: {SHOP[item][0]}\n💰 موجودی: {points:,}"
    )

    await update.effective_message.reply_text(text)


async def inventory_cmd(update, context):
    await update.effective_message.reply_text(
        inventory_text(update.effective_user.id)
    )


async def pay(update, context):
    target = await get_target(update)
    msg = update.effective_message

    if msg.reply_to_message and context.args:
        amount_text = context.args[0]
    elif len(context.args) >= 2:
        amount_text = context.args[1]
    else:
        amount_text = ""

    if not target or not amount_text.isdigit():
        await msg.reply_text(
            "روی پیام کاربر ریپلای کن و /pay مقدار بزن."
        )
        return

    amount = int(amount_text)
    sender = update.effective_user

    if amount <= 0 or sender.id == target.id:
        await msg.reply_text("مقدار یا مقصد نامعتبر است.")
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
        await msg.reply_text("موجودی کافی نیست.")
        return

    con.execute(
        "UPDATE players SET points=points-? WHERE user_id=?",
        (amount, sender.id)
    )

    con.execute(
        """
        UPDATE players
        SET points=MIN(?,points+?)
        WHERE user_id=?
        """,
        (MAX_POINTS, amount, target.id)
    )

    con.commit()
    con.close()

    await msg.reply_text(
        f"✅ {amount:,} سکه به {target.first_name} منتقل شد."
    )


async def mission(update, context):
    day = datetime.now(timezone.utc).date().isoformat()

    con = db()
    row = con.execute(
        """
        SELECT messages,claimed
        FROM missions
        WHERE user_id=? AND day=?
        """,
        (update.effective_user.id, day)
    ).fetchone()
    con.close()

    messages, claimed = row or (0, 0)

    await update.effective_message.reply_text(
        f"🎯 مأموریت روزانه\n"
        f"💬 پیام‌ها: {messages}/20\n"
        f"🎁 جایزه: ۱۰۰ سکه\n"
        + ("✅ جایزه دریافت شده." if claimed else "برای تکمیل در گروه فعالیت کن.")
    )


async def pet_cmd(update, context):
    await update.effective_message.reply_text(
        pet_text(update.effective_user.id),
        reply_markup=pet_keyboard()
    )


async def rename_pet(update, context):
    if not context.args:
        await update.effective_message.reply_text(
            "مثال: /renamepet پشمک"
        )
        return

    name = " ".join(context.args).strip()[:24]

    if not name:
        return

    ensure_pet(update.effective_user.id)

    con = db()
    con.execute(
        "UPDATE pets SET name=? WHERE user_id=?",
        (name, update.effective_user.id)
    )
    con.commit()
    con.close()

    await update.effective_message.reply_text(
        f"🐱 اسم پتت شد «{name}»."
    )


# ==========================================
# CAT AI
# ==========================================

async def ai_cmd(update, context):
    if not ai_client:
        await update.effective_message.reply_text(
            "🧠 CAT AI هنوز تنظیم نشده است.\n"
            "مالک باید OPENAI_API_KEY را در محیط اجرا تنظیم کند."
        )
        return

    if not context.args:
        await update.effective_message.reply_text(
            "🧠 CAT AI آماده است!\n"
            "مثال:\n/ai سلام، خودتو معرفی کن"
        )
        return

    uid = update.effective_user.id
    now = time.time()

    if now - USER_AI_TIMES.get(uid, 0) < 8:
        await update.effective_message.reply_text(
            "⏳ کمی صبر کن و دوباره امتحان کن."
        )
        return

    USER_AI_TIMES[uid] = now

    question = " ".join(context.args)[:4000]

    try:
        response = await ai_client.chat.completions.create(
            model=AI_MODEL,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "تو CAT AI هستی؛ یک دستیار دوستانه و مفید. "
                        "به فارسی روان پاسخ بده مگر اینکه کاربر زبان دیگری بخواهد. "
                        "پاسخ‌ها را روشن، دقیق و متناسب با سن کاربر نگه دار. "
                        "برای مدیریت تلگرام راهنمایی امن و قانونی بده."
                    )
                },
                {
                    "role": "user",
                    "content": question
                }
            ],
            max_tokens=900
        )

        answer = response.choices[0].message.content or "پاسخی دریافت نشد."

        await update.effective_message.reply_text(
            answer[:4000]
        )

    except Exception:
        log.exception("AI request failed")

        await update.effective_message.reply_text(
            "⚠️ در اتصال به CAT AI مشکلی پیش آمد. دوباره امتحان کن."
        )


# ==========================================
# OWNER PANEL
# ==========================================

async def ownerpanel(update, context):
    if not is_owner(update.effective_user.id):
        await update.effective_message.reply_text(
            "⛔ فقط مالک اجازه دارد."
        )
        return

    await update.effective_message.reply_text(
        "👑 پنل مالک CAT POINT\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "/rich شارژ حساب مالک\n"
        "/addpoints ID AMOUNT افزودن سکه\n"
        "/setpoints ID AMOUNT تنظیم موجودی\n"
        "/removepoints ID AMOUNT کسر سکه\n"
        "/economy آمار اقتصاد\n"
        "/stats آمار ربات\n"
        "/guardstatus وضعیت امنیت\n\n"
        "حداکثر موجودی: یک میلیارد سکه"
    )


async def rich(update, context):
    if not is_owner(update.effective_user.id):
        await update.effective_message.reply_text("⛔ دسترسی ندارید.")
        return

    ensure_player(update.effective_user)

    con = db()
    con.execute(
        "UPDATE players SET points=? WHERE user_id=?",
        (MAX_POINTS, update.effective_user.id)
    )
    con.commit()
    con.close()

    await update.effective_message.reply_text(
        "👑 حساب مالک شارژ شد: 1,000,000,000 سکه"
    )


def owner_args(update, context, mode):
    if not is_owner(update.effective_user.id):
        return None

    if len(context.args) != 2:
        return False

    if not all(x.isdigit() for x in context.args):
        return False

    uid, amount = map(int, context.args)

    if uid <= 0 or amount < 0 or amount > MAX_POINTS:
        return False

    if mode in ("add", "remove") and amount == 0:
        return False

    return uid, amount


async def addpoints(update, context):
    args = owner_args(update, context, "add")

    if args is None:
        await update.effective_message.reply_text("⛔ دسترسی ندارید.")
        return

    if args is False:
        await update.effective_message.reply_text(
            "فرمت: /addpoints USER_ID AMOUNT"
        )
        return

    uid, amount = args
    add_points(uid, amount)

    await update.effective_message.reply_text(
        f"✅ موجودی جدید: {get_player(uid)[0]:,}"
    )


async def setpoints(update, context):
    args = owner_args(update, context, "set")

    if args is None:
        await update.effective_message.reply_text("⛔ دسترسی ندارید.")
        return

    if args is False:
        await update.effective_message.reply_text(
            "فرمت: /setpoints USER_ID AMOUNT"
        )
        return

    uid, amount = args
    ensure_uid(uid)

    con = db()
    con.execute(
        "UPDATE players SET points=? WHERE user_id=?",
        (amount, uid)
    )
    con.commit()
    con.close()

    await update.effective_message.reply_text(
        f"✅ موجودی {uid} روی {amount:,} تنظیم شد."
    )


async def removepoints(update, context):
    args = owner_args(update, context, "remove")

    if args is None:
        await update.effective_message.reply_text("⛔ دسترسی ندارید.")
        return

    if args is False:
        await update.effective_message.reply_text(
            "فرمت: /removepoints USER_ID AMOUNT"
        )
        return

    uid, amount = args

    con = db()
    con.execute(
        "UPDATE players SET points=MAX(0,points-?) WHERE user_id=?",
        (amount, uid)
    )
    con.commit()

    row = con.execute(
        "SELECT points FROM players WHERE user_id=?",
        (uid,)
    ).fetchone()

    con.close()

    await update.effective_message.reply_text(
        f"✅ موجودی جدید: {row[0] if row else 0:,}"
    )


async def economy(update, context):
    if not is_owner(update.effective_user.id):
        await update.effective_message.reply_text("⛔ دسترسی ندارید.")
        return

    con = db()

    users, total, average = con.execute(
        """
        SELECT COUNT(*),COALESCE(SUM(points),0),
               COALESCE(AVG(points),0)
        FROM players
        """
    ).fetchone()

    items = con.execute(
        "SELECT COUNT(*) FROM inventory"
    ).fetchone()[0]

    con.close()

    await update.effective_message.reply_text(
        f"📊 اقتصاد CAT POINT\n"
        f"👥 کاربران: {users:,}\n"
        f"💰 مجموع سکه: {total:,}\n"
        f"📈 میانگین: {int(average):,}\n"
        f"🎒 آیتم‌ها: {items:,}"
    )


# ==========================================
# GROUP MODERATION
# ==========================================

async def warn(update, context):
    if not await admin_required(update):
        return

    target = await get_target(update)

    if not target or await is_admin(update, target.id):
        await update.effective_message.reply_text(
            "کاربر معتبر نیست یا مدیر است."
        )
        return

    con = db()
    con.execute(
        """
        INSERT INTO guard_warnings VALUES(?,?,1)
        ON CONFLICT(chat_id,user_id)
        DO UPDATE SET count=count+1
        """,
        (update.effective_chat.id, target.id)
    )

    count = con.execute(
        """
        SELECT count FROM guard_warnings
        WHERE chat_id=? AND user_id=?
        """,
        (update.effective_chat.id, target.id)
    ).fetchone()[0]

    con.commit()
    con.close()

    log_event(update.effective_chat.id, f"اخطار {target.id}: {count}")

    if count >= 3:
        try:
            await update.get_bot().restrict_chat_member(
                update.effective_chat.id,
                target.id,
                ChatPermissions(can_send_messages=False)
            )
            text = "🔇 سه اخطار؛ کاربر محدود شد."
        except Exception:
            text = "اخطار ثبت شد؛ محدودسازی ناموفق بود."
    else:
        text = f"⚠️ اخطار {count}/3 برای {target.first_name} ثبت شد."

    await update.effective_message.reply_text(text)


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

    await update.effective_message.reply_text("✅ اخطارها پاک شد.")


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
        minutes = int(context.args[0])

    minutes = max(1, min(minutes, 10080))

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
            update.effective_chat.id,
            target.id
        )
        await update.effective_message.reply_text("🚫 کاربر مسدود شد.")

    except Exception:
        await update.effective_message.reply_text("عملیات ناموفق بود.")


async def unban(update, context):
    if not await admin_required(update):
        return

    target = await get_target(update)

    if not target:
        await update.effective_message.reply_text(
            "آیدی کاربر را بعد از دستور وارد کن."
        )
        return

    try:
        await update.get_bot().unban_chat_member(
            update.effective_chat.id,
            target.id
        )
        await update.effective_message.reply_text("✅ مسدودیت برداشته شد.")

    except Exception:
        await update.effective_message.reply_text("عملیات ناموفق بود.")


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
            update.effective_chat.id,
            target.id
        )
        await update.get_bot().unban_chat_member(
            update.effective_chat.id,
            target.id
        )

        await update.effective_message.reply_text("👢 کاربر اخراج شد.")

    except Exception:
        await update.effective_message.reply_text("عملیات ناموفق بود.")


async def pin(update, context):
    if not await admin_required(update):
        return

    if not update.effective_message.reply_to_message:
        await update.effective_message.reply_text(
            "روی پیام ریپلای کن."
        )
        return

    try:
        await update.effective_message.reply_to_message.pin()
        await update.effective_message.reply_text("📌 پیام سنجاق شد.")
    except Exception:
        await update.effective_message.reply_text("نتونستم پیام رو سنجاق کنم.")


async def admins(update, context):
    if update.effective_chat.type == ChatType.PRIVATE:
        return

    members = await update.get_bot().get_chat_administrators(
        update.effective_chat.id
    )

    text = "👮 مدیران گروه\n"

    for member in members:
        text += f"\n• {member.user.first_name} | {member.user.id}"

    await update.effective_message.reply_text(text)


async def id_cmd(update, context):
    target = (
        update.effective_message.reply_to_message.from_user
        if update.effective_message.reply_to_message
        else update.effective_user
    )

    await update.effective_message.reply_text(
        f"👤 شناسه: {target.id}\n"
        f"💬 شناسه گروه: {update.effective_chat.id}"
    )


async def report(update, context):
    msg = update.effective_message

    if not msg.reply_to_message:
        await msg.reply_text("برای گزارش روی پیام ریپلای کن.")
        return

    target = msg.reply_to_message.from_user

    log_event(
        update.effective_chat.id,
        f"گزارش از {update.effective_user.id} درباره {target.id}"
    )

    await msg.reply_text(
        f"🚨 گزارش ثبت شد: {target.first_name} | {target.id}"
    )


async def del_cmd(update, context):
    if not await admin_required(update):
        return

    if not await bot_can(update, "can_delete_messages"):
        await update.effective_message.reply_text(
            "ربات اجازه حذف پیام ندارد."
        )
        return

    msg = update.effective_message

    if msg.reply_to_message:
        ids = [
            msg.reply_to_message.message_id,
            msg.message_id
        ]
    elif context.args and context.args[0].isdigit():
        count = max(1, min(int(context.args[0]), 100))
        ids = list(RECENT_MESSAGES[update.effective_chat.id])[-count:]
        ids.append(msg.message_id)
    else:
        await msg.reply_text(
            "مثال: /del 10 یا روی پیام ریپلای کن."
        )
        return

    for message_id in reversed(list(dict.fromkeys(ids))):
        try:
            await update.get_bot().delete_message(
                update.effective_chat.id,
                message_id
            )
        except Exception:
            pass


async def purge(update, context):
    if not context.args or not context.args[0].isdigit():
        await update.effective_message.reply_text("مثال: /purge 30")
        return

    context.args = [
        str(min(100, max(1, int(context.args[0]))))
    ]

    await del_cmd(update, context)


async def lock(update, context):
    if not await admin_required(update):
        return

    try:
        await update.get_bot().set_chat_permissions(
            update.effective_chat.id,
            ChatPermissions(can_send_messages=False)
        )
        await update.effective_message.reply_text("🔒 گروه قفل شد.")
    except Exception:
        await update.effective_message.reply_text("قفل ناموفق بود.")


async def unlock(update, context):
    if not await admin_required(update):
        return

    try:
        await update.get_bot().set_chat_permissions(
            update.effective_chat.id,
            ChatPermissions.all_permissions()
        )
        await update.effective_message.reply_text("🔓 گروه باز شد.")
    except Exception:
        await update.effective_message.reply_text("بازکردن ناموفق بود.")


async def raid(update, context):
    if not await admin_required(update):
        return

    cid = update.effective_chat.id

    if context.args and context.args[0].lower() in ("off", "خاموش", "0"):
        RAID_MODE.discard(cid)
        text = "✅ ضدرید خاموش شد."
    else:
        RAID_MODE.add(cid)
        text = "🚨 ضدرید فعال شد."

    await update.effective_message.reply_text(text)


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
        "INSERT OR IGNORE INTO guard_trusted VALUES(?,?)",
        (update.effective_chat.id, target.id)
    )
    con.commit()
    con.close()

    await update.effective_message.reply_text("✅ کاربر مطمئن شد.")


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
        "کاربر از فهرست مطمئن‌ها حذف شد."
    )


def clean_domain(value):
    value = value.lower().strip()
    if "://" not in value:
        value = "https://" + value

    try:
        return (urlparse(value).hostname or "").removeprefix("www.")
    except Exception:
        return ""


def domain_allowed(cid, url):
    domain = clean_domain(url)

    if not domain:
        return False

    con = db()
    rows = con.execute(
        "SELECT domain FROM allowed_domains WHERE chat_id=?",
        (cid,)
    ).fetchall()
    con.close()

    return any(
        domain == row[0] or domain.endswith("." + row[0])
        for row in rows
    )


async def allowdomain(update, context):
    if not await admin_required(update):
        return

    domain = clean_domain(context.args[0]) if context.args else ""

    if not re.fullmatch(r"[a-z0-9.-]+", domain):
        await update.effective_message.reply_text(
            "مثال: /allowdomain example.ir"
        )
        return

    con = db()
    con.execute(
        "INSERT OR IGNORE INTO allowed_domains VALUES(?,?)",
        (update.effective_chat.id, domain)
    )
    con.commit()
    con.close()

    await update.effective_message.reply_text(
        f"✅ {domain} مجاز شد."
    )


async def unallowdomain(update, context):
    if not await admin_required(update):
        return

    domain = clean_domain(context.args[0]) if context.args else ""

    con = db()
    con.execute(
        "DELETE FROM allowed_domains WHERE chat_id=? AND domain=?",
        (update.effective_chat.id, domain)
    )
    con.commit()
    con.close()

    await update.effective_message.reply_text("دامنه حذف شد.")


async def panel(update, context):
    if not await admin_required(update):
        return

    await update.effective_message.reply_text(
        "🛡 پنل امنیتی CAT GUARD",
        reply_markup=panel_keyboard(update.effective_chat.id)
    )


async def guard_status(update, context):
    cid = update.effective_chat.id

    text = "🛡 وضعیت امنیت گروه\n━━━━━━━━━━━━━━━━━━\n"

    for key, name in SETTINGS.items():
        text += (
            f"\n{name}: "
            f"{'🟢 روشن' if setting(cid,key) else '🔴 خاموش'}"
        )

    await update.effective_message.reply_text(text)


async def guard_logs(update, context):
    if not await admin_required(update):
        return

    con = db()
    rows = con.execute(
        """
        SELECT text FROM guard_logs
        WHERE chat_id=?
        ORDER BY id DESC LIMIT 15
        """,
        (update.effective_chat.id,)
    ).fetchall()
    con.close()

    text = "📋 گزارش امنیتی\n"

    if rows:
        text += "\n".join("• " + row[0] for row in rows)
    else:
        text += "گزارشی وجود ندارد."

    await update.effective_message.reply_text(text)


async def stats(update, context):
    con = db()

    users = con.execute(
        "SELECT COUNT(*) FROM players"
    ).fetchone()[0]

    points = con.execute(
        "SELECT COALESCE(SUM(points),0) FROM players"
    ).fetchone()[0]

    con.close()

    await update.effective_message.reply_text(
        f"📊 آمار CAT POINT\n"
        f"👥 کاربران: {users:,}\n"
        f"💰 مجموع سکه: {points:,}"
    )


async def setwelcome(update, context):
    if not await admin_required(update):
        return

    if not context.args:
        await update.effective_message.reply_text(
            "مثال: /setwelcome سلام {name}"
        )
        return

    text = " ".join(context.args)[:1000]

    con = db()
    con.execute(
        """
        INSERT INTO group_config VALUES(?,?)
        ON CONFLICT(chat_id)
        DO UPDATE SET welcome_text=excluded.welcome_text
        """,
        (update.effective_chat.id, text)
    )
    con.commit()
    con.close()

    await update.effective_message.reply_text(
        "✅ متن خوش‌آمد ذخیره شد."
    )


# ==========================================
# GAMES
# ==========================================

async def games_cmd(update, context):
    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "✊ سنگ کاغذ قیچی",
                callback_data="game:rps"
            )
        ],
        [
            InlineKeyboardButton(
                "🧠 سؤال ریاضی",
                callback_data="game:math"
            )
        ],
        [
            InlineKeyboardButton(
                "🏠 منوی اصلی",
                callback_data="home"
            )
        ]
    ])

    await update.effective_message.reply_text(
        "🎮 بازی‌های CAT POINT",
        reply_markup=keyboard
    )


async def challenge(update, context):
    if not update.effective_message.reply_to_message:
        await update.effective_message.reply_text(
            "روی پیام یک بازیکن ریپلای کن."
        )
        return

    target = update.effective_message.reply_to_message.from_user

    if target.id == update.effective_user.id or target.is_bot:
        await update.effective_message.reply_text(
            "این بازیکن قابل دعوت نیست."
        )
        return

    gid = secrets.token_hex(3)

    GAMES[gid] = {
        "owner": update.effective_user.id,
        "target": target.id,
        "chat_id": update.effective_chat.id,
        "type": "rps",
        "choices": {}
    }

    keyboard = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "قبول دعوت",
                callback_data=f"accept:{gid}"
            ),
            InlineKeyboardButton(
                "رد دعوت",
                callback_data=f"reject:{gid}"
            )
        ]
    ])

    await update.effective_message.reply_text(
        f"🎮 دعوت بازی برای {target.first_name}",
        reply_markup=keyboard
    )


# ==========================================
# CALLBACKS
# ==========================================

async def callbacks(update, context):
    query = update.callback_query
    data = query.data
    uid = query.from_user.id
    cid = query.message.chat.id

    await query.answer()

    if data == "home":
        await query.edit_message_text(
            "🐱 منوی اصلی CAT POINT",
            reply_markup=home_keyboard()
        )
        return

    if data == "profile":
        points, xp, level = get_player(uid)
        await query.edit_message_text(
            f"👤 پروفایل\n"
            f"💰 سکه: {points:,}\n"
            f"⭐ تجربه: {xp}\n"
            f"🏅 سطح: {level}",
            reply_markup=back_keyboard()
        )
        return

    if data == "daily":
        prize = claim_daily(uid)
        await query.edit_message_text(
            "⏳ جایزه امروز را گرفتی."
            if prize is None
            else f"🎉 +{prize} سکه دریافت کردی!",
            reply_markup=back_keyboard()
        )
        return

    if data == "top":
        con = db()
        rows = con.execute(
            """
            SELECT first_name,points,level
            FROM players ORDER BY points DESC LIMIT 10
            """
        ).fetchall()
        con.close()

        text = "🏆 برترین‌ها\n"

        for i, row in enumerate(rows, 1):
            text += f"\n{i}. {row[0] or 'کاربر'} | {row[1]:,}"

        await query.edit_message_text(
            text,
            reply_markup=back_keyboard()
        )
        return

    if data == "shop":
        await query.edit_message_text(
            "🛒 فروشگاه CAT POINT",
            reply_markup=shop_keyboard()
        )
        return

    if data.startswith("buy:"):
        item = data.split(":", 1)[1]
        result, points = purchase(uid, item)

        messages = {
            "missing": "محصول پیدا نشد.",
            "owned": "این آیتم را قبلاً خریدی.",
            "poor": "سکه کافی نداری."
        }

        text = messages.get(
            result,
            f"🎉 خرید موفق!\n{SHOP[item][0]}\n💰 موجودی: {points:,}"
        )

        await query.edit_message_text(
            text,
            reply_markup=back_keyboard()
        )
        return

    if data == "inventory":
        await query.edit_message_text(
            inventory_text(uid),
            reply_markup=back_keyboard()
        )
        return

    if data == "pet":
        await query.edit_message_text(
            pet_text(uid),
            reply_markup=pet_keyboard()
        )
        return

    if data == "petfeed":
        text = await feed_pet(uid)

        await query.edit_message_text(
            text + "\n\n" + pet_text(uid),
            reply_markup=pet_keyboard()
        )
        return

    if data == "petplay":
        text = await play_pet(uid)

        await query.edit_message_text(
            text + "\n\n" + pet_text(uid),
            reply_markup=pet_keyboard()
        )
        return

    if data == "mission":
        await query.edit_message_text(
            "🎯 مأموریت روزانه\n۲۰ پیام در گروه بفرست.\n🎁 جایزه: ۱۰۰ سکه",
            reply_markup=back_keyboard()
        )
        return

    if data == "games":
        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    "✊ سنگ کاغذ قیچی",
                    callback_data="game:rps"
                )
            ],
            [
                InlineKeyboardButton(
                    "🧠 سؤال ریاضی",
                    callback_data="game:math"
                )
            ],
            [
                InlineKeyboardButton(
                    "🏠 منوی اصلی",
                    callback_data="home"
                )
            ]
        ])

        await query.edit_message_text(
            "🎮 بازی‌ها",
            reply_markup=keyboard
        )
        return

    if data == "game:rps":
        choices = ["سنگ", "کاغذ", "قیچی"]
        bot_choice = random.choice(choices)

        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    "✊ سنگ",
                    callback_data="rps:سنگ"
                ),
                InlineKeyboardButton(
                    "📄 کاغذ",
                    callback_data="rps:کاغذ"
                ),
                InlineKeyboardButton(
                    "✂️ قیچی",
                    callback_data="rps:قیچی"
                )
            ]
        ])

        context.user_data["rps_bot"] = bot_choice

        await query.edit_message_text(
            "انتخاب کن:",
            reply_markup=keyboard
        )
        return

    if data.startswith("rps:"):
        choice = data.split(":", 1)[1]
        bot_choice = context.user_data.get("rps_bot", "سنگ")

        if choice == bot_choice:
            text = f"🤝 مساوی!\nانتخاب تو: {choice}\nانتخاب من: {bot_choice}"
        elif (
            (choice == "سنگ" and bot_choice == "قیچی")
            or (choice == "کاغذ" and bot_choice == "سنگ")
            or (choice == "قیچی" and bot_choice == "کاغذ")
        ):
            add_points(uid, 25)
            add_xp(uid, 10)
            text = f"🎉 بردی!\n+۲۵ سکه\nانتخاب من: {bot_choice}"
        else:
            text = f"🤖 این بار من بردم!\nانتخاب من: {bot_choice}"

        await query.edit_message_text(
            text,
            reply_markup=back_keyboard()
        )
        return

    if data == "game:math":
        a = random.randint(2, 20)
        b = random.randint(2, 20)
        answer = a + b

        options = {answer}

        while len(options) < 4:
            options.add(answer + random.randint(-8, 8))

        options = list(options)
        random.shuffle(options)

        context.user_data["math_answer"] = answer

        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton(
                    str(options[0]), callback_data=f"math:{options[0]}"
                ),
                InlineKeyboardButton(
                    str(options[1]), callback_data=f"math:{options[1]}"
                )
            ],
            [
                InlineKeyboardButton(
                    str(options[2]), callback_data=f"math:{options[2]}"
                ),
                InlineKeyboardButton(
                    str(options[3]), callback_data=f"math:{options[3]}"
                )
            ]
        ])

        await query.edit_message_text(
            f"🧠 جواب این سؤال چیست؟\n{a} + {b} = ؟",
            reply_markup=keyboard
        )
        return

    if data.startswith("math:"):
        answer = context.user_data.get("math_answer")
        selected = int(data.split(":")[1])

        if answer == selected:
            add_points(uid, 20)
            add_xp(uid, 10)
            text = "🎉 آفرین! +۲۰ سکه و +۱۰ تجربه"
        else:
            text = f"❌ جواب درست {answer} بود."

        await query.edit_message_text(
            text,
            reply_markup=back_keyboard()
        )
        return

    if data == "panel":
        if not await is_admin(update):
            await query.answer(
                "فقط مدیران اجازه دارند.",
                show_alert=True
            )
            return

        await query.edit_message_text(
            "🛡 پنل امنیتی CAT GUARD",
            reply_markup=panel_keyboard(cid)
        )
        return

    if data.startswith("toggle:"):
        if not await is_admin(update):
            await query.answer(
                "دسترسی ندارید.",
                show_alert=True
            )
            return

        key = data.split(":", 1)[1]

        if key not in SETTINGS:
            return

        value = 0 if setting(cid, key) else 1
        set_setting(cid, key, value)

        await query.edit_message_text(
            "🛡 پنل امنیتی CAT GUARD",
            reply_markup=panel_keyboard(cid)
        )
        return

    if data == "aihelp":
        await query.edit_message_text(
            "🧠 برای صحبت با CAT AI از این دستور استفاده کن:\n"
            "/ai سؤال خودت را بنویس",
            reply_markup=back_keyboard()
        )
        return

    if data.startswith("accept:"):
        gid = data.split(":")[1]
        game = GAMES.get(gid)

        if not game or uid != game["target"]:
            await query.answer("این دعوت برای تو نیست.", show_alert=True)
            return

        game["accepted"] = True

        await query.edit_message_text(
            "🎮 دعوت پذیرفته شد! از دستور /games برای شروع بازی استفاده کنید.",
            reply_markup=back_keyboard()
        )
        return

    if data.startswith("reject:"):
        gid = data.split(":")[1]
        game = GAMES.get(gid)

        if game and uid == game["target"]:
            GAMES.pop(gid, None)

        await query.edit_message_text(
            "دعوت رد شد.",
            reply_markup=back_keyboard()
        )
        return


# ==========================================
# NEW MEMBERS / CAPTCHA
# ==========================================

async def new_members(update, context):
    chat = update.effective_chat

    for user in update.effective_message.new_chat_members:
        if user.is_bot:
            if setting(chat.id, "antibot"):
                try:
                    await context.bot.ban_chat_member(
                        chat.id,
                        user.id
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

            welcome = (
                row[0] if row and row[0]
                else "🐱 خوش اومدی {name}!"
            )

            await update.effective_message.reply_text(
                welcome.replace("{name}", user.first_name)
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
                f"🔐 {user.first_name}، جواب {a} + {b} چند می‌شود؟",
                reply_markup=keyboard
            )


# ==========================================
# MESSAGE SECURITY
# ==========================================

async def message_handler(update, context):
    msg = update.effective_message
    user = update.effective_user
    chat = update.effective_chat

    if not msg or not user or chat.type == ChatType.PRIVATE:
        return

    ensure_player(user)

    cid = chat.id
    uid = user.id

    RECENT_MESSAGES[cid].append(msg.message_id)

    if user.is_bot:
        return

    if await is_admin(update, uid) or trusted(cid, uid):
        return

    text = msg.text or msg.caption or ""

    # CAPTCHA restriction
    if (cid, uid) in CAPTCHA_PENDING:
        if setting(cid, "captcha"):
            try:
                await msg.delete()
            except Exception:
                pass
            return

    # Raid protection
    if cid in RAID_MODE:
        times = MESSAGE_TIMES[(cid, uid)]
        now = time.time()
        times.append(now)

        while times and now - times[0] > 10:
            times.popleft()

        if len(times) > 5:
            try:
                await msg.delete()
            except Exception:
                pass
            return

    # Antispam
    if setting(cid, "antispam"):
        times = MESSAGE_TIMES[(cid, uid)]
        now = time.time()
        times.append(now)

        while times and now - times[0] > 8:
            times.popleft()

        if len(times) > 6:
            try:
                await msg.delete()
                await context.bot.restrict_chat_member(
                    cid,
                    uid,
                    ChatPermissions(can_send_messages=False),
                    until_date=int(time.time()) + 30
                )
                log_event(cid, f"اسپم کاربر {uid}")
            except Exception:
                pass
            return

    # Antiforward
    if setting(cid, "antiforward") and msg.forward_origin:
        try:
            await msg.delete()
        except Exception:
            pass
        return

    # Antilink
    if setting(cid, "antilink"):
        links = URL_PATTERN.findall(text)

        for link in links:
            if not domain_allowed(cid, link):
                try:
                    await msg.delete()
                    log_event(cid, f"لینک حذف شد از {uid}")
                except Exception:
                    pass
                return

    # Bad words
    if setting(cid, "badwords"):
        lowered = text.lower()

        if any(word.lower() in lowered for word in BAD_WORDS):
            try:
                await msg.delete()
                log_event(cid, f"کلمه فیلترشده از {uid}")
            except Exception:
                pass
            return

    # Anti-ad
    if setting(cid, "antiad"):
        if (
            "تبلیغ" in text.lower()
            and ("http" in text.lower() or "t.me/" in text.lower())
        ):
            try:
                await msg.delete()
            except Exception:
                pass
            return

    # Mission progress
    today = datetime.now(timezone.utc).date().isoformat()

    con = db()
    con.execute(
        """
        INSERT INTO missions(user_id,day,messages)
        VALUES(?,?,1)
        ON CONFLICT(user_id,day)
        DO UPDATE SET messages=messages+1
        """,
        (uid, today)
    )

    row = con.execute(
        """
        SELECT messages,claimed
        FROM missions WHERE user_id=? AND day=?
        """,
        (uid, today)
    ).fetchone()

    if row and row[0] >= 20 and not row[1]:
        con.execute(
            """
            UPDATE missions SET claimed=1
            WHERE user_id=? AND day=?
            """,
            (uid, today)
        )
        con.execute(
            "UPDATE players SET points=MIN(?,points+100) WHERE user_id=?",
            (MAX_POINTS, uid)
        )

        con.commit()
        con.close()

        await msg.reply_text(
            "🎯 مأموریت تکمیل شد!\n🎁 +۱۰۰ سکه دریافت کردی."
        )
    else:
        con.commit()
        con.close()

    # XP cooldown
    key = (cid, uid)
    now = time.time()

    if now - USER_AI_TIMES.get(("xp", key), 0) > 60:
        USER_AI_TIMES[("xp", key)] = now

        if add_xp(uid, 5):
            await msg.reply_text("⭐ تبریک! سطح جدید گرفتی.")


# ==========================================
# CAPTCHA CALLBACK
# ==========================================

async def captcha_callback(update, context):
    query = update.callback_query
    parts = query.data.split(":")

    if len(parts) != 3:
        await query.answer()
        return

    target_id = int(parts[1])
    selected = int(parts[2])
    cid = query.message.chat.id

    if query.from_user.id != target_id:
        await query.answer(
            "این آزمون برای کاربر دیگری است.",
            show_alert=True
        )
        return

    answer = CAPTCHA_PENDING.get((cid, target_id))

    if answer is None:
        await query.answer("این آزمون منقضی شده است.")
        return

    if selected == answer:
        CAPTCHA_PENDING.pop((cid, target_id), None)

        try:
            await context.bot.restrict_chat_member(
                cid,
                target_id,
                ChatPermissions.all_permissions()
            )
        except Exception:
            pass

        await query.edit_message_text(
            f"✅ {query.from_user.first_name} تأیید شد!"
        )
    else:
        await query.answer(
            "❌ جواب اشتباه است.",
            show_alert=True
        )


# ==========================================
# ERROR HANDLER
# ==========================================

async def error_handler(update, context):
    log.exception(
        "Unhandled error",
        exc_info=context.error
    )


# ==========================================
# MAIN
# ==========================================

def main():
    if not TOKEN:
        raise RuntimeError(
            "BOT_TOKEN تنظیم نشده است."
        )

    init_db()

    app = Application.builder().token(TOKEN).build()

    commands = {
        "start": start,
        "help": help_cmd,
        "me": profile,
        "balance": balance,
        "daily": daily,
        "top": top,
        "shop": shop,
        "buy": buy,
        "inventory": inventory_cmd,
        "pay": pay,
        "mission": mission,
        "pet": pet_cmd,
        "renamepet": rename_pet,
        "ai": ai_cmd,
        "ownerpanel": ownerpanel,
        "rich": rich,
        "addpoints": addpoints,
        "setpoints": setpoints,
        "removepoints": removepoints,
        "economy": economy,
        "warn": warn,
        "unwarn": unwarn,
        "mute": mute,
        "unmute": unmute,
        "ban": ban,
        "unban": unban,
        "kick": kick,
        "pin": pin,
        "admins": admins,
        "id": id_cmd,
        "report": report,
        "del": del_cmd,
        "purge": purge,
        "lock": lock,
        "unlock": unlock,
        "raid": raid,
        "trust": trust,
        "untrust": untrust,
        "allowdomain": allowdomain,
        "unallowdomain": unallowdomain,
        "panel": panel,
        "guardstatus": guard_status,
        "guardlog": guard_logs,
        "stats": stats,
        "setwelcome": setwelcome,
        "games": games_cmd,
        "challenge": challenge,
    }

    for name, handler in commands.items():
        app.add_handler(
            CommandHandler(name, handler)
        )

    app.add_handler(
        CallbackQueryHandler(
            captcha_callback,
            pattern=r"^cap:"
        )
    )

    app.add_handler(
        CallbackQueryHandler(callbacks)
    )

    app.add_handler(
        MessageHandler(
            filters.StatusUpdate.NEW_CHAT_MEMBERS,
            new_members
        )
    )

    app.add_handler(
        MessageHandler(
            filters.ALL & ~filters.StatusUpdate.ALL,
            message_handler
        )
    )

    app.add_error_handler(error_handler)

    log.info("CAT GUARD started successfully")

    app.run_polling(
        allowed_updates=Update.ALL_TYPES
    )


if __name__ == "__main__":
    main()
