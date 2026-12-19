
import os
import re
import time
import random
import sqlite3
import logging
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
# تنظیمات اصلی
# ==========================================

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

# ==========================================
# دیتابیس
# ==========================================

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

    # سازگاری با دیتابیس نسخه‌های قبلی
    columns = {
        row[1] for row in cur.execute("PRAGMA table_info(players)")
    }
    for name, definition in [
        ("xp", "INTEGER DEFAULT 0"),
        ("level", "INTEGER DEFAULT 1"),
        ("last_daily", "TEXT")
    ]:
        if name not in columns:
            cur.execute(f"ALTER TABLE players ADD COLUMN {name} {definition}")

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

def add_xp(user_id, amount):
    con = db()
    con.execute(
        "UPDATE players SET xp=xp+? WHERE user_id=?",
        (amount, user_id)
    )
    xp, level = con.execute(
        "SELECT xp,level FROM players WHERE user_id=?",
        (user_id,)
    ).fetchone()

    new_level = xp // 100 + 1
    con.execute(
        "UPDATE players SET level=? WHERE user_id=?",
        (new_level, user_id)
    )
    con.commit()
    con.close()
    return new_level > level

# ==========================================
# ابزارهای مدیریت
# ==========================================

async def is_admin(update, user_id=None):
    chat = update.effective_chat
    user_id = user_id or update.effective_user.id
    try:
        member = await update.get_bot().get_chat_member(chat.id, user_id)
        return member.status in ("administrator", "creator")
    except Exception:
        return False

async def admin_required(update):
    if update.effective_chat.type == ChatType.PRIVATE:
        await update.effective_message.reply_text("این دستور مخصوص گروه است.")
        return False
    if not await is_admin(update):
        await update.effective_message.reply_text("⛔ فقط مدیران اجازه دارند.")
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
# منوها و پنل
# ==========================================

def home_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("👤 پروفایل", callback_data="profile"),
            InlineKeyboardButton("🎁 جایزه روزانه", callback_data="daily")
        ],
        [
            InlineKeyboardButton("🏆 برترین‌ها", callback_data="top"),
            InlineKeyboardButton("🛒 فروشگاه", callback_data="shop")
        ],
        [
            InlineKeyboardButton("🎯 مأموریت‌ها", callback_data="mission"),
            InlineKeyboardButton("🛡 پنل نگهبان", callback_data="panel")
        ]
    ])

def back_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🏠 منوی اصلی", callback_data="home")]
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
        InlineKeyboardButton("🏠 منوی اصلی", callback_data="home")
    ])
    return InlineKeyboardMarkup(rows)

async def start(update, context):
    user = update.effective_user
    ensure_player(user)
    await update.message.reply_text(
        f"🐱 سلام {user.first_name}!\n\n"
        "به دنیای CAT POINT خوش اومدی!\n"
        "از منوی زیر امکانات رو انتخاب کن.",
        reply_markup=home_keyboard()
    )

async def help_cmd(update, context):
    await update.message.reply_text(
        "🐱 راهنمای CAT POINT\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "👤 /me پروفایل\n"
        "💰 /balance موجودی\n"
        "🎁 /daily جایزه روزانه\n"
        "🏆 /top برترین کاربران\n"
        "🛒 /shop فروشگاه\n"
        "🛍 /buy خرید آیتم\n"
        "🎯 /mission مأموریت\n\n"
        "🛡 مدیریت گروه:\n"
        "/panel پنل امنیتی\n"
        "/warn اخطار\n"
        "/unwarn حذف اخطار\n"
        "/mute محدودکردن\n"
        "/unmute رفع محدودیت\n"
        "/ban مسدودسازی\n"
        "/unban رفع مسدودیت\n"
        "/kick اخراج\n"
        "/del حذف پیام\n"
        "/purge حذف گروهی\n"
        "/pin سنجاق پیام\n"
        "/admins مدیران\n"
        "/id شناسه\n"
        "/report گزارش\n"
        "/lock قفل گروه\n"
        "/unlock بازکردن گروه\n"
        "/raid on/off ضدرید\n"
        "/trust اعتماد\n"
        "/untrust حذف اعتماد\n"
        "/allowdomain مجازکردن دامنه\n"
        "/unallowdomain حذف دامنه\n"
        "/setwelcome متن خوش‌آمدگویی\n"
        "/backup پشتیبان دیتابیس\n\n"
        "نسخه فارسی دستورها نیز پشتیبانی می‌شود."
    )

