
import os
import re
import json
import time
import random
import sqlite3
import logging
from datetime import datetime, timedelta

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from telegram.constants import ChatType
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

# ================= CONFIG =================

TOKEN = os.getenv("BOT_TOKEN", "")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))
DB = "cat_bot.db"

PREFIX = "پیو"
START_GP = 500
START_GEMS = 10

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)
log = logging.getLogger("CATBOT")


# ================= DATABASE =================

def connect():
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    con = connect()
    cur = con.cursor()

    cur.execute("""
    CREATE TABLE IF NOT EXISTS users(
        uid INTEGER PRIMARY KEY,
        name TEXT,
        gp INTEGER DEFAULT 500,
        gems INTEGER DEFAULT 10,
        points INTEGER DEFAULT 0,
        xp INTEGER DEFAULT 0,
        level INTEGER DEFAULT 1,
        daily TEXT DEFAULT '',
        streak INTEGER DEFAULT 0,
        messages INTEGER DEFAULT 0,
        banned INTEGER DEFAULT 0
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS inventory(
        uid INTEGER,
        item TEXT,
        amount INTEGER DEFAULT 0,
        PRIMARY KEY(uid,item)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS squads(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE,
        leader INTEGER,
        treasury INTEGER DEFAULT 0
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS squad_members(
        uid INTEGER PRIMARY KEY,
        squad INTEGER,
        role TEXT DEFAULT 'member'
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS gifts(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sender INTEGER,
        receiver INTEGER,
        gift TEXT,
        created TEXT
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS codes(
        code TEXT PRIMARY KEY,
        reward INTEGER,
        uses INTEGER
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS code_users(
        code TEXT,
        uid INTEGER,
        PRIMARY KEY(code,uid)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS polls(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        creator INTEGER,
        question TEXT,
        options TEXT
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS votes(
        poll INTEGER,
        uid INTEGER,
        choice INTEGER,
        PRIMARY KEY(poll,uid)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS boss(
        chat INTEGER PRIMARY KEY,
        hp INTEGER,
        max_hp INTEGER,
        reward INTEGER
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS boss_damage(
        chat INTEGER,
        uid INTEGER,
        damage INTEGER,
        PRIMARY KEY(chat,uid)
    )
    """)

    cur.execute("""
    CREATE TABLE IF NOT EXISTS tasks(
        uid INTEGER,
        day TEXT,
        progress INTEGER DEFAULT 0,
        claimed INTEGER DEFAULT 0,
        PRIMARY KEY(uid,day)
    )
    """)

    con.commit()
    con.close()


# ================= USER FUNCTIONS =================

def get_user(uid):
    con = connect()
    user = con.execute(
        "SELECT * FROM users WHERE uid=?",
        (uid,)
    ).fetchone()
    con.close()
    return user


def register(uid, name):
    con = connect()
    con.execute("""
        INSERT OR IGNORE INTO users(uid,name,gp,gems)
        VALUES(?,?,?,?)
    """, (uid, name, START_GP, START_GEMS))

    con.execute(
        "UPDATE users SET name=? WHERE uid=?",
        (name, uid)
    )
    con.commit()
    con.close()


def change(uid, field, amount):
    allowed = ("gp", "gems", "points", "xp")
    if field not in allowed:
        return False

    con = connect()
    user = con.execute(
        "SELECT * FROM users WHERE uid=?",
        (uid,)
    ).fetchone()

    if not user:
        con.close()
        return False

    if user[field] + amount < 0:
        con.close()
        return False

    con.execute(
        f"UPDATE users SET {field}={field}+? WHERE uid=?",
        (amount, uid)
    )

    con.commit()
    con.close()
    return True


def add_xp(uid, amount):
    con = connect()
    user = con.execute(
        "SELECT xp,level FROM users WHERE uid=?",
        (uid,)
    ).fetchone()

    if not user:
        con.close()
        return

    xp = user["xp"] + amount
    level = user["level"]

    while xp >= level * 100:
        xp -= level * 100
        level += 1

    con.execute(
        "UPDATE users SET xp=?,level=? WHERE uid=?",
        (xp, level, uid)
    )
    con.commit()
    con.close()


def is_admin(uid):
    return uid == OWNER_ID


def fmt(number):
    return f"{number:,}"


# ================= MENUS =================

