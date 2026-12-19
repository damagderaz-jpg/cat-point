import os
import re
import time
import random
import sqlite3
import logging
import html
from datetime import datetime, date
from collections import defaultdict, deque

import httpx
from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup,
    ChatPermissions
)
from telegram.constants import ChatType
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, ContextTypes, filters
)

# =========================================================
# CAT BOT ULTIMATE | CONFIG
# =========================================================

TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "0"))
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
DB_PATH = os.getenv("DB_PATH", "catbot.db")

AI_DAILY_LIMIT = int(os.getenv("AI_DAILY_LIMIT", "30"))
START_BALANCE = 100
DAILY_REWARD = 100
WARN_LIMIT = 3

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO
)
log = logging.getLogger("CATBOT")

flood_data = defaultdict(lambda: deque(maxlen=20))

# =========================================================
# DATABASE
# =========================================================

db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.row_factory = sqlite3.Row
db.execute("PRAGMA journal_mode=WAL")
db.execute("PRAGMA foreign_keys=ON")

def init_db():
    db.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY,
        username TEXT DEFAULT '',
        first_name TEXT DEFAULT '',
        balance INTEGER DEFAULT 100,
        xp INTEGER DEFAULT 0,
        level INTEGER DEFAULT 1,
        last_daily TEXT DEFAULT '',
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS settings (
        chat_id INTEGER PRIMARY KEY,
        antilink INTEGER DEFAULT 0,
        antiflood INTEGER DEFAULT 1,
        welcome INTEGER DEFAULT 1,
        ai_enabled INTEGER DEFAULT 1
    );

    CREATE TABLE IF NOT EXISTS warnings (
        chat_id INTEGER,
        user_id INTEGER,
        reason TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS ai_memory (
        user_id INTEGER,
        role TEXT,
        content TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS ai_usage (
        user_id INTEGER,
        day TEXT,
        amount INTEGER DEFAULT 0,
        PRIMARY KEY(user_id, day)
    );

    CREATE TABLE IF NOT EXISTS shop (
        item_id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT,
        price INTEGER,
        description TEXT
    );

    CREATE TABLE IF NOT EXISTS inventory (
        user_id INTEGER,
        item_id INTEGER,
        amount INTEGER DEFAULT 1
    );

    CREATE TABLE IF NOT EXISTS transfers (
        sender INTEGER,
        receiver INTEGER,
        amount INTEGER,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS stats (
        key TEXT PRIMARY KEY,
        value INTEGER DEFAULT 0
    );
    """)
    db.commit()

    count = db.execute("SELECT COUNT(*) FROM shop").fetchone()[0]
    if count == 0:
        items = [
            ("نشان گربه", 250, "یک نشان ویژه در کلکسیون تو"),
            ("جعبه شانسی", 500, "یک جایزه تصادفی"),
            ("تاج سلطنتی", 1000, "آیتم ویژه فروشگاه"),
            ("قلب طلایی", 750, "یک آیتم کمیاب")
        ]
        db.executemany(
            "INSERT INTO shop(name,price,description) VALUES(?,?,?)",
            items
        )
        db.commit()

def ensure_user(user):
    if not user:
        return
    db.execute("""
        INSERT INTO users(user_id, username, first_name)
        VALUES(?,?,?)
        ON CONFLICT(user_id) DO UPDATE SET
        username=excluded.username,
        first_name=excluded.first_name
    """, (user.id, user.username or "", user.first_name or ""))
    db.commit()

def get_user(user_id):
    return db.execute(
        "SELECT * FROM users WHERE user_id=?", (user_id,)
    ).fetchone()

def add_balance(user_id, amount):
    db.execute(
        "UPDATE users SET balance=balance+? WHERE user_id=?",
        (amount, user_id)
    )
    db.commit()

def add_xp(user_id, amount):
    ensure_user_id(user_id)
    db.execute(
        "UPDATE users SET xp=xp+? WHERE user_id=?",
        (amount, user_id)
    )
    row = get_user(user_id)
    if row:
        new_level = 1 + row["xp"] // 100
        db.execute(
            "UPDATE users SET level=? WHERE user_id=?",
            (new_level, user_id)
        )
    db.commit()

def ensure_user_id(user_id):
    db.execute(
        "INSERT OR IGNORE INTO users(user_id) VALUES(?)",
        (user_id,)
    )
    db.commit()

def get_settings(chat_id):
    db.execute(
        "INSERT OR IGNORE INTO settings(chat_id) VALUES(?)",
        (chat_id,)
    )
    db.commit()
    return db.execute(
        "SELECT * FROM settings WHERE chat_id=?", (chat_id,)
    ).fetchone()

def set_setting(chat_id, name, value):
    if name not in ("antilink", "antiflood", "welcome", "ai_enabled"):
        return
    get_settings(chat_id)
    db.execute(
        f"UPDATE settings SET {name}=? WHERE chat_id=?",
        (int(value), chat_id)
    )
    db.commit()

def is_owner(user_id):
    return OWNER_ID != 0 and user_id == OWNER_ID

async def is_admin(update, context):
    user = update.effective_user
    chat = update.effective_chat
    if not user or not chat:
        return False
    if is_owner(user.id):
        return True
    if chat.type == ChatType.PRIVATE:
        return False
    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
        return member.status in ("administrator", "creator")
    except Exception:
        return False

def mention(user):
    name = html.escape(user.first_name or "کاربر")
    return f'<a href="tg://user?id={user.id}">{name}</a>'

# =========================================================
# MENUS
# =========================================================

def main_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🤖 هوش مصنوعی", callback_data="ai_info"),
            InlineKeyboardButton("👤 پروفایل", callback_data="profile")
        ],
        [
            InlineKeyboardButton("💰 CAT POINT", callback_data="economy"),
            InlineKeyboardButton("🎮 بازی‌ها", callback_data="games")
        ],
        [
            InlineKeyboardButton("🛒 فروشگاه", callback_data="shop"),
            InlineKeyboardButton("🏆 برترین‌ها", callback_data="top")
        ],
        [
            InlineKeyboardButton("🛡 پنل مدیریت", callback_data="panel")
        ],
        [
            InlineKeyboardButton("ℹ️ راهنما", callback_data="help")
        ]
    ])

def admin_keyboard(settings):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                f"🔗 ضدلینک: {'روشن' if settings['antilink'] else 'خاموش'}",
                callback_data="toggle_antilink"
            )
        ],
        [
            InlineKeyboardButton(
                f"🌊 ضداسپم: {'روشن' if settings['antiflood'] else 'خاموش'}",
                callback_data="toggle_antiflood"
            )
        ],
        [
            InlineKeyboardButton(
                f"👋 خوشامد: {'روشن' if settings['welcome'] else 'خاموش'}",
                callback_data="toggle_welcome"
            )
        ],
        [
            InlineKeyboardButton(
                f"🤖 هوش مصنوعی: {'روشن' if settings['ai_enabled'] else 'خاموش'}",
                callback_data="toggle_ai"
            )
        ],
        [InlineKeyboardButton("🔄 بروزرسانی", callback_data="panel")]
    ])

# =========================================================
# BASIC COMMANDS
# =========================================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    ensure_user(user)
    await update.message.reply_text(
        f"🐱 سلام {html.escape(user.first_name)}!\n\n"
        "به CAT BOT ULTIMATE خوش اومدی.\n"
        "یک ربات چندمنظوره با هوش مصنوعی، اقتصاد و مدیریت گروه.\n\n"
        "از دکمه‌های زیر استفاده کن:",
        reply_markup=main_keyboard(),
        parse_mode="HTML"
    )

async def menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🐾 منوی اصلی CAT BOT",
        reply_markup=main_keyboard()
    )

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = """
🐱 **CAT BOT ULTIMATE | راهنما**

**عمومی**
/start - شروع
/menu - منوی اصلی
/help - راهنما
/id - نمایش شناسه
/profile - پروفایل
/balance - موجودی
/daily - جایزه روزانه
/pay آیدی مبلغ - انتقال سکه
/top - رتبه‌بندی
/shop - فروشگاه
/buy شماره - خرید آیتم
/inventory - کوله‌پشتی

**بازی**
/dice - تاس
/rps - سنگ کاغذ قیچی

**هوش مصنوعی**
/ai متن - گفتگو با هوش مصنوعی
/resetai - پاک کردن حافظه گفتگو

**مدیریت گروه**
/panel - پنل مدیریت
/warn - اخطار به کاربر ریپلای‌شده
/warnings - تعداد اخطارها
/clearwarn - پاک کردن اخطارها
/mute دقیقه - سکوت کاربر ریپلای‌شده
/unmute - رفع سکوت
/kick - اخراج کاربر
/ban - مسدود کردن کاربر
/unban آیدی - رفع مسدودی

**تنظیمات گروه**
/antilink on یا off
/antiflood on یا off
/welcome on یا off

**مالک**
/stats - آمار ربات
/broadcast متن - پیام همگانی
"""
    await update.message.reply_text(text, parse_mode="Markdown")

async def show_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    chat = update.effective_chat
    await update.message.reply_text(
        f"👤 User ID: `{user.id}`\n💬 Chat ID: `{chat.id}`",
        parse_mode="Markdown"
    )

# =========================================================
# PROFILE AND ECONOMY
# =========================================================

async def profile(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    ensure_user(user)
    row = get_user(user.id)
    text = (
        f"🐱 پروفایل {html.escape(user.first_name)}\n\n"
        f"🆔 شناسه: <code>{user.id}</code>\n"
        f"💰 موجودی: {row['balance']} CAT\n"
        f"⭐ تجربه: {row['xp']} XP\n"
        f"🏅 سطح: {row['level']}"
    )
    await update.message.reply_text(text, parse_mode="HTML")

async def balance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    ensure_user(update.effective_user)
    row = get_user(update.effective_user.id)
    await update.message.reply_text(
        f"💰 موجودی تو: {row['balance']} CAT POINT"
    )

async def daily(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    ensure_user(user)
    today = date.today().isoformat()
    row = get_user(user.id)

    if row["last_daily"] == today:
        await update.message.reply_text("⏳ جایزه امروزت رو قبلاً گرفتی.")
        return

    db.execute(
        "UPDATE users SET balance=balance+?, last_daily=? WHERE user_id=?",
        (DAILY_REWARD, today, user.id)
    )
    db.commit()
    await update.message.reply_text(
        f"🎁 جایزه روزانه دریافت شد!\n💰 +{DAILY_REWARD} CAT POINT"
    )

async def pay(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if len(context.args) != 2:
        await update.message.reply_text(
            "روش استفاده:\n/pay آیدی مبلغ"
        )
        return
    try:
        receiver = int(context.args[0])
        amount = int(context.args[1])
    except ValueError:
        await update.message.reply_text("❌ آیدی و مبلغ باید عدد باشند.")
        return

    sender = update.effective_user.id
    if receiver == sender or amount <= 0:
        await update.message.reply_text("❌ اطلاعات انتقال معتبر نیست.")
        return

    ensure_user_id(sender)
    ensure_user_id(receiver)

    db.execute("BEGIN IMMEDIATE")
    try:
        row = get_user(sender)
        if not row or row["balance"] < amount:
            db.rollback()
            await update.message.reply_text("❌ موجودی کافی نیست.")
            return

        db.execute(
            "UPDATE users SET balance=balance-? WHERE user_id=?",
            (amount, sender)
        )
        db.execute(
            "UPDATE users SET balance=balance+? WHERE user_id=?",
            (amount, receiver)
        )
        db.execute(
            "INSERT INTO transfers(sender,receiver,amount) VALUES(?,?,?)",
            (sender, receiver, amount)
        )
        db.commit()
    except Exception:
        db.rollback()
        raise

    await update.message.reply_text(
        f"✅ انتقال انجام شد.\n💸 مبلغ: {amount} CAT\n👤 مقصد: {receiver}"
    )

async def top(update: Update, context: ContextTypes.DEFAULT_TYPE):
    rows = db.execute(
        "SELECT first_name, username, balance FROM users "
        "ORDER BY balance DESC LIMIT 10"
    ).fetchall()

    if not rows:
        await update.message.reply_text("هنوز اطلاعاتی وجود ندارد.")
        return

    lines = ["🏆 برترین کاربران CAT POINT\n"]
    for i, row in enumerate(rows, 1):
        name = row["first_name"] or row["username"] or "کاربر"
        lines.append(f"{i}. {name} — {row['balance']} CAT")
    await update.message.reply_text("\n".join(lines))

async def shop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    rows = db.execute("SELECT * FROM shop ORDER BY item_id").fetchall()
    lines = ["🛒 فروشگاه CAT\n"]
    for item in rows:
        lines.append(
            f"{item['item_id']}. {item['name']} — "
            f"{item['price']} CAT\n{item['description']}"
        )
    lines.append("\nبرای خرید: /buy شماره")
    await update.message.reply_text("\n\n".join(lines))

async def buy(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if len(context.args) != 1 or not context.args[0].isdigit():
        await update.message.reply_text("روش استفاده: /buy شماره")
        return

    item_id = int(context.args[0])
    user_id = update.effective_user.id
    ensure_user_id(user_id)

    item = db.execute(
        "SELECT * FROM shop WHERE item_id=?", (item_id,)
    ).fetchone()
    if not item:
        await update.message.reply_text("❌ این آیتم وجود ندارد.")
        return

    db.execute("BEGIN IMMEDIATE")
    row = get_user(user_id)
    if row["balance"] < item["price"]:
        db.rollback()
        await update.message.reply_text("❌ سکه کافی نداری.")
        return

    db.execute(
        "UPDATE users SET balance=balance-? WHERE user_id=?",
        (item["price"], user_id)
    )
    db.execute("""
        INSERT INTO inventory(user_id,item_id,amount) VALUES(?,?,1)
        ON CONFLICT(user_id,item_id)
        DO UPDATE SET amount=amount+1
    """, (user_id, item_id))
    db.commit()

    await update.message.reply_text(
        f"✅ خرید انجام شد: {item['name']}"
    )

async def inventory(update: Update, context: ContextTypes.DEFAULT_TYPE):
    rows = db.execute("""
        SELECT shop.name, inventory.amount
        FROM inventory JOIN shop ON shop.item_id=inventory.item_id
        WHERE inventory.user_id=?
    """, (update.effective_user.id,)).fetchall()

    if not rows:
        await update.message.reply_text("🎒 کوله‌پشتی تو خالیه.")
        return

    lines = ["🎒 کوله‌پشتی:\n"]
    for row in rows:
        lines.append(f"• {row['name']} × {row['amount']}")
    await update.message.reply_text("\n".join(lines))

# =========================================================
# GAMES
# =========================================================

async def dice(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    ensure_user(user)
    value = random.randint(1, 6)
    reward = value * 10
    add_balance(user.id, reward)
    add_xp(user.id, 5)
    await update.message.reply_text(
        f"🎲 عدد تاس: {value}\n"
        f"💰 جایزه: {reward} CAT\n⭐ +5 XP"
    )

async def rps(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(
            "روش استفاده:\n/rps سنگ\n/rps کاغذ\n/rps قیچی"
        )
        return

    choices = ["سنگ", "کاغذ", "قیچی"]
    user_choice = context.args[0]
    if user_choice not in choices:
        await update.message.reply_text("❌ یکی از سنگ، کاغذ یا قیچی را بزن.")
        return

    bot_choice = random.choice(choices)
    if user_choice == bot_choice:
        result = "🤝 مساوی شد!"
        reward = 10
    elif (
        (user_choice == "سنگ" and bot_choice == "قیچی") or
        (user_choice == "کاغذ" and bot_choice == "سنگ") or
        (user_choice == "قیچی" and bot_choice == "کاغذ")
    ):
        result = "🎉 برنده شدی!"
        reward = 30
    else:
        result = "😺 این بار من بردم!"
        reward = 0

    add_balance(update.effective_user.id, reward)
    add_xp(update.effective_user.id, 5)
    await update.message.reply_text(
        f"تو: {user_choice}\nمن: {bot_choice}\n{result}\n"
        f"💰 جایزه: {reward} CAT"
    )

# =========================================================
# AI
# =========================================================

async def ai_reply(user_id, prompt):
    if not OPENAI_API_KEY:
        return (
            "🧠 CAT AI هنوز تنظیم نشده است.\n"
            "مالک باید OPENAI_API_KEY را در Variables محیط اجرا قرار دهد."
        )

    today = date.today().isoformat()
    usage = db.execute(
        "SELECT amount FROM ai_usage WHERE user_id=? AND day=?",
        (user_id, today)
    ).fetchone()
    used = usage["amount"] if usage else 0

    if used >= AI_DAILY_LIMIT:
        return f"⏳ سقف روزانه هوش مصنوعی ({AI_DAILY_LIMIT}) تمام شده."

    history = db.execute("""
        SELECT role,content FROM ai_memory
        WHERE user_id=? ORDER BY rowid DESC LIMIT 12
    """, (user_id,)).fetchall()
    history = list(reversed(history))

    messages = [{
        "role": "system",
        "content": (
            "تو CAT AI هستی؛ یک دستیار فارسی‌زبان مفید، دقیق و دوستانه. "
            "به فارسی پاسخ بده مگر کاربر زبان دیگری بخواهد. "
            "پاسخ‌ها را روشن و کاربردی بنویس."
        )
    }]
    for row in history:
        messages.append({
            "role": row["role"],
            "content": row["content"]
        })
    messages.append({"role": "user", "content": prompt})

    try:
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {OPENAI_API_KEY}",
                    "Content-Type": "application/json"
                },
                json={
                    "model": OPENAI_MODEL,
                    "messages": messages,
                    "temperature": 0.7
                }
            )
            response.raise_for_status()
            answer = response.json()["choices"][0]["message"]["content"]

        db.execute(
            "INSERT INTO ai_memory(user_id,role,content) VALUES(?,?,?)",
            (user_id, "user", prompt)
        )
        db.execute(
            "INSERT INTO ai_memory(user_id,role,content) VALUES(?,?,?)",
            (user_id, "assistant", answer)
        )
        db.execute("""
            INSERT INTO ai_usage(user_id,day,amount) VALUES(?,?,1)
            ON CONFLICT(user_id,day) DO UPDATE SET amount=amount+1
        """, (user_id, today))
        db.commit()
        return answer

    except httpx.HTTPStatusError as exc:
        log.error("OpenAI HTTP error: %s", exc.response.text[:500])
        return "⚠️ ارتباط با سرویس هوش مصنوعی ناموفق بود. تنظیمات API را بررسی کن."
    except Exception:
        log.exception("AI error")
        return "⚠️ در پاسخ‌گویی مشکلی پیش آمد. کمی بعد دوباره امتحان کن."

async def ai_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    prompt = " ".join(context.args).strip()
    if not prompt:
        await update.message.reply_text("روش استفاده:\n/ai سلام، حالت چطوره؟")
        return

    msg = await update.message.reply_text("🧠 CAT AI در حال فکر کردنه...")
    answer = await ai_reply(update.effective_user.id, prompt)
    for start_index in range(0, len(answer), 4000):
        part = answer[start_index:start_index + 4000]
        if start_index == 0:
            await msg.edit_text(part)
        else:
            await update.message.reply_text(part)

async def reset_ai(update: Update, context: ContextTypes.DEFAULT_TYPE):
    db.execute(
        "DELETE FROM ai_memory WHERE user_id=?",
        (update.effective_user.id,)
    )
    db.commit()
    await update.message.reply_text("🧹 حافظه گفتگوی تو پاک شد.")

# =========================================================
# MODERATION
# =========================================================

async def require_admin(update, context):
    if not await is_admin(update, context):
        await update.message.reply_text("⛔ فقط مدیران گروه اجازه استفاده دارند.")
        return False
    return True

def replied_user(update):
    msg = update.message
    return msg.reply_to_message.from_user if msg.reply_to_message else None

async def warn(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_admin(update, context):
        return
    target = replied_user(update)
    if not target:
        await update.message.reply_text("روی پیام کاربر ریپلای کن.")
        return

    reason = " ".join(context.args) or "بدون دلیل"
    db.execute(
        "INSERT INTO warnings(chat_id,user_id,reason) VALUES(?,?,?)",
        (update.effective_chat.id, target.id, reason)
    )
    db.commit()
    count = db.execute(
        "SELECT COUNT(*) FROM warnings WHERE chat_id=? AND user_id=?",
        (update.effective_chat.id, target.id)
    ).fetchone()[0]

    await update.message.reply_text(
        f"⚠️ {target.first_name} اخطار گرفت.\n"
        f"تعداد اخطار: {count}/{WARN_LIMIT}\nدلیل: {reason}"
    )

    if count >= WARN_LIMIT:
        try:
            await context.bot.ban_chat_member(
                update.effective_chat.id, target.id
            )
            await update.message.reply_text(
                "🚫 کاربر به دلیل رسیدن به سقف اخطارها مسدود شد."
            )
        except Exception:
            await update.message.reply_text(
                "⚠️ اخطار ثبت شد اما مسدودسازی انجام نشد؛ دسترسی ربات را بررسی کن."
            )

async def warnings_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    target = replied_user(update) or update.effective_user
    count = db.execute(
        "SELECT COUNT(*) FROM warnings WHERE chat_id=? AND user_id=?",
        (update.effective_chat.id, target.id)
    ).fetchone()[0]
    await update.message.reply_text(
        f"⚠️ تعداد اخطارهای {target.first_name}: {count}"
    )

async def clearwarn(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_admin(update, context):
        return
    target = replied_user(update)
    if not target:
        await update.message.reply_text("روی پیام کاربر ریپلای کن.")
        return
    db.execute(
        "DELETE FROM warnings WHERE chat_id=? AND user_id=?",
        (update.effective_chat.id, target.id)
    )
    db.commit()
    await update.message.reply_text("✅ اخطارهای کاربر پاک شد.")

async def mute(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_admin(update, context):
        return
    target = replied_user(update)
    if not target:
        await update.message.reply_text("روی پیام کاربر ریپلای کن.")
        return
    minutes = 10
    if context.args and context.args[0].isdigit():
        minutes = max(1, min(int(context.args[0]), 10080))

    until = int(time.time()) + minutes * 60
    try:
        await context.bot.restrict_chat_member(
            update.effective_chat.id,
            target.id,
            permissions=ChatPermissions(can_send_messages=False),
            until_date=until
        )
        await update.message.reply_text(
            f"🔇 {target.first_name} به مدت {minutes} دقیقه سکوت شد."
        )
    except Exception as exc:
        log.warning("Mute failed: %s", exc)
        await update.message.reply_text("❌ انجام نشد؛ دسترسی ربات را بررسی کن.")

async def unmute(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_admin(update, context):
        return
    target = replied_user(update)
    if not target:
        await update.message.reply_text("روی پیام کاربر ریپلای کن.")
        return
    try:
        await context.bot.restrict_chat_member(
            update.effective_chat.id,
            target.id,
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
                can_add_web_page_previews=True
            )
        )
        await update.message.reply_text("🔊 سکوت کاربر برداشته شد.")
    except Exception:
        await update.message.reply_text("❌ رفع سکوت انجام نشد.")

async def ban(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_admin(update, context):
        return
    target = replied_user(update)
    if not target:
        await update.message.reply_text("روی پیام کاربر ریپلای کن.")
        return
    try:
        await context.bot.ban_chat_member(update.effective_chat.id, target.id)
        await update.message.reply_text(f"🚫 {target.first_name} مسدود شد.")
    except Exception:
        await update.message.reply_text("❌ مسدودسازی انجام نشد.")

async def kick(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_admin(update, context):
        return
    target = replied_user(update)
    if not target:
        await update.message.reply_text("روی پیام کاربر ریپلای کن.")
        return
    try:
        await context.bot.ban_chat_member(update.effective_chat.id, target.id)
        await context.bot.unban_chat_member(update.effective_chat.id, target.id)
        await update.message.reply_text(f"👢 {target.first_name} اخراج شد.")
    except Exception:
        await update.message.reply_text("❌ اخراج انجام نشد.")

async def unban(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not await require_admin(update, context):
        return
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("روش استفاده: /unban آیدی")
        return
    try:
        await context.bot.unban_chat_member(
            update.effective_chat.id, int(context.args[0])
        )
        await update.message.reply_text("✅ رفع مسدودی انجام شد.")
    except Exception:
        await update.message.reply_text("❌ انجام نشد.")

# =========================================================
# GROUP SETTINGS AND PANEL
# =========================================================

async def panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type == ChatType.PRIVATE:
        await update.message.reply_text("پنل مدیریت فقط داخل گروه قابل استفاده است.")
        return
    if not await require_admin(update, context):
        return
    settings = get_settings(update.effective_chat.id)
    await update.message.reply_text(
        "🛡 پنل مدیریت CAT BOT\nتنظیمات گروه:",
        reply_markup=admin_keyboard(settings)
    )

async def setting_command(update, context, setting_name):
    if not await require_admin(update, context):
        return
    if not context.args or context.args[0].lower() not in ("on", "off"):
        await update.message.reply_text(
            f"روش استفاده: /{setting_name} on یا /{setting_name} off"
        )
        return
    value = context.args[0].lower() == "on"
    set_setting(update.effective_chat.id, setting_name, value)
    await update.message.reply_text(
        f"✅ {setting_name} {'روشن' if value else 'خاموش'} شد."
    )

async def antilink(update, context):
    await setting_command(update, context, "antilink")

async def antiflood(update, context):
    await setting_command(update, context, "antiflood")

async def welcome_setting(update, context):
    await setting_command(update, context, "welcome")

async def callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    data = query.data
    user = query.from_user

    if data == "profile":
        ensure_user(user)
        row = get_user(user.id)
        await query.edit_message_text(
            f"🐱 پروفایل\n\n💰 موجودی: {row['balance']} CAT\n"
            f"⭐ XP: {row['xp']}\n🏅 سطح: {row['level']}"
        )

    elif data == "economy":
        await query.edit_message_text(
            "💰 اقتصاد CAT\n\n/daily جایزه روزانه\n"
            "/balance موجودی\n/pay آیدی مبلغ انتقال سکه\n"
            "/shop فروشگاه\n/buy شماره خرید"
        )

    elif data == "games":
        await query.edit_message_text(
            "🎮 بازی‌ها\n\n/dice تاس\n"
            "/rps سنگ\n/rps کاغذ\n/rps قیچی"
        )

    elif data == "shop":
        rows = db.execute("SELECT * FROM shop").fetchall()
        text = "🛒 فروشگاه:\n\n"
        for item in rows:
            text += f"{item['item_id']}. {item['name']} — {item['price']} CAT\n"
        text += "\nبرای خرید: /buy شماره"
        await query.edit_message_text(text)

    elif data == "top":
        rows = db.execute(
            "SELECT first_name,balance FROM users ORDER BY balance DESC LIMIT 10"
        ).fetchall()
        text = "🏆 برترین‌ها:\n\n"
        for i, row in enumerate(rows, 1):
            text += f"{i}. {row['first_name'] or 'کاربر'} — {row['balance']} CAT\n"
        await query.edit_message_text(text)

    elif data == "ai_info":
        await query.edit_message_text(
            "🤖 برای گفتگو با CAT AI بنویس:\n/ai متن پیام\n\n"
            "برای پاک کردن حافظه:\n/resetai"
        )

    elif data == "help":
        await query.edit_message_text(
            "برای مشاهده همه دستورات از /help استفاده کن."
        )

    elif data == "panel":
        if query.message.chat.type == ChatType.PRIVATE:
            await query.edit_message_text("پنل فقط داخل گروه است.")
            return
        try:
            member = await context.bot.get_chat_member(
                query.message.chat.id, user.id
            )
            if not (is_owner(user.id) or member.status in ("administrator", "creator")):
                await query.edit_message_text("⛔ فقط مدیران دسترسی دارند.")
                return
        except Exception:
            await query.edit_message_text("❌ بررسی دسترسی ناموفق بود.")
            return

        settings = get_settings(query.message.chat.id)
        await query.edit_message_text(
            "🛡 پنل مدیریت CAT BOT",
            reply_markup=admin_keyboard(settings)
        )

    elif data.startswith("toggle_"):
        if query.message.chat.type == ChatType.PRIVATE:
            return
        try:
            member = await context.bot.get_chat_member(
                query.message.chat.id, user.id
            )
            if not (is_owner(user.id) or member.status in ("administrator", "creator")):
                await query.answer("فقط مدیران اجازه دارند.", show_alert=True)
                return
        except Exception:
            return

        setting_name = data.replace("toggle_", "")
        if setting_name not in ("antilink", "antiflood", "welcome", "ai_enabled"):
            return
        settings = get_settings(query.message.chat.id)
        new_value = 0 if settings[setting_name] else 1
        set_setting(query.message.chat.id, setting_name, new_value)
        settings = get_settings(query.message.chat.id)
        await query.edit_message_reply_markup(
            reply_markup=admin_keyboard(settings)
        )

# =========================================================
# OWNER PANEL
# =========================================================

async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update.effective_user.id):
        await update.message.reply_text("⛔ فقط مالک ربات.")
        return
    users = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    groups = db.execute("SELECT COUNT(*) FROM settings").fetchone()[0]
    await update.message.reply_text(
        f"📊 آمار CAT BOT\n\n"
        f"👥 کاربران ثبت‌شده: {users}\n"
        f"👥 گروه‌های تنظیم‌شده: {groups}"
    )

async def broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update.effective_user.id):
        await update.message.reply_text("⛔ فقط مالک ربات.")
        return
    message = " ".join(context.args).strip()
    if not message:
        await update.message.reply_text("روش استفاده: /broadcast متن")
        return

    rows = db.execute("SELECT user_id FROM users").fetchall()
    success = 0
    failed = 0
    status = await update.message.reply_text("📣 ارسال پیام شروع شد...")

    for row in rows:
        try:
            await context.bot.send_message(row["user_id"], message)
            success += 1
        except Exception:
            failed += 1
        await __import__("asyncio").sleep(0.04)

    await status.edit_text(
        f"📣 ارسال تمام شد.\n✅ موفق: {success}\n❌ ناموفق: {failed}"
    )

# =========================================================
# AUTOMATIC GROUP PROTECTION
# =========================================================

URL_PATTERN = re.compile(
    r"(https?://|www\.|t\.me/|telegram\.me/)",
    re.IGNORECASE
)

async def group_message_handler(
    update: Update, context: ContextTypes.DEFAULT_TYPE
):
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user

    if not message or not user or chat.type == ChatType.PRIVATE:
        return

    ensure_user(user)
    settings = get_settings(chat.id)

    # Don't moderate group administrators or the bot owner.
    try:
        member = await context.bot.get_chat_member(chat.id, user.id)
        privileged = member.status in ("administrator", "creator")
    except Exception:
        privileged = False

    if not privileged and not is_owner(user.id):
        text = message.text or message.caption or ""

        # Anti-link
        if settings["antilink"] and URL_PATTERN.search(text):
            try:
                await message.delete()
                await context.bot.send_message(
                    chat.id,
                    f"🔗 {mention(user)} ارسال لینک در این گروه مجاز نیست.",
                    parse_mode="HTML"
                )
            except Exception:
                pass
            return

        # Anti-flood: more than 6 messages in 8 seconds
        if settings["antiflood"]:
            now = time.time()
            bucket = flood_data[(chat.id, user.id)]
            bucket.append(now)
            while bucket and now - bucket[0] > 8:
                bucket.popleft()

            if len(bucket) >= 7:
                try:
                    await context.bot.restrict_chat_member(
                        chat.id,
                        user.id,
                        permissions=ChatPermissions(can_send_messages=False),
                        until_date=int(now) + 30
                    )
                    await message.reply_text(
                        f"🌊 {mention(user)} به دلیل ارسال پیام‌های پشت‌سرهم "
                        "برای ۳۰ ثانیه محدود شد.",
                        parse_mode="HTML"
                    )
                except Exception:
                    pass
                bucket.clear()
                return

    # Group AI: reply to bot messages or mention CAT AI
    if settings["ai_enabled"] and text_for_ai(message):
        me = await context.bot.get_me()
        text = message.text or ""
        if (
            (message.reply_to_message and message.reply_to_message.from_user
             and message.reply_to_message.from_user.id == me.id)
            or f"@{me.username}".lower() in text.lower()
        ):
            prompt = re.sub(
                rf"@{re.escape(me.username or '')}",
                "",
                text,
                flags=re.IGNORECASE
            ).strip()
            if prompt:
                answer = await ai_reply(user.id, prompt)
                await message.reply_text(answer[:4000])

def text_for_ai(message):
    return bool(message.text and not message.text.startswith("/"))

async def welcome_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    settings = get_settings(chat.id)
    if not settings["welcome"]:
        return

    for user in update.message.new_chat_members:
        if user.is_bot:
            continue
        ensure_user(user)
        await update.message.reply_text(
            f"👋 سلام {html.escape(user.first_name)}!\n"
            "به گروه خوش اومدی 🐱",
            parse_mode="HTML"
        )

# =========================================================
# ERROR HANDLER
# =========================================================

async def error_handler(update, context):
    log.exception("Unhandled bot error", exc_info=context.error)

# =========================================================
# APPLICATION
# =========================================================

def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN در متغیرهای محیطی تنظیم نشده است.")

    init_db()

    app = Application.builder().token(TOKEN).build()

    commands = [
        ("start", start),
        ("menu", menu),
        ("help", help_command),
        ("id", show_id),
        ("profile", profile),
        ("balance", balance),
        ("daily", daily),
        ("pay", pay),
        ("top", top),
        ("shop", shop),
        ("buy", buy),
        ("inventory", inventory),
        ("dice", dice),
        ("rps", rps),
        ("ai", ai_command),
        ("resetai", reset_ai),
        ("warn", warn),
        ("warnings", warnings_cmd),
        ("clearwarn", clearwarn),
        ("mute", mute),
        ("unmute", unmute),
        ("ban", ban),
        ("kick", kick),
        ("unban", unban),
        ("panel", panel),
        ("antilink", antilink),
        ("antiflood", antiflood),
        ("welcome", welcome_setting),
        ("stats", stats),
        ("broadcast", broadcast),
    ]

    for command, handler in commands:
        app.add_handler(CommandHandler(command, handler))

    app.add_handler(CallbackQueryHandler(callback_handler))
    app.add_handler(
        MessageHandler(
            filters.StatusUpdate.NEW_CHAT_MEMBERS,
            welcome_handler
        )
    )
    app.add_handler(
        MessageHandler(
            filters.ChatType.GROUPS & ~filters.COMMAND,
            group_message_handler
        )
    )
    app.add_error_handler(error_handler)

    log.info("CAT BOT ULTIMATE is starting...")
    app.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=True
    )


if __name__ == "__main__":
    main()