async def profile(update, context):
    user = update.effective_user
    ensure_player(user)
    points, xp, level = get_player(user.id)
    await update.message.reply_text(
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
    await update.message.reply_text(f"💰 موجودی شما: {points} امتیاز")

# ==========================================
# جایزه و رتبه‌بندی
# ==========================================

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
        f"🎉 جایزه روزانه دریافت شد!\n💰 +{reward} امتیاز"
    )

async def top(update, context):
    con = db()
    rows = con.execute("""
    SELECT first_name,points,level
    FROM players ORDER BY points DESC LIMIT 10
    """).fetchall()
    con.close()

    text = "🏆 برترین کاربران CAT POINT\n━━━━━━━━━━━━━━━━━━\n"
    for i, row in enumerate(rows, 1):
        text += f"\n{i}. {row[0]} | 💰 {row[1]} | سطح {row[2]}"
    await update.message.reply_text(text)

# ==========================================
# فروشگاه پیشرفته
# ==========================================

SHOP = {
    "badge": ("🏷 نشان ویژه", 200, "نشان کلکسیونی"),
    "vip": ("💎 عضویت VIP", 500, "آیتم ویژه"),
    "legend": ("👑 نشان لجند", 1000, "نشان افسانه‌ای"),
    "cat": ("🐱 گربه طلایی", 1500, "آیتم کلکسیونی"),
    "diamond": ("💠 الماس آبی", 2500, "آیتم کمیاب"),
    "crown": ("👑 تاج پادشاهی", 5000, "آیتم فوق‌العاده کمیاب")
}

def shop_text():
    text = "🛒 فروشگاه اختصاصی CAT POINT\n━━━━━━━━━━━━━━━━━━\n"
    for key, (name, price, description) in SHOP.items():
        text += (
            f"\n{name}\n"
            f"💰 قیمت: {price}\n"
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
        InlineKeyboardButton("🏠 منوی اصلی", callback_data="home")
    ])
    return InlineKeyboardMarkup(rows)

async def shop(update, context):
    await update.message.reply_text(
        shop_text(),
        reply_markup=shop_keyboard()
    )

async def buy(update, context):
    if not context.args:
        await update.message.reply_text("مثال: /buy badge")
        return

    item = context.args[0].lower()
    if item not in SHOP:
        await update.message.reply_text("❌ این محصول وجود نداره.")
        return

    user = update.effective_user
    ensure_player(user)
    name, price, _ = SHOP[item]

    con = db()
    con.execute("BEGIN IMMEDIATE")

    exists = con.execute(
        "SELECT 1 FROM inventory WHERE user_id=? AND item=?",
        (user.id, item)
    ).fetchone()

    points = con.execute(
        "SELECT points FROM players WHERE user_id=?",
        (user.id,)
    ).fetchone()[0]

    if exists:
        con.rollback()
        con.close()
        await update.message.reply_text("این آیتم رو قبلاً خریدی.")
        return

    if points < price:
        con.rollback()
        con.close()
        await update.message.reply_text("💸 امتیازت کافی نیست.")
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

    await update.message.reply_text(
        f"🎉 خرید موفق!\n{name}\n💰 هزینه: {price}\n"
        f"💎 موجودی جدید: {points-price}"
    )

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
    await update.message.reply_text(text)

# ==========================================
# انتقال امتیاز
# ==========================================

async def pay(update, context):
    target = await get_target(update)
    if update.message.reply_to_message:
        amount_text = context.args[0] if context.args else ""
    else:
        amount_text = context.args[1] if len(context.args) > 1 else ""

    if not target or not amount_text.isdigit():
        await update.message.reply_text(
            "روش استفاده:\n/pay آیدی مقدار\nیا روی پیام ریپلای کن و /pay مقدار بزن."
        )
        return

    amount = int(amount_text)
    sender = update.effective_user

    if amount <= 0 or sender.id == target.id:
        await update.message.reply_text("مقدار یا مقصد نامعتبره.")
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
        await update.message.reply_text("موجودی کافی نیست.")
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

    await update.message.reply_text(
        f"✅ {amount} امتیاز به {target.first_name} منتقل شد."
    )