def main_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("👤 پروفایل", callback_data="profile"),
            InlineKeyboardButton("💰 کیف پول", callback_data="wallet")
        ],
        [
            InlineKeyboardButton("🎁 هدایا", callback_data="gifts"),
            InlineKeyboardButton("🛒 فروشگاه", callback_data="shop")
        ],
        [
            InlineKeyboardButton("🎮 بازی‌ها", callback_data="games"),
            InlineKeyboardButton("🏆 رتبه‌بندی", callback_data="rank")
        ],
        [
            InlineKeyboardButton("⚔️ تیم‌ها", callback_data="teams"),
            InlineKeyboardButton("📜 مأموریت", callback_data="tasks")
        ],
    ])


# ================= START =================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    register(user.id, user.first_name)

    await update.message.reply_text(
        "🐱 به CAT BOT خوش اومدی!\n\n"
        "دنیای گربه‌ها شروع شد.\n"
        "برای دیدن امکانات از منوی زیر استفاده کن.\n\n"
        "راهنما: پیو راهنما",
        reply_markup=main_keyboard()
    )


# ================= PROFILE =================

async def profile(update, context, uid=None):
    uid = uid or update.effective_user.id
    user = get_user(uid)

    if not user:
        return "کاربر ثبت نشده است."

    return (
        "👤 پروفایل CAT\n\n"
        f"نام: {user['name']}\n"
        f"آیدی: {uid}\n"
        f"لول: {user['level']}\n"
        f"XP: {user['xp']}/{user['level']*100}\n"
        f"امتیاز: {fmt(user['points'])}\n"
        f"پیام‌ها: {user['messages']}"
    )


async def wallet(update, context, uid=None):
    uid = uid or update.effective_user.id
    user = get_user(uid)

    if not user:
        return "کاربر ثبت نشده است."

    return (
        "💰 کیف پول CAT\n\n"
        f"🪙 GP: {fmt(user['gp'])}\n"
        f"💎 جم: {fmt(user['gems'])}\n"
        f"⭐ امتیاز: {fmt(user['points'])}"
    )


# ================= GIFTS =================

GIFT_ITEMS = {
    "cat": ("🐱 گربه", 100, 5),
    "rose": ("🌹 گل", 50, 2),
    "cake": ("🎂 کیک", 200, 10),
    "star": ("⭐ ستاره", 300, 15),
    "diamond": ("💎 الماس", 1000, 50),
    "crown": ("👑 تاج", 2000, 100),
    "heart": ("💗 قلب", 150, 8),
}


async def gift(update, context, args):
    msg = update.message
    sender = msg.from_user

    if not msg.reply_to_message:
        await msg.reply_text(
            "برای هدیه دادن باید روی پیام شخص ریپلای کنی.\n"
            "مثال: پیو هدیه cat"
        )
        return

    receiver = msg.reply_to_message.from_user

    if receiver.is_bot or receiver.id == sender.id:
        await msg.reply_text("نمی‌تونی به خودت یا ربات هدیه بدی!")
        return

    if not args or args[0] not in GIFT_ITEMS:
        await msg.reply_text(
            "هدیه‌های موجود:\n" +
            "\n".join(
                f"{key}: {value[0]} | {value[1]} GP"
                for key, value in GIFT_ITEMS.items()
            )
        )
        return

    key = args[0]
    name, price, points = GIFT_ITEMS[key]

    register(sender.id, sender.first_name)
    register(receiver.id, receiver.first_name)

    con = connect()
    cur = con.cursor()

    cur.execute(
        "UPDATE users SET gp=gp-? WHERE uid=? AND gp>=?",
        (price, sender.id, price)
    )

    if cur.rowcount == 0:
        con.rollback()
        con.close()
        await msg.reply_text("موجودی GP کافی نیست!")
        return

    cur.execute("""
        UPDATE users SET points=points+?,gp=gp+?
        WHERE uid=?
    """, (points, price, receiver.id))

    cur.execute("""
        INSERT INTO gifts(sender,receiver,gift,created)
        VALUES(?,?,?,?)
    """, (sender.id, receiver.id, key, datetime.now().isoformat()))

    con.commit()
    con.close()

    await msg.reply_text(
        f"🎁 هدیه ارسال شد!\n\n"
        f"{name}\n"
        f"فرستنده: {sender.first_name}\n"
        f"گیرنده: {receiver.first_name}\n"
        f"⭐ امتیاز دریافتی: {points}"
    )


# ================= DAILY =================