# ==========================================
# مأموریت روزانه
# ==========================================

async def mission(update, context):
    user = update.effective_user
    ensure_player(user)
    today = datetime.now(timezone.utc).date().isoformat()

    con = db()
    row = con.execute(
        "SELECT messages,claimed FROM missions WHERE user_id=? AND day=?",
        (user.id, today)
    ).fetchone()

    count, claimed = row if row else (0, 0)

    if count >= 20 and not claimed:
        con.execute(
            "UPDATE missions SET claimed=1 WHERE user_id=? AND day=?",
            (user.id, today)
        )
        con.execute(
            "UPDATE players SET points=points+100 WHERE user_id=?",
            (user.id,)
        )
        con.commit()
        claimed = 1

    con.close()

    await update.message.reply_text(
        "🎯 مأموریت روزانه\n━━━━━━━━━━━━━━━━━━\n"
        f"💬 پیام‌ها: {count}/20\n"
        "🎁 جایزه: ۱۰۰ امتیاز\n"
        + ("✅ جایزه دریافت شد." if claimed else "برای تکمیل، در گروه فعالیت کن.")
    )

# ==========================================
# مدیریت کاربران
# ==========================================

async def warn(update, context):
    if not await admin_required(update):
        return
    target = await get_target(update)
    if not target or await is_admin(update, target.id):
        await update.message.reply_text("کاربر معتبر نیست یا مدیر گروه است.")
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

    log_event(update.effective_chat.id, f"اخطار برای {target.id}: {count}")

    if count >= 3:
        try:
            await update.get_bot().restrict_chat_member(
                update.effective_chat.id,
                target.id,
                ChatPermissions(can_send_messages=False)
            )
            await update.message.reply_text("🔇 سه اخطار؛ کاربر محدود شد.")
        except Exception:
            await update.message.reply_text("اخطار ثبت شد؛ محدودسازی ناموفق بود.")
    else:
        await update.message.reply_text(
            f"⚠️ اخطار {count}/3 برای {target.first_name} ثبت شد."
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
        await update.message.reply_text(f"🔇 کاربر {minutes} دقیقه محدود شد.")
    except Exception:
        await update.message.reply_text("عملیات ناموفق بود.")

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
        await update.message.reply_text("🔊 محدودیت برداشته شد.")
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
        await update.get_bot().ban_chat_member(update.effective_chat.id, target.id)
        await update.message.reply_text("🚫 کاربر مسدود شد.")
    except Exception:
        await update.message.reply_text("عملیات ناموفق بود.")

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
        await update.get_bot().ban_chat_member(update.effective_chat.id, target.id)
        await update.get_bot().unban_chat_member(update.effective_chat.id, target.id)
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
    text = "👮 مدیران گروه\n━━━━━━━━━━━━━━━━━━\n"
    for member in members:
        text += f"\n• {member.user.first_name} | {member.user.id}"
    await update.message.reply_text(text)

async def id_cmd(update, context):
    target = (
        update.message.reply_to_message.from_user
        if update.message.reply_to_message else update.effective_user
    )
    await update.message.reply_text(
        f"👤 شناسه کاربر: {target.id}\n💬 شناسه گروه: {update.effective_chat.id}"
    )

async def report(update, context):
    if not update.message.reply_to_message:
        await update.message.reply_text("برای گزارش روی پیام موردنظر ریپلای کن.")
        return
    target = update.message.reply_to_message.from_user
    log_event(
        update.effective_chat.id,
        f"گزارش از {update.effective_user.id} درباره {target.id}"
    )
    await update.message.reply_text(
        f"🚨 گزارش ثبت شد.\nکاربر گزارش‌شده: {target.first_name}\nشناسه: {target.id}"
    )

# ==========================================
# حذف پیام
# ==========================================

async def del_cmd(update, context):
    if not await admin_required(update):
        return
    if not await bot_can(update, "can_delete_messages"):
        await update.message.reply_text("ربات اجازه حذف پیام‌ها رو نداره.")
        return

    chat_id = update.effective_chat.id
    if update.message.reply_to_message:
        ids = [
            update.message.reply_to_message.message_id,
            update.message.message_id
        ]
    else:
        if not context.args or not context.args[0].isdigit():
            await update.message.reply_text("مثال: /del 10")
            return
        amount = max(1, min(int(context.args[0]), 100))
        ids = list(RECENT_MESSAGES[chat_id])[-amount:]
        ids.append(update.message.message_id)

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
    await del_cmd(update, context)

# ==========================================
# قفل، ضدرید و کاربران مطمئن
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
        await update.message.reply_text("قفل گروه ناموفق بود.")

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
        await update.message.reply_text("بازکردن گروه ناموفق بود.")

async def raid(update, context):
    if not await admin_required(update):
        return
    chat_id = update.effective_chat.id
    mode = context.args[0].lower() if context.args else "on"
    if mode in ("on", "روشن", "فعال"):
        RAID_MODE.add(chat_id)
        await update.message.reply_text("🚨 حالت ضدرید فعال شد.")
    else:
        RAID_MODE.discard(chat_id)
        await update.message.reply_text("✅ حالت ضدرید خاموش شد.")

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
# دامنه‌های مجاز
# ==========================================

def clean_domain(value):
    value = value.lower().strip()
    value = re.sub(r"^https?://", "", value)
    value = value.split("/")[0].split(":")[0]
    return value.removeprefix("www.")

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
        await update.message.reply_text("مثال: /allowdomain example.ir")
        return
    domain = clean_domain(context.args[0])
    if not re.fullmatch(r"[a-z0-9.-]+", domain):
        await update.message.reply_text("دامنه معتبر نیست.")
        return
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
        await update.message.reply_text("مثال: /unallowdomain example.ir")
        return
    domain = clean_domain(context.args[0])
    con = db()
    con.execute(
        "DELETE FROM allowed_domains WHERE chat_id=? AND domain=?",
        (update.effective_chat.id, domain)
    )
    con.commit()
    con.close()
    await update.message.reply_text("دامنه از لیست مجاز حذف شد.")

# ==========================================
# پنل امنیتی
# ==========================================

async def panel(update, context):
    if not await admin_required(update):
        return
    await update.message.reply_text(
        "🛡 پنل امنیتی CAT GUARD\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "برای روشن یا خاموش‌کردن هر قابلیت بزن:",
        reply_markup=panel_keyboard(update.effective_chat.id)
    )

async def guard_status(update, context):
    chat_id = update.effective_chat.id
    text = "🛡 وضعیت امنیت گروه\n━━━━━━━━━━━━━━━━━━\n"
    for key, title in SETTINGS.items():
        status = "🟢 روشن" if setting(chat_id, key) else "🔴 خاموش"
        text += f"\n{title}: {status}"
    await update.message.reply_text(text)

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
    text += "\n".join("• " + row[0] for row in rows) or "گزارشی وجود ندارد."
    await update.message.reply_text(text[:4000])

async def stats(update, context):
    con = db()
    count = con.execute("SELECT COUNT(*) FROM players").fetchone()[0]
    points = con.execute("SELECT SUM(points) FROM players").fetchone()[0] or 0
    con.close()
    await update.message.reply_text(
        f"📊 آمار CAT POINT\n\n👥 کاربران: {count}\n💰 مجموع امتیاز: {points}"
    )

# ==========================================
# خوش‌آمدگویی فارسی
# ==========================================

async def setwelcome(update, context):
    if not await admin_required(update):
        return
    if not context.args:
        await update.message.reply_text(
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
    await update.message.reply_text("✅ متن خوش‌آمدگویی ذخیره شد.")

async def new_members(update, context):
    chat = update.effective_chat

    if setting(chat.id, "welcome"):
        con = db()
        row = con.execute(
            "SELECT welcome_text FROM group_config WHERE chat_id=?",
            (chat.id,)
        ).fetchone()
        con.close()
        template = row[0] if row and row[0] else "🐱 به گروه خوش اومدی {name}!"
        for user in update.message.new_chat_members:
            if not user.is_bot:
                ensure_player(user)
                await update.message.reply_text(
                    template.replace("{name}", user.first_name)
                )

    if setting(chat.id, "captcha"):
        for user in update.message.new_chat_members:
            if user.is_bot:
                continue
            a, b = random.randint(1, 9), random.randint(1, 9)
            answer = a + b
            CAPTCHA_PENDING[(chat.id, user.id)] = answer
            try:
                await context.bot.restrict_chat_member(
                    chat.id, user.id,
                    ChatPermissions(can_send_messages=False)
                )
            except Exception:
                pass

            keyboard = InlineKeyboardMarkup([[
                InlineKeyboardButton(
                    f"🔢 جواب {answer}",
                    callback_data=f"captcha:{user.id}:{answer}"
                )
            ]])
            await context.bot.send_message(
                chat.id,
                f"🔐 {user.first_name} برای ورود، جواب جمع رو انتخاب کن.",
                reply_markup=keyboard
            )

# ==========================================
# دکمه‌ها؛ ویرایش همان پیام
# ==========================================

async def callbacks(update, context):
    query = update.callback_query
    data = query.data
    user = query.from_user
    chat = query.message.chat

    await query.answer()

    async def show(text, keyboard=None):
        try:
            await query.edit_message_text(text, reply_markup=keyboard)
        except Exception:
            pass

    if data == "home":
        await show(
            "🐱 CAT POINT\n━━━━━━━━━━━━━━━━━━\n"
            "به پنل اصلی خوش اومدی!\nیکی از بخش‌ها رو انتخاب کن:",
            home_keyboard()
        )

    elif data == "profile":
        ensure_player(user)
        points, xp, level = get_player(user.id)
        await show(
            f"👤 پروفایل {user.first_name}\n━━━━━━━━━━━━━━━━━━\n"
            f"💰 امتیاز: {points}\n⭐ تجربه: {xp}\n"
            f"🏅 سطح: {level}\n🆔 شناسه: {user.id}",
            back_keyboard()
        )

    elif data == "daily":
        ensure_player(user)
        today = datetime.now(timezone.utc).date().isoformat()
        con = db()
        row = con.execute(
            "SELECT last_daily FROM players WHERE user_id=?",
            (user.id,)
        ).fetchone()

        if row and row[0] == today:
            con.close()
            await show("⏳ جایزه امروزت رو قبلاً گرفتی.", back_keyboard())
            return

        reward = random.randint(50, 200)
        con.execute(
            "UPDATE players SET points=points+?,last_daily=? WHERE user_id=?",
            (reward, today, user.id)
        )
        con.commit()
        con.close()
        await show(
            f"🎉 جایزه روزانه دریافت شد!\n\n💰 +{reward} امتیاز",
            back_keyboard()
        )

    elif data == "top":
        con = db()
        rows = con.execute(
            "SELECT first_name,points,level FROM players ORDER BY points DESC LIMIT 10"
        ).fetchall()
        con.close()
        text = "🏆 برترین کاربران\n━━━━━━━━━━━━━━━━━━\n"
        for i, row in enumerate(rows, 1):
            text += f"\n{i}. {row[0]} | 💰 {row[1]} | سطح {row[2]}"
        await show(text, back_keyboard())

    elif data == "shop":
        await show(shop_text(), shop_keyboard())

    elif data.startswith("buy:"):
        item = data.split(":", 1)[1]
        if item not in SHOP:
            await query.answer("محصول پیدا نشد.", show_alert=True)
            return

        ensure_player(user)
        name, price, _ = SHOP[item]
        con = db()
        con.execute("BEGIN IMMEDIATE")

        exists = con.execute(
            "SELECT 1 FROM inventory WHERE user_id=? AND item=?",
            (user.id, item)
        ).fetchone()
        points = con.execute(
            "SELECT points FROM players WHERE user_id=?",
            (user.id,)
        ).fetchone()[0]

        if exists:
            con.rollback()
            con.close()
            await query.answer("این آیتم رو قبلاً خریدی!", show_alert=True)
            return

        if points < price:
            con.rollback()
            con.close()
            await query.answer("امتیازت کافی نیست!", show_alert=True)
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

        await show(
            f"🎉 خرید موفق!\n━━━━━━━━━━━━━━━━━━\n"
            f"🎁 {name}\n💰 هزینه: {price}\n"
            f"💎 موجودی جدید: {points-price}",
            InlineKeyboardMarkup([
                [InlineKeyboardButton("🛒 فروشگاه", callback_data="shop")],
                [InlineKeyboardButton("🏠 منوی اصلی", callback_data="home")]
            ])
        )

    elif data == "mission":
        today = datetime.now(timezone.utc).date().isoformat()
        con = db()
        row = con.execute(
            "SELECT messages,claimed FROM missions WHERE user_id=? AND day=?",
            (user.id, today)
        ).fetchone()
        con.close()
        count, claimed = row if row else (0, 0)
        await show(
            "🎯 مأموریت روزانه\n━━━━━━━━━━━━━━━━━━\n"
            f"💬 پیام‌ها: {count}/20\n🎁 جایزه: ۱۰۰ امتیاز\n\n"
            + ("✅ جایزه دریافت شده!" if claimed else "برای تکمیل در گروه فعالیت کن."),
            back_keyboard()
        )

    elif data == "panel":
        member = await context.bot.get_chat_member(chat.id, user.id)
        if member.status not in ("administrator", "creator"):
            await query.answer("فقط مدیران می‌تونن وارد پنل بشن!", show_alert=True)
            return
        await show("🛡 پنل امنیتی CAT GUARD\n━━━━━━━━━━━━━━━━━━", panel_keyboard(chat.id))

    elif data.startswith("toggle:"):
        member = await context.bot.get_chat_member(chat.id, user.id)
        if member.status not in ("administrator", "creator"):
            await query.answer("فقط مدیران!", show_alert=True)
            return

        key = data.split(":", 1)[1]
        if key not in SETTINGS:
            return

        set_setting(chat.id, key, 0 if setting(chat.id, key) else 1)
        await show("🛡 پنل امنیتی CAT GUARD\n━━━━━━━━━━━━━━━━━━", panel_keyboard(chat.id))

    elif data.startswith("captcha:"):
        _, uid, answer = data.split(":")
        if user.id != int(uid):
            await query.answer("این کپچا برای شما نیست.", show_alert=True)
            return

        expected = CAPTCHA_PENDING.get((chat.id, user.id))
        if expected is not None and int(answer) == expected:
            CAPTCHA_PENDING.pop((chat.id, user.id), None)
            await context.bot.restrict_chat_member(
                chat.id, user.id, ChatPermissions.all_permissions()
            )
            await show("✅ ورود تأیید شد. خوش اومدی!")
        else:
            await query.answer("پاسخ درست نیست.", show_alert=True)

# ==========================================
# نگهبان پیام‌ها
# ==========================================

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
        "ي": "ی", "ك": "ک",
        "۰": "0", "۱": "1", "۲": "2",
        "۳": "3", "۴": "4", "۵": "5",
        "۶": "6", "۷": "7", "۸": "8", "۹": "9",
        "‌": " ", "ـ": ""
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

    # اسلومود برنامه‌ای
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

    # تجربه و سطح
    if now - XP_COOLDOWN.get(key, 0) > 60:
        XP_COOLDOWN[key] = now
        level_up = add_xp(user.id, random.randint(3, 8))
        if level_up:
            await message.reply_text("🎉 تبریک! سطح جدید گرفتی!")

    # مأموریت روزانه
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
        await message.reply_text("🎯 مأموریت کامل شد! ۱۰۰ امتیاز گرفتی.")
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
                    chat.id, user.id,
                    ChatPermissions(can_send_messages=False),
                    until_date=int(time.time()) + 60
                )
                log_event(chat.id, f"ضداسپم: {user.id}")
            except Exception:
                pass
            return

    # ضدلینک، با دامنه‌های مجاز
    if setting(chat.id, "antilink"):
        links = URL_PATTERN.findall(text)
        if any(not domain_allowed(chat.id, link) for link in links):
            try:
                await message.delete()
                log_event(chat.id, f"حذف لینک از {user.id}")
            except Exception:
                pass
            return

    # فیلتر کلمات نامناسب
    if setting(chat.id, "badwords"):
        if any(normalize_text(word) in normalized for word in BAD_WORDS):
            try:
                await message.delete()
                log_event(chat.id, f"فیلتر کلمات: {user.id}")
            except Exception:
                pass
            return

    # ضدتبلیغات: تعداد زیاد لینک
    if setting(chat.id, "antiad") and len(URL_PATTERN.findall(text)) >= 3:
        try:
            await message.delete()
            log_event(chat.id, f"ضدتبلیغات: {user.id}")
        except Exception:
            pass
        return

    # ضد فوروارد
    if setting(chat.id, "antiforward") and message.forward_origin:
        try:
            await message.delete()
        except Exception:
            pass

# ==========================================
# اسلومود و بکاپ
# ==========================================

async def slowmode(update, context):
    if not await admin_required(update):
        return
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("مثال: /slowmode 10\nخاموش: /slowmode 0")
        return
    seconds = max(0, min(int(context.args[0]), 3600))
    SLOWMODE_CACHE[update.effective_chat.id] = seconds
    await update.message.reply_text(f"🐢 اسلومود روی {seconds} ثانیه تنظیم شد.")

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
        await update.message.reply_text("ساخت پشتیبان ناموفق بود.")

# ==========================================
# ثبت دستورهای فارسی و انگلیسی
# ==========================================

async def error_handler(update, context):
    log.exception("Bot error: %s", context.error)

def main():
    if not TOKEN:
        raise RuntimeError("متغیر BOT_TOKEN تنظیم نشده است.")

    init_db()
    app = Application.builder().token(TOKEN).build()

    commands = {
        "start": start, "شروع": start,
        "help": help_cmd, "راهنما": help_cmd,
        "me": profile, "پروفایل": profile,
        "balance": balance, "موجودی": balance,
        "daily": daily, "روزانه": daily,
        "top": top, "برترین": top,
        "pay": pay, "انتقال": pay,
        "shop": shop, "فروشگاه": shop,
        "buy": buy, "خرید": buy,
        "inventory": inventory, "کلکسیون": inventory,
        "mission": mission, "ماموریت": mission,
        "panel": panel, "پنل": panel,
        "stats": stats, "آمار": stats,
        "guardstatus": guard_status, "وضعیت": guard_status,
        "guardlog": guard_logs, "گزارشات": guard_logs,
        "warn": warn, "اخطار": warn,
        "unwarn": unwarn, "حذف_اخطار": unwarn,
        "mute": mute, "سکوت": mute,
        "unmute": unmute, "آزاد": unmute,
        "ban": ban, "مسدود": ban,
        "unban": unban, "رفع_مسدود": unban,
        "kick": kick, "اخراج": kick,
        "del": del_cmd, "حذف": del_cmd,
        "purge": purge, "پاکسازی": purge,
        "pin": pin, "سنجاق": pin,
        "admins": admins, "مدیران": admins,
        "id": id_cmd, "آیدی": id_cmd,
        "report": report, "گزارش": report,
        "lock": lock, "قفل": lock,
        "unlock": unlock, "بازکردن": unlock,
        "raid": raid, "ضدرید": raid,
        "trust": trust, "اعتماد": trust,
        "untrust": untrust, "بی_اعتماد": untrust,
        "allowdomain": allowdomain, "دامنه_مجاز": allowdomain,
        "unallowdomain": unallowdomain, "حذف_دامنه": unallowdomain,
        "setwelcome": setwelcome, "خوشامد": setwelcome,
        "backup": backup, "پشتیبان": backup,
        "slowmode": slowmode, "اسلومود": slowmode
    }

    for name, handler in commands.items():
        app.add_handler(CommandHandler(name, handler), group=0)

    app.add_handler(CallbackQueryHandler(callbacks), group=0)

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

    log.info("CAT POINT + CAT GUARD started")
    app.run_polling(drop_pending_updates=True)

if __name__ == "__main__":
    main()