async def daily(update, context):
    uid = update.effective_user.id
    user = get_user(uid)
    today = datetime.now().date().isoformat()

    if user["daily"] == today:
        await update.message.reply_text("⏳ امروز جایزه روزانه‌ات رو گرفتی.")
        return

    yesterday = (
        datetime.now().date() - timedelta(days=1)
    ).isoformat()

    streak = user["streak"] + 1 if user["daily"] == yesterday else 1
    reward = min(200 + streak * 25, 1000)

    con = connect()
    con.execute("""
        UPDATE users
        SET gp=gp+?,daily=?,streak=?
        WHERE uid=?
    """, (reward, today, streak, uid))
    con.commit()
    con.close()

    await update.message.reply_text(
        f"🎁 جایزه روزانه دریافت شد!\n"
        f"🪙 {reward} GP\n"
        f"🔥 استریک: {streak}"
    )


# ================= SHOP =================

SHOP = {
    "box": ("🎁 جعبه معمولی", 500),
    "goldbox": ("✨ جعبه طلایی", 1500),
    "potion": ("🧪 معجون XP", 300),
    "badge": ("🏅 نشان ویژه", 2000),
}


async def shop(update, context):
    text = "🛒 فروشگاه CAT\n\n"

    for key, (name, price) in SHOP.items():
        text += f"{name}\nقیمت: {price} GP\nدستور: پیو خرید {key}\n\n"

    await update.message.reply_text(text)


async def buy(update, context, args):
    if not args or args[0] not in SHOP:
        await update.message.reply_text("محصول مورد نظر پیدا نشد.")
        return

    key = args[0]
    name, price = SHOP[key]
    uid = update.effective_user.id

    con = connect()
    cur = con.cursor()

    cur.execute(
        "UPDATE users SET gp=gp-? WHERE uid=? AND gp>=?",
        (price, uid, price)
    )

    if cur.rowcount == 0:
        con.rollback()
        con.close()
        await update.message.reply_text("موجودی کافی نیست.")
        return

    if key == "potion":
        con.execute(
            "UPDATE users SET xp=xp+50 WHERE uid=?",
            (uid,)
        )
    else:
        con.execute("""
            INSERT INTO inventory(uid,item,amount)
            VALUES(?,?,1)
            ON CONFLICT(uid,item)
            DO UPDATE SET amount=amount+1
        """, (uid, key))

    con.commit()
    con.close()

    if key == "potion":
        add_xp(uid, 50)

    await update.message.reply_text(
        f"✅ خرید موفق!\n{name}"
    )


async def inventory(update, context):
    uid = update.effective_user.id
    con = connect()

    rows = con.execute(
        "SELECT item,amount FROM inventory WHERE uid=?",
        (uid,)
    ).fetchall()

    con.close()

    if not rows:
        await update.message.reply_text("🎒 کیف وسایلت خالیه.")
        return

    result = "🎒 کیف وسایل\n\n"

    for row in rows:
        result += f"{row['item']}: {row['amount']}\n"

    await update.message.reply_text(result)


# ================= BOXES =================

async def open_box(update, context, args):
    uid = update.effective_user.id
    key = args[0] if args else "box"

    if key not in ("box", "goldbox"):
        await update.message.reply_text("نوع جعبه نامعتبر است.")
        return

    con = connect()
    cur = con.cursor()

    cur.execute("""
        UPDATE inventory SET amount=amount-1
        WHERE uid=? AND item=? AND amount>0
    """, (uid, key))

    if cur.rowcount == 0:
        con.rollback()
        con.close()
        await update.message.reply_text("این جعبه رو نداری!")
        return

    reward = random.randint(100, 600) if key == "box" else random.randint(500, 2000)

    con.execute(
        "UPDATE users SET gp=gp+? WHERE uid=?",
        (reward, uid)
    )

    con.commit()
    con.close()

    await update.message.reply_text(
        f"🎉 جعبه باز شد!\n🪙 جایزه: {reward} GP"
    )


# ================= GAMES =================

async def magic(update, context, args):
    answers = [
        "قطعاً بله! ✨",
        "احتمالش زیاده.",
        "فعلاً نه!",
        "دوباره امتحان کن.",
        "نشونه‌ها مثبت هستند.",
        "شاید!",
        "بهتره کمی صبر کنی."
    ]

    await update.message.reply_text(
        "🔮 " + random.choice(answers)
    )


async def coin(update, context):
    result = random.choice(["🪙 شیر", "🪙 خط"])
    await update.message.reply_text(result)


async def dice(update, context, args):
    sides = 6

    if args and args[0].isdigit():
        sides = max(2, min(int(args[0]), 100))

    result = random.randint(1, sides)

    await update.message.reply_text(
        f"🎲 عدد تاس: {result} از {sides}"
    )


async def choice(update, context, args):
    if len(args) < 2:
        await update.message.reply_text(
            "مثال: پیو انتخاب پیتزا برگر"
        )
        return

    await update.message.reply_text(
        "🤔 انتخاب من:\n" + random.choice(args)
    )


async def ship(update, context):
    if not update.message.reply_to_message:
        await update.message.reply_text(
            "برای شیپ کردن روی پیام شخص ریپلای کن."
        )
        return

    a = update.effective_user.first_name
    b = update.message.reply_to_message.from_user.first_name
    percent = random.randint(0, 100)

    await update.message.reply_text(
        f"💗 {a} + {b}\n"
        f"میزان هماهنگی تفننی: {percent}%"
    )


# ================= LEADERBOARD =================

async def rank(update, context):
    con = connect()
    rows = con.execute("""
        SELECT name,points,level
        FROM users
        ORDER BY points DESC
        LIMIT 10
    """).fetchall()
    con.close()

    text = "🏆 برترین گربه‌ها\n\n"

    for i, row in enumerate(rows, 1):
        text += (
            f"{i}. {row['name']}\n"
            f"⭐ {row['points']} | لول {row['level']}\n\n"
        )

    await update.message.reply_text(text)


# ================= TASKS =================

async def tasks(update, context):
    uid = update.effective_user.id
    today = datetime.now().date().isoformat()

    con = connect()

    con.execute("""
        INSERT OR IGNORE INTO tasks(uid,day)
        VALUES(?,?)
    """, (uid, today))

    row = con.execute("""
        SELECT * FROM tasks WHERE uid=? AND day=?
    """, (uid, today)).fetchone()

    con.commit()
    con.close()

    await update.message.reply_text(
        "📜 مأموریت روزانه\n\n"
        f"💬 ارسال پیام: {row['progress']}/20\n"
        f"جایزه: 300 GP\n"
        "دستور دریافت: پیو جایزه ماموریت"
    )


async def claim_task(update, context):
    uid = update.effective_user.id
    today = datetime.now().date().isoformat()

    con = connect()
    cur = con.cursor()

    row = cur.execute("""
        SELECT * FROM tasks WHERE uid=? AND day=?
    """, (uid, today)).fetchone()

    if not row or row["progress"] < 20 or row["claimed"]:
        con.close()
        await update.message.reply_text(
            "❌ مأموریت هنوز کامل نشده یا جایزه قبلاً گرفته شده."
        )
        return

    cur.execute(
        "UPDATE tasks SET claimed=1 WHERE uid=? AND day=?",
        (uid, today)
    )
    cur.execute(
        "UPDATE users SET gp=gp+300 WHERE uid=?",
        (uid,)
    )

    con.commit()
    con.close()

    await update.message.reply_text("🎉 300 GP دریافت کردی!")


# ================= SQUADS =================

def get_squad(uid):
    con = connect()

    row = con.execute("""
        SELECT s.*,m.role
        FROM squad_members m
        JOIN squads s ON s.id=m.squad
        WHERE m.uid=?
    """, (uid,)).fetchone()

    con.close()
    return row


async def create_squad(update, context, args):
    uid = update.effective_user.id

    if not args:
        await update.message.reply_text(
            "مثال: پیو ساخت تیم گربه‌های تاریک"
        )
        return

    if get_squad(uid):
        await update.message.reply_text("تو عضو یک تیم هستی.")
        return

    name = " ".join(args)

    con = connect()
    try:
        cur = con.cursor()
        cur.execute(
            "INSERT INTO squads(name,leader) VALUES(?,?)",
            (name, uid)
        )
        sid = cur.lastrowid

        cur.execute("""
            INSERT INTO squad_members(uid,squad,role)
            VALUES(?,?,'leader')
        """, (uid, sid))

        con.commit()
        await update.message.reply_text(
            f"⚔️ تیم {name} ساخته شد!"
        )
    except sqlite3.IntegrityError:
        con.rollback()
        await update.message.reply_text("این نام قبلاً استفاده شده.")
    finally:
        con.close()


async def squad_info(update, context):
    uid = update.effective_user.id
    squad = get_squad(uid)

    if not squad:
        await update.message.reply_text("عضو هیچ تیمی نیستی.")
        return

    con = connect()
    members = con.execute(
        "SELECT COUNT(*) AS n FROM squad_members WHERE squad=?",
        (squad["id"],)
    ).fetchone()["n"]
    con.close()

    await update.message.reply_text(
        f"⚔️ تیم: {squad['name']}\n"
        f"👥 اعضا: {members}\n"
        f"🏦 خزانه: {squad['treasury']} GP\n"
        f"نقش تو: {squad['role']}"
    )


async def squad_join(update, context, args):
    uid = update.effective_user.id

    if not args or not args[0].isdigit():
        await update.message.reply_text(
            "مثال: پیو عضویت 1"
        )
        return

    if get_squad(uid):
        await update.message.reply_text("تو از قبل عضو تیمی.")
        return

    sid = int(args[0])
    con = connect()

    squad = con.execute(
        "SELECT * FROM squads WHERE id=?",
        (sid,)
    ).fetchone()

    if not squad:
        con.close()
        await update.message.reply_text("تیم پیدا نشد.")
        return

    con.execute("""
        INSERT INTO squad_members(uid,squad)
        VALUES(?,?)
    """, (uid, sid))

    con.commit()
    con.close()

    await update.message.reply_text(
        f"✅ به تیم {squad['name']} پیوستی."
    )


async def squad_list(update, context):
    con = connect()
    rows = con.execute(
        "SELECT id,name FROM squads ORDER BY id DESC LIMIT 20"
    ).fetchall()
    con.close()

    if not rows:
        await update.message.reply_text("هنوز تیمی ساخته نشده.")
        return

    text = "⚔️ فهرست تیم‌ها\n\n"

    for row in rows:
        text += f"#{row['id']} | {row['name']}\n"

    await update.message.reply_text(text)


async def squad_deposit(update, context, args):
    uid = update.effective_user.id
    squad = get_squad(uid)

    if not squad:
        await update.message.reply_text("عضو تیم نیستی.")
        return

    if not args or not args[0].isdigit():
        await update.message.reply_text("مثال: پیو واریز 100")
        return

    amount = int(args[0])

    if amount <= 0 or amount > 1000000:
        await update.message.reply_text("مقدار نامعتبر است.")
        return

    con = connect()
    cur = con.cursor()

    cur.execute(
        "UPDATE users SET gp=gp-? WHERE uid=? AND gp>=?",
        (amount, uid, amount)
    )

    if cur.rowcount == 0:
        con.rollback()
        con.close()
        await update.message.reply_text("موجودی کافی نیست.")
        return

    cur.execute(
        "UPDATE squads SET treasury=treasury+? WHERE id=?",
        (amount, squad["id"])
    )

    con.commit()
    con.close()

    await update.message.reply_text(
        f"🏦 {amount} GP به خزانه تیم واریز شد."
    )


# ================= FANTASY BOSS =================

async def boss_start(update, context, args):
    if update.effective_chat.type == ChatType.PRIVATE:
        await update.message.reply_text(
            "این قابلیت فقط در گروه فعال است."
        )
        return

    con = connect()

    con.execute("""
        INSERT OR REPLACE INTO boss(chat,hp,max_hp,reward)
        VALUES(?,1000,1000,1000)
    """, (update.effective_chat.id,))

    con.execute(
        "DELETE FROM boss_damage WHERE chat=?",
        (update.effective_chat.id,)
    )

    con.commit()
    con.close()

    await update.message.reply_text(
        "🐉 باس افسانه‌ای ظاهر شد!\n"
        "اعضا می‌تونن با دستور پیو ضربه در چالش شرکت کنن."
    )


async def boss_hit(update, context):
    chat = update.effective_chat.id
    uid = update.effective_user.id

    con = connect()
    cur = con.cursor()

    boss = cur.execute(
        "SELECT * FROM boss WHERE chat=?",
        (chat,)
    ).fetchone()

    if not boss:
        con.close()
        await update.message.reply_text("باسی فعال نیست.")
        return

    if boss["hp"] <= 0:
        con.close()
        await update.message.reply_text("این باس شکست خورده.")
        return

    damage = random.randint(20, 70)
    hp = max(0, boss["hp"] - damage)

    cur.execute(
        "UPDATE boss SET hp=? WHERE chat=?",
        (hp, chat)
    )

    cur.execute("""
        INSERT INTO boss_damage(chat,uid,damage)
        VALUES(?,?,?)
        ON CONFLICT(chat,uid)
        DO UPDATE SET damage=damage+excluded.damage
    """, (chat, uid, damage))

    con.commit()
    con.close()

    if hp == 0:
        change(uid, "gp", boss["reward"])
        await update.message.reply_text(
            f"🏆 باس شکست خورد!\n"
            f"آخرین شرکت‌کننده 1000 GP دریافت کرد."
        )
    else:
        await update.message.reply_text(
            f"✨ مشارکت ثبت شد!\n"
            f"امتیاز چالش: {damage}\n"
            f"❤️ انرژی باقی‌مانده باس: {hp}/{boss['max_hp']}"
        )


# ================= ADMIN =================

async def admin(update, context, args):
    uid = update.effective_user.id

    if not is_admin(uid):
        await update.message.reply_text("⛔ دسترسی مالک لازم است.")
        return

    if not args:
        await update.message.reply_text(
            "پنل مالک CAT\n\n"
            "پیو ادمین موجودی USER_ID AMOUNT\n"
            "پیو ادمین جم USER_ID AMOUNT\n"
            "پیو ادمین امتیاز USER_ID AMOUNT\n"
            "پیو ادمین بن USER_ID\n"
            "پیو ادمین آنبن USER_ID\n"
            "پیو ادمین کد CODE AMOUNT USES"
        )
        return

    action = args[0]

    if action in ("موجودی", "جم", "امتیاز"):
        if len(args) < 3 or not args[1].isdigit() or not args[2].isdigit():
            await update.message.reply_text("فرمت دستور اشتباه است.")
            return

        target = int(args[1])
        amount = int(args[2])

        register(target, "کاربر")

        field = {
            "موجودی": "gp",
            "جم": "gems",
            "امتیاز": "points"
        }[action]

        if not change(target, field, amount):
            await update.message.reply_text("تغییر موجودی انجام نشد.")
            return

        await update.message.reply_text("✅ تغییر انجام شد.")
        return

    if action == "بن" and len(args) > 1 and args[1].isdigit():
        target = int(args[1])
        con = connect()
        con.execute(
            "UPDATE users SET banned=1 WHERE uid=?",
            (target,)
        )
        con.commit()
        con.close()
        await update.message.reply_text("⛔ کاربر مسدود شد.")
        return

    if action == "آنبن" and len(args) > 1 and args[1].isdigit():
        target = int(args[1])
        con = connect()
        con.execute(
            "UPDATE users SET banned=0 WHERE uid=?",
            (target,)
        )
        con.commit()
        con.close()
        await update.message.reply_text("✅ مسدودیت برداشته شد.")
        return

    if action == "کد" and len(args) >= 4:
        code = args[1].upper()

        if not args[2].isdigit() or not args[3].isdigit():
            await update.message.reply_text("مقدارها باید عدد باشند.")
            return

        amount = int(args[2])
        uses = int(args[3])

        if amount <= 0 or uses <= 0:
            await update.message.reply_text("مقادیر باید مثبت باشند.")
            return

        con = connect()
        try:
            con.execute(
                "INSERT INTO codes(code,reward,uses) VALUES(?,?,?)",
                (code, amount, uses)
            )
            con.commit()
            await update.message.reply_text("🎁 کد ساخته شد.")
        except sqlite3.IntegrityError:
            await update.message.reply_text("این کد قبلاً وجود دارد.")
        finally:
            con.close()
        return

    await update.message.reply_text("دستور مالک ناشناخته است.")


# ================= REDEEM =================

async def redeem(update, context, args):
    if not args:
        await update.message.reply_text("مثال: پیو کد CAT2026")
        return

    uid = update.effective_user.id
    code = args[0].upper()

    con = connect()
    cur = con.cursor()

    row = cur.execute(
        "SELECT * FROM codes WHERE code=? AND uses>0",
        (code,)
    ).fetchone()

    if not row:
        con.close()
        await update.message.reply_text("کد نامعتبر یا تمام شده است.")
        return

    try:
        cur.execute(
            "INSERT INTO code_users(code,uid) VALUES(?,?)",
            (code, uid)
        )
    except sqlite3.IntegrityError:
        con.close()
        await update.message.reply_text("قبلاً از این کد استفاده کردی.")
        return

    cur.execute(
        "UPDATE codes SET uses=uses-1 WHERE code=? AND uses>0",
        (code,)
    )

    cur.execute(
        "UPDATE users SET gp=gp+? WHERE uid=?",
        (row["reward"], uid)
    )

    con.commit()
    con.close()

    await update.message.reply_text(
        f"🎉 کد پذیرفته شد!\n"
        f"🪙 {row['reward']} GP دریافت کردی."
    )


# ================= POLLS =================

async def create_poll(update, context, args):
    if len(args) < 3:
        await update.message.reply_text(
            "مثال:\nپیو نظرسنجی بهترین بازی؟ | ماینکرافت | جی تی ای"
        )
        return

    raw = " ".join(args)
    parts = [x.strip() for x in raw.split("|")]

    if len(parts) < 3 or len(parts) > 6:
        await update.message.reply_text("بین 2 تا 5 گزینه وارد کن.")
        return

    con = connect()
    cur = con.cursor()

    cur.execute(
        "INSERT INTO polls(creator,question,options) VALUES(?,?,?)",
        (update.effective_user.id, parts[0], json.dumps(parts[1:], ensure_ascii=False))
    )

    pid = cur.lastrowid
    con.commit()
    con.close()

    buttons = []

    for i, option in enumerate(parts[1:]):
        buttons.append([
            InlineKeyboardButton(
                option,
                callback_data=f"vote:{pid}:{i}"
            )
        ])

    await update.message.reply_text(
        f"📊 {parts[0]}",
        reply_markup=InlineKeyboardMarkup(buttons)
    )


async def handle_vote(query):
    try:
        _, poll_id, choice_id = query.data.split(":")
        poll_id = int(poll_id)
        choice_id = int(choice_id)
    except Exception:
        await query.answer("اطلاعات نامعتبر است.", show_alert=True)
        return

    con = connect()
    cur = con.cursor()

    poll = cur.execute(
        "SELECT * FROM polls WHERE id=?",
        (poll_id,)
    ).fetchone()

    if not poll:
        con.close()
        await query.answer("نظرسنجی پیدا نشد.")
        return

    options = json.loads(poll["options"])

    if choice_id < 0 or choice_id >= len(options):
        con.close()
        await query.answer("گزینه نامعتبر است.")
        return

    try:
        cur.execute(
            "INSERT INTO votes(poll,uid,choice) VALUES(?,?,?)",
            (poll_id, query.from_user.id, choice_id)
        )
    except sqlite3.IntegrityError:
        con.close()
        await query.answer("قبلاً رأی دادی.")
        return

    con.commit()
    con.close()

    await query.answer("رأی تو ثبت شد!")


# ================= MESSAGE ROUTER =================

async def route(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message

    if not msg or not msg.text:
        return

    user = msg.from_user

    if user.is_bot:
        return

    register(user.id, user.first_name)

    db_user = get_user(user.id)

    if db_user["banned"]:
        return

    # Update message task progress
    today = datetime.now().date().isoformat()

    con = connect()
    con.execute("""
        INSERT OR IGNORE INTO tasks(uid,day)
        VALUES(?,?)
    """, (user.id, today))

    con.execute(
        "UPDATE tasks SET progress=MIN(progress+1,20) WHERE uid=? AND day=?",
        (user.id, today)
    )

    con.execute(
        "UPDATE users SET messages=messages+1 WHERE uid=?",
        (user.id,)
    )

    con.commit()
    con.close()

    text = msg.text.strip()

    if not text.startswith(PREFIX):
        return

    parts = text.split()
    cmd = parts[1] if len(parts) > 1 else ""
    args = parts[2:]

    if cmd in ("راهنما", "help"):
        await msg.reply_text(
            "🐱 راهنمای CAT BOT\n\n"
            "پیو پروفایل\n"
            "پیو موجودی\n"
            "پیو کیف\n"
            "پیو روزانه\n"
            "پیو فروشگاه\n"
            "پیو خرید box\n"
            "پیو بازکردن box\n"
            "پیو رتبه\n"
            "پیو ماموریت\n"
            "پیو جایزه ماموریت\n"
            "پیو هدیه cat (با ریپلای)\n"
            "پیو سکه\n"
            "پیو تاس\n"
            "پیو فال\n"
            "پیو انتخاب گزینه1 گزینه2\n"
            "پیو شیپ (با ریپلای)\n"
            "پیو ساخت تیم NAME\n"
            "پیو تیم‌ها\n"
            "پیو عضویت ID\n"
            "پیو اطلاعات تیم\n"
            "پیو واریز AMOUNT\n"
            "پیو باس\n"
            "پیو ضربه\n"
            "پیو کد CODE\n"
            "پیو نظرسنجی QUESTION | OPTION1 | OPTION2"
        )
        return

    if cmd == "پروفایل":
        await msg.reply_text(await profile(update, context))
    elif cmd in ("موجودی", "کیف پول"):
        await msg.reply_text(await wallet(update, context))
    elif cmd in ("روزانه", "دیلی"):
        await daily(update, context)
    elif cmd in ("فروشگاه", "شاپ"):
        await shop(update, context)
    elif cmd == "خرید":
        await buy(update, context, args)
    elif cmd in ("کیف", "اینونتوری"):
        await inventory(update, context)
    elif cmd in ("بازکردن", "بازکردن‌جعبه"):
        await open_box(update, context, args)
    elif cmd in ("هدیه", "گیفت"):
        await gift(update, context, args)
    elif cmd in ("رتبه", "رتبه‌بندی"):
        await rank(update, context)
    elif cmd in ("ماموریت", "تسک"):
        await tasks(update, context)
    elif cmd in ("جایزه", "جایزه‌ماموریت"):
        await claim_task(update, context)
    elif cmd in ("فال", "جادو"):
        await magic(update, context, args)
    elif cmd in ("سکه", "شیرخط"):
        await coin(update, context)
    elif cmd == "تاس":
        await dice(update, context, args)
    elif cmd == "انتخاب":
        await choice(update, context, args)
    elif cmd == "شیپ":
        await ship(update, context)
    elif cmd in ("ساخت", "ساخت‌تیم") and args and args[0] == "تیم":
        await create_squad(update, context, args[1:])
    elif cmd in ("تیم‌ها", "لیست‌تیم"):
        await squad_list(update, context)
    elif cmd in ("عضویت", "join"):
        await squad_join(update, context, args)
    elif cmd in ("تیم", "اطلاعات‌تیم"):
        await squad_info(update, context)
    elif cmd == "واریز":
        await squad_deposit(update, context, args)
    elif cmd == "باس":
        await boss_start(update, context, args)
    elif cmd == "ضربه":
        await boss_hit(update, context)
    elif cmd == "ادمین":
        await admin(update, context, args)
    elif cmd == "کد":
        await redeem(update, context, args)
    elif cmd in ("نظرسنجی", "پول"):
        await create_poll(update, context, args)
    elif cmd == "تبدیل":
        await msg.reply_text("قابلیت تبدیل ارز در نسخه بعدی اضافه می‌شود.")
    else:
        await msg.reply_text("❓ دستور ناشناخته است. پیو راهنما")


# ================= CALLBACKS =================

async def callbacks(update, context):
    query = update.callback_query
    await query.answer()

    if query.data.startswith("vote:"):
        await handle_vote(query)
        return

    uid = query.from_user.id
    register(uid, query.from_user.first_name)

    if query.data == "profile":
        await query.message.reply_text(await profile(update, context, uid))

    elif query.data == "wallet":
        await query.message.reply_text(await wallet(update, context, uid))

    elif query.data == "gifts":
        text = "🎁 هدیه‌ها\n\n"
        for key, item in GIFT_ITEMS.items():
            text += f"{key}: {item[0]} - {item[1]} GP\n"
        await query.message.reply_text(text)

    elif query.data == "shop":
        text = "🛒 فروشگاه\n\n"
        for key, item in SHOP.items():
            text += f"{item[0]}: {item[1]} GP\n"
        await query.message.reply_text(text)

    elif query.data == "games":
        await query.message.reply_text(
            "🎮 بازی‌ها:\n"
            "پیو سکه\nپیو تاس\nپیو فال\nپیو انتخاب A B"
        )

    elif query.data == "rank":
        await rank(update, context)

    elif query.data == "teams":
        await squad_list(update, context)

    elif query.data == "tasks":
        await tasks(update, context)


# ================= ERROR HANDLER =================

async def error_handler(update, context):
    log.exception("Bot error:", exc_info=context.error)


# ================= MAIN =================

def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN تنظیم نشده است.")

    if OWNER_ID <= 0:
        raise RuntimeError("OWNER_ID تنظیم نشده است.")

    init_db()

    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(callbacks))
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, route)
    )

    app.add_error_handler(error_handler)

    log.info("CAT BOT is running...")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
