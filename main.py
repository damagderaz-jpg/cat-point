
import os
import sqlite3
import random
import logging
import time
from datetime import datetime, date

from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup
)
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    ContextTypes
)

# ==================================================
# CAT BOT - CAT WORLD
# ==================================================

TOKEN = os.getenv("BOT_TOKEN", "")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))
DB = "cat_world.db"

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("CATBOT")

# ==================================================
# DATABASE
# ==================================================

def db():
    con = sqlite3.connect(DB, timeout=20)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


def init_db():
    con = db()

    con.executescript("""
    CREATE TABLE IF NOT EXISTS users(
        uid INTEGER PRIMARY KEY,
        name TEXT,
        coins INTEGER NOT NULL DEFAULT 100,
        bank INTEGER NOT NULL DEFAULT 0,
        xp INTEGER NOT NULL DEFAULT 0,
        level INTEGER NOT NULL DEFAULT 1,
        cat_name TEXT DEFAULT 'Mimi',
        cat_level INTEGER DEFAULT 1,
        happiness INTEGER DEFAULT 80,
        energy INTEGER DEFAULT 80,
        food INTEGER DEFAULT 5,
        home_level INTEGER DEFAULT 1,
        factory_level INTEGER DEFAULT 1,
        vip INTEGER DEFAULT 0,
        joined TEXT,
        daily TEXT DEFAULT '',
        work_time INTEGER DEFAULT 0,
        banned INTEGER DEFAULT 0
    );

    CREATE TABLE IF NOT EXISTS inventory(
        uid INTEGER,
        item TEXT,
        quantity INTEGER DEFAULT 0,
        PRIMARY KEY(uid,item),
        FOREIGN KEY(uid) REFERENCES users(uid)
    );

    CREATE TABLE IF NOT EXISTS friends(
        uid INTEGER,
        friend INTEGER,
        PRIMARY KEY(uid,friend)
    );

    CREATE TABLE IF NOT EXISTS transactions(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        uid INTEGER,
        amount INTEGER,
        reason TEXT,
        created TEXT
    );

    CREATE TABLE IF NOT EXISTS quests(
        uid INTEGER,
        quest TEXT,
        progress INTEGER DEFAULT 0,
        completed INTEGER DEFAULT 0,
        day TEXT,
        PRIMARY KEY(uid,quest,day)
    );

    CREATE TABLE IF NOT EXISTS collection(
        uid INTEGER,
        item TEXT,
        quantity INTEGER DEFAULT 0,
        PRIMARY KEY(uid,item)
    );

    CREATE TABLE IF NOT EXISTS settings(
        key TEXT PRIMARY KEY,
        value TEXT
    );
    """)

    con.commit()
    con.close()


def register(user):
    con = db()
    con.execute("""
        INSERT OR IGNORE INTO users(uid,name,joined)
        VALUES(?,?,?)
    """, (user.id, user.first_name or "Player",
          datetime.now().isoformat()))
    con.execute(
        "UPDATE users SET name=? WHERE uid=?",
        (user.first_name or "Player", user.id)
    )
    con.commit()
    con.close()


def get_user(uid):
    con = db()
    result = con.execute(
        "SELECT * FROM users WHERE uid=?", (uid,)
    ).fetchone()
    con.close()
    return result


def active(uid):
    u = get_user(uid)
    return u is not None and not u["banned"]


def transaction(uid, amount, reason):
    con = db()
    try:
        con.execute("BEGIN IMMEDIATE")
        user = con.execute(
            "SELECT coins FROM users WHERE uid=?", (uid,)
        ).fetchone()

        if not user or user["coins"] + amount < 0:
            con.rollback()
            return False

        con.execute(
            "UPDATE users SET coins=coins+? WHERE uid=?",
            (amount, uid)
        )
        con.execute("""
            INSERT INTO transactions(uid,amount,reason,created)
            VALUES(?,?,?,?)
        """, (uid, amount, reason, datetime.now().isoformat()))

        con.commit()
        return True
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def add_xp(uid, amount):
    con = db()
    con.execute("BEGIN IMMEDIATE")
    user = con.execute(
        "SELECT xp,level FROM users WHERE uid=?", (uid,)
    ).fetchone()

    if not user:
        con.rollback()
        con.close()
        return

    xp = user["xp"] + amount
    level = user["level"]

    while xp >= level * 100:
        xp -= level * 100
        level += 1
        con.execute(
            "UPDATE users SET coins=coins+50 WHERE uid=?", (uid,)
        )

    con.execute(
        "UPDATE users SET xp=?,level=? WHERE uid=?",
        (xp, level, uid)
    )
    con.commit()
    con.close()


def item_add(uid, item, amount):
    con = db()
    con.execute("""
        INSERT INTO inventory(uid,item,quantity)
        VALUES(?,?,?)
        ON CONFLICT(uid,item)
        DO UPDATE SET quantity=quantity+excluded.quantity
    """, (uid, item, amount))
    con.commit()
    con.close()


def item_count(uid, item):
    con = db()
    row = con.execute(
        "SELECT quantity FROM inventory WHERE uid=? AND item=?",
        (uid, item)
    ).fetchone()
    con.close()
    return row["quantity"] if row else 0


def collection_add(uid, item):
    con = db()
    con.execute("""
        INSERT INTO collection(uid,item,quantity)
        VALUES(?,?,1)
        ON CONFLICT(uid,item)
        DO UPDATE SET quantity=quantity+1
    """, (uid, item))
    con.commit()
    con.close()


def quest(uid, name, reward=20):
    today = date.today().isoformat()
    con = db()

    row = con.execute("""
        SELECT completed FROM quests
        WHERE uid=? AND quest=? AND day=?
    """, (uid, name, today)).fetchone()

    if row and row["completed"]:
        con.close()
        return False

    con.execute("""
        INSERT INTO quests(uid,quest,progress,completed,day)
        VALUES(?,?,1,1,?)
        ON CONFLICT(uid,quest,day)
        DO UPDATE SET progress=1,completed=1
    """, (uid, name, today))

    con.commit()
    con.close()

    transaction(uid, reward, "quest:" + name)
    add_xp(uid, 10)
    return True


# ==================================================
# KEYBOARDS
# ==================================================

def menu():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🌆 شهر", callback_data="city"),
            InlineKeyboardButton("🐱 گربه", callback_data="cat")
        ],
        [
            InlineKeyboardButton("👤 پروفایل", callback_data="profile"),
            InlineKeyboardButton("👛 کیف پول", callback_data="wallet")
        ],
        [
            InlineKeyboardButton("🏦 بانک", callback_data="bank"),
            InlineKeyboardButton("🏠 خانه", callback_data="home")
        ],
        [
            InlineKeyboardButton("🏭 کارخانه", callback_data="factory"),
            InlineKeyboardButton("🎣 ماهیگیری", callback_data="fish")
        ],
        [
            InlineKeyboardButton("🛒 بازار", callback_data="market"),
            InlineKeyboardButton("🎒 کلکسیون", callback_data="collection")
        ],
        [
            InlineKeyboardButton("👥 دوستان", callback_data="friends"),
            InlineKeyboardButton("📋 مأموریت", callback_data="quests")
        ],
        [
            InlineKeyboardButton("🎮 بازی", callback_data="game"),
            InlineKeyboardButton("💎 VIP", callback_data="vip")
        ],
        [
            InlineKeyboardButton("🏆 برترین‌ها", callback_data="top")
        ]
    ])


def back():
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("🏠 منوی اصلی", callback_data="menu")
    ]])


# ==================================================
# START
# ==================================================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    register(user)

    if not active(user.id):
        await update.message.reply_text("⛔ دسترسی شما محدود است.")
        return

    await update.message.reply_text(
        f"🐱 سلام {user.first_name}!\n\n"
        "به CAT WORLD خوش آمدی!\n"
        "اینجا شهر مجازی خودت را بساز.",
        reply_markup=menu()
    )


async def menu_command(update, context):
    if not active(update.effective_user.id):
        return
    await update.message.reply_text("🏠 منوی اصلی", reply_markup=menu())


# ==================================================
# PROFILE
# ==================================================

async def profile(update, context):
    u = get_user(update.effective_user.id)
    if not u:
        return

    await update.message.reply_text(
        f"👤 پروفایل {u['name']}\n\n"
        f"🪙 سکه: {u['coins']:,}\n"
        f"🏦 بانک: {u['bank']:,}\n"
        f"⭐ سطح: {u['level']}\n"
        f"✨ XP: {u['xp']}\n"
        f"🐱 گربه: {u['cat_name']}\n"
        f"💎 VIP: {'فعال' if u['vip'] else 'غیرفعال'}"
    )


async def rename(update, context):
    if not context.args:
        await update.message.reply_text("/rename اسم_گربه")
        return

    name = " ".join(context.args)
    if len(name) > 20:
        await update.message.reply_text("نام حداکثر ۲۰ حرف باشد.")
        return

    con = db()
    con.execute(
        "UPDATE users SET cat_name=? WHERE uid=?",
        (name, update.effective_user.id)
    )
    con.commit()
    con.close()
    await update.message.reply_text(f"🐱 نام گربه شد: {name}")


# ==================================================
# OWNER PANEL
# ==================================================

def owner(uid):
    return OWNER_ID != 0 and uid == OWNER_ID


async def admin(update, context):
    uid = update.effective_user.id

    if not owner(uid):
        await update.message.reply_text("⛔ دسترسی مالک لازم است.")
        return

    con = db()
    total = con.execute(
        "SELECT COUNT(*) FROM users"
    ).fetchone()[0]
    coins = con.execute(
        "SELECT COALESCE(SUM(coins),0) FROM users"
    ).fetchone()[0]
    banned = con.execute(
        "SELECT COUNT(*) FROM users WHERE banned=1"
    ).fetchone()[0]
    con.close()

    await update.message.reply_text(
        "👑 پنل مدیریت CAT BOT\n\n"
        f"👥 کاربران: {total}\n"
        f"🪙 مجموع سکه: {coins:,}\n"
        f"🚫 مسدودها: {banned}\n\n"
        "دستورات مالک:\n"
        "/mycoins مقدار\n"
        "/give آیدی مقدار\n"
        "/take آیدی مقدار\n"
        "/ban آیدی\n"
        "/unban آیدی\n"
        "/broadcast متن\n"
        "/stats"
    )


async def mycoins(update, context):
    uid = update.effective_user.id

    if not owner(uid):
        await update.message.reply_text("⛔ فقط مالک.")
        return

    if not context.args:
        u = get_user(uid)
        await update.message.reply_text(
            "👑 شارژ حساب مالک\n\n"
            f"موجودی: {u['coins']:,} سکه\n\n"
            "مثال:\n/mycoins 1000000"
        )
        return

    try:
        amount = int(context.args[0])
    except ValueError:
        await update.message.reply_text("عدد معتبر وارد کن.")
        return

    if not 0 < amount <= 10**12:
        await update.message.reply_text("مقدار نامعتبر است.")
        return

    transaction(uid, amount, "owner_mint")

    await update.message.reply_text(
        "👑 شارژ موفق!\n\n"
        f"🪙 اضافه شد: {amount:,}\n"
        f"💰 موجودی: {get_user(uid)['coins']:,}"
    )


async def give(update, context):
    if not owner(update.effective_user.id):
        return

    try:
        target = int(context.args[0])
        amount = int(context.args[1])
    except (ValueError, IndexError):
        await update.message.reply_text("/give USER_ID AMOUNT")
        return

    if amount <= 0 or amount > 10**9 or not get_user(target):
        await update.message.reply_text("اطلاعات نامعتبر است.")
        return

    if transaction(target, amount, "owner_gift"):
        await update.message.reply_text(
            f"✅ {amount:,} سکه به {target} داده شد."
        )


async def take(update, context):
    if not owner(update.effective_user.id):
        return

    try:
        target = int(context.args[0])
        amount = int(context.args[1])
    except (ValueError, IndexError):
        await update.message.reply_text("/take USER_ID AMOUNT")
        return

    if amount <= 0 or not get_user(target):
        await update.message.reply_text("اطلاعات نامعتبر است.")
        return

    if transaction(target, -amount, "owner_take"):
        await update.message.reply_text("✅ سکه‌ها کسر شدند.")
    else:
        await update.message.reply_text("موجودی کاربر کافی نیست.")


async def ban(update, context):
    if not owner(update.effective_user.id):
        return

    try:
        target = int(context.args[0])
    except (ValueError, IndexError):
        await update.message.reply_text("/ban USER_ID")
        return

    if target == OWNER_ID:
        return

    con = db()
    con.execute("UPDATE users SET banned=1 WHERE uid=?", (target,))
    con.commit()
    con.close()
    await update.message.reply_text("🚫 کاربر مسدود شد.")


async def unban(update, context):
    if not owner(update.effective_user.id):
        return

    try:
        target = int(context.args[0])
    except (ValueError, IndexError):
        await update.message.reply_text("/unban USER_ID")
        return

    con = db()
    con.execute("UPDATE users SET banned=0 WHERE uid=?", (target,))
    con.commit()
    con.close()
    await update.message.reply_text("✅ کاربر آزاد شد.")


async def stats(update, context):
    if not owner(update.effective_user.id):
        return

    con = db()
    total = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    coins = con.execute(
        "SELECT COALESCE(SUM(coins),0) FROM users"
    ).fetchone()[0]
    con.close()

    await update.message.reply_text(
        f"📊 آمار CAT BOT\n\n"
        f"👥 کاربران: {total}\n"
        f"🪙 سکه‌ها: {coins:,}"
    )


async def broadcast(update, context):
    if not owner(update.effective_user.id):
        return

    message = " ".join(context.args)
    if not message:
        await update.message.reply_text("/broadcast متن پیام")
        return

    con = db()
    users = con.execute(
        "SELECT uid FROM users WHERE banned=0"
    ).fetchall()
    con.close()

    sent = 0
    failed = 0

    for row in users:
        try:
            await context.bot.send_message(row["uid"], message)
            sent += 1
        except Exception:
            failed += 1

    await update.message.reply_text(
        f"📢 ارسال تمام شد\nموفق: {sent}\nناموفق: {failed}"
    )


# ==================================================
# BANK
# ==================================================

async def deposit(update, context):
    try:
        amount = int(context.args[0])
    except (ValueError, IndexError):
        await update.message.reply_text("/deposit مقدار")
        return

    if amount <= 0:
        return

    uid = update.effective_user.id
    con = db()
    con.execute("BEGIN IMMEDIATE")

    u = con.execute(
        "SELECT coins FROM users WHERE uid=?", (uid,)
    ).fetchone()

    if not u or u["coins"] < amount:
        con.rollback()
        con.close()
        await update.message.reply_text("❌ موجودی کافی نیست.")
        return

    con.execute(
        "UPDATE users SET coins=coins-?,bank=bank+? WHERE uid=?",
        (amount, amount, uid)
    )
    con.commit()
    con.close()
    await update.message.reply_text(f"🏦 {amount:,} سکه واریز شد.")


async def withdraw(update, context):
    try:
        amount = int(context.args[0])
    except (ValueError, IndexError):
        await update.message.reply_text("/withdraw مقدار")
        return

    if amount <= 0:
        return

    uid = update.effective_user.id
    con = db()
    con.execute("BEGIN IMMEDIATE")

    u = con.execute(
        "SELECT bank FROM users WHERE uid=?", (uid,)
    ).fetchone()

    if not u or u["bank"] < amount:
        con.rollback()
        con.close()
        await update.message.reply_text("❌ موجودی بانک کافی نیست.")
        return

    con.execute(
        "UPDATE users SET bank=bank-?,coins=coins+? WHERE uid=?",
        (amount, amount, uid)
    )
    con.commit()
    con.close()
    await update.message.reply_text(f"💰 {amount:,} سکه برداشت شد.")


async def transfer(update, context):
    try:
        target = int(context.args[0])
        amount = int(context.args[1])
    except (ValueError, IndexError):
        await update.message.reply_text("/transfer USER_ID AMOUNT")
        return

    uid = update.effective_user.id

    if target == uid or amount <= 0 or not get_user(target):
        await update.message.reply_text("اطلاعات نامعتبر است.")
        return

    con = db()
    con.execute("BEGIN IMMEDIATE")

    u = con.execute(
        "SELECT coins FROM users WHERE uid=?", (uid,)
    ).fetchone()

    if not u or u["coins"] < amount:
        con.rollback()
        con.close()
        await update.message.reply_text("❌ سکه کافی نیست.")
        return

    con.execute(
        "UPDATE users SET coins=coins-? WHERE uid=?",
        (amount, uid)
    )
    con.execute(
        "UPDATE users SET coins=coins+? WHERE uid=?",
        (amount, target)
    )

    con.execute("""
        INSERT INTO transactions(uid,amount,reason,created)
        VALUES(?,?,?,?)
    """, (uid, -amount, "transfer_out", datetime.now().isoformat()))

    con.execute("""
        INSERT INTO transactions(uid,amount,reason,created)
        VALUES(?,?,?,?)
    """, (target, amount, "transfer_in", datetime.now().isoformat()))

    con.commit()
    con.close()

    await update.message.reply_text(
        f"✅ {amount:,} سکه منتقل شد."
    )


# ==================================================
# ECONOMY
# ==================================================

async def daily(update, context):
    uid = update.effective_user.id
    u = get_user(uid)
    today = date.today().isoformat()

    if u["daily"] == today:
        await update.message.reply_text("⏳ جایزه امروز را گرفتی.")
        return

    reward = random.randint(100, 200)
    transaction(uid, reward, "daily")

    con = db()
    con.execute(
        "UPDATE users SET daily=? WHERE uid=?", (today, uid)
    )
    con.commit()
    con.close()

    add_xp(uid, 15)
    await update.message.reply_text(f"🎁 جایزه: {reward} سکه")


async def work(update, context):
    uid = update.effective_user.id
    u = get_user(uid)
    now = int(time.time())

    if now - u["work_time"] < 3600:
        await update.message.reply_text("⏳ یک ساعت دیگر امتحان کن.")
        return

    reward = random.randint(40, 100)
    transaction(uid, reward, "work")
    add_xp(uid, 10)

    con = db()
    con.execute(
        "UPDATE users SET work_time=? WHERE uid=?", (now, uid)
    )
    con.commit()
    con.close()

    await update.message.reply_text(f"💼 درآمدت: {reward} سکه")


# ==================================================
# CITY AND HOME
# ==================================================

async def city(update, context):
    await update.message.reply_text(
        "🌆 به CAT CITY خوش آمدی!\n\n"
        "🏦 بانک\n🏠 خانه\n🏭 کارخانه\n"
        "🎣 رودخانه\n🛒 بازار\n👥 محله دوستان",
        reply_markup=menu()
    )


async def upgrade_home(update, context):
    uid = update.effective_user.id
    u = get_user(uid)
    price = u["home_level"] * 300

    if not transaction(uid, -price, "home_upgrade"):
        await update.message.reply_text("❌ سکه کافی نداری.")
        return

    con = db()
    con.execute(
        "UPDATE users SET home_level=home_level+1 WHERE uid=?",
        (uid,)
    )
    con.commit()
    con.close()

    await update.message.reply_text(
        f"🏠 خانه ارتقا یافت!\nهزینه: {price} سکه"
    )


# ==================================================
# FACTORY
# ==================================================

async def factory(update, context):
    uid = update.effective_user.id
    u = get_user(uid)

    await update.message.reply_text(
        f"🏭 کارخانه CAT\n\n"
        f"سطح کارخانه: {u['factory_level']}\n"
        "برای تولید از دستور زیر استفاده کن:\n"
        "/produce"
    )


async def produce(update, context):
    uid = update.effective_user.id
    u = get_user(uid)

    if not transaction(uid, -30, "factory_material"):
        await update.message.reply_text("مواد اولیه کافی نیست.")
        return

    reward = 30 + u["factory_level"] * 25
    transaction(uid, reward, "factory_production")
    add_xp(uid, 15)

    await update.message.reply_text(
        f"🏭 تولید انجام شد!\n🪙 سود: {reward-30} سکه"
    )


async def upgrade_factory(update, context):
    uid = update.effective_user.id
    u = get_user(uid)
    price = u["factory_level"] * 500

    if not transaction(uid, -price, "factory_upgrade"):
        await update.message.reply_text("سکه کافی نیست.")
        return

    con = db()
    con.execute(
        "UPDATE users SET factory_level=factory_level+1 WHERE uid=?",
        (uid,)
    )
    con.commit()
    con.close()

    await update.message.reply_text("🏭 کارخانه ارتقا یافت!")


# ==================================================
# FISHING
# ==================================================

FISH = [
    ("🐟 ماهی معمولی", 20),
    ("🐠 ماهی رنگارنگ", 50),
    ("🐡 ماهی کمیاب", 100),
    ("🦈 ماهی افسانه‌ای", 250)
]


async def fishing(update, context):
    uid = update.effective_user.id
    u = get_user(uid)

    if u["energy"] < 10:
        await update.message.reply_text("⚡ انرژی کافی نداری.")
        return

    con = db()
    con.execute(
        "UPDATE users SET energy=energy-10 WHERE uid=?", (uid,)
    )
    con.commit()
    con.close()

    fish, value = random.choices(
        FISH, weights=[60, 25, 12, 3]
    )[0]

    collection_add(uid, fish)
    transaction(uid, value, "fishing")
    add_xp(uid, 10)

    await update.message.reply_text(
        f"🎣 صید موفق!\n\n"
        f"{fish}\n"
        f"🪙 ارزش: {value} سکه"
    )


# ==================================================
# MARKET
# ==================================================

SHOP = {
    "food": ("🍗 غذا", 30),
    "toy": ("🧶 اسباب‌بازی", 60),
    "bed": ("🛏 تخت گربه", 150),
    "crown": ("👑 تاج", 500)
}


async def market(update, context):
    msg = "🛒 بازار CAT\n\n"

    for key, (name, price) in SHOP.items():
        msg += f"{name}: {price} سکه\n"

    msg += "\nمثال:\n/buy food"
    await update.message.reply_text(msg)


async def buy(update, context):
    if not context.args or context.args[0] not in SHOP:
        await update.message.reply_text("/buy food")
        return

    key = context.args[0]
    name, price = SHOP[key]
    uid = update.effective_user.id

    if not transaction(uid, -price, "market:" + key):
        await update.message.reply_text("❌ سکه کافی نداری.")
        return

    item_add(uid, key, 1)
    await update.message.reply_text(f"✅ خرید شد: {name}")


# ==================================================
# COLLECTION
# ==================================================

async def collection(update, context):
    uid = update.effective_user.id
    con = db()
    rows = con.execute(
        "SELECT item,quantity FROM collection WHERE uid=?",
        (uid,)
    ).fetchall()
    con.close()

    if not rows:
        await update.message.reply_text("🎒 هنوز کلکسیونی نداری.")
        return

    msg = "🎒 کلکسیون شما\n\n"
    for row in rows:
        msg += f"{row['item']} × {row['quantity']}\n"

    await update.message.reply_text(msg)


# ==================================================
# FRIENDS
# ==================================================

async def add_friend(update, context):
    try:
        target = int(context.args[0])
    except (ValueError, IndexError):
        await update.message.reply_text("/friend USER_ID")
        return

    uid = update.effective_user.id

    if target == uid or not get_user(target):
        await update.message.reply_text("کاربر معتبر نیست.")
        return

    con = db()
    con.execute(
        "INSERT OR IGNORE INTO friends(uid,friend) VALUES(?,?)",
        (uid, target)
    )
    con.execute(
        "INSERT OR IGNORE INTO friends(uid,friend) VALUES(?,?)",
        (target, uid)
    )
    con.commit()
    con.close()

    await update.message.reply_text("👥 دوست اضافه شد!")


async def friends(update, context):
    uid = update.effective_user.id
    con = db()
    rows = con.execute(
        "SELECT friend FROM friends WHERE uid=?", (uid,)
    ).fetchall()
    con.close()

    if not rows:
        await update.message.reply_text("هنوز دوستی نداری.")
        return

    msg = "👥 دوستان شما\n\n"
    for row in rows:
        msg += f"• {row['friend']}\n"

    await update.message.reply_text(msg)


# ==================================================
# QUESTS
# ==================================================

async def missions(update, context):
    uid = update.effective_user.id
    today = date.today().isoformat()

    con = db()
    rows = con.execute(
        "SELECT quest,completed FROM quests WHERE uid=? AND day=?",
        (uid, today)
    ).fetchall()
    con.close()

    done = {r["quest"] for r in rows if r["completed"]}

    tasks = [
        ("daily", "🎁 جایزه روزانه"),
        ("fish", "🎣 ماهیگیری"),
        ("work", "💼 کار کردن")
    ]

    msg = "📋 مأموریت‌های روزانه\n\n"

    for key, title in tasks:
        status = "✅" if key in done else "⬜"
        msg += f"{status} {title}\n"

    msg += "\nپاداش هر مأموریت: ۲۰ سکه و ۱۰ XP"
    await update.message.reply_text(msg)


# ==================================================
# PREMIUM
# ==================================================

async def vip(update, context):
    uid = update.effective_user.id
    u = get_user(uid)

    if u["vip"]:
        await update.message.reply_text("💎 VIP شما فعال است.")
        return

    await update.message.reply_text(
        "💎 CAT VIP\n\n"
        "مزایای VIP:\n"
        "⭐ نشان ویژه\n"
        "🎁 پاداش بیشتر در آینده\n"
        "👑 ظاهر اختصاصی\n\n"
        "فعال‌سازی آزمایشی با دستور مالک انجام می‌شود."
    )


async def setvip(update, context):
    if not owner(update.effective_user.id):
        return

    try:
        target = int(context.args[0])
    except (ValueError, IndexError):
        await update.message.reply_text("/setvip USER_ID")
        return

    con = db()
    con.execute("UPDATE users SET vip=1 WHERE uid=?", (target,))
    con.commit()
    con.close()

    await update.message.reply_text("💎 VIP فعال شد.")


# ==================================================
# TOP
# ==================================================

async def top(update, context):
    con = db()
    rows = con.execute("""
        SELECT name,level,coins
        FROM users WHERE banned=0
        ORDER BY level DESC,coins DESC LIMIT 10
    """).fetchall()
    con.close()

    msg = "🏆 برترین بازیکنان CAT\n\n"

    for i, row in enumerate(rows, 1):
        msg += (
            f"{i}. {row['name']} "
            f"| سطح {row['level']} "
            f"| 🪙 {row['coins']:,}\n"
        )

    await update.message.reply_text(msg)


# ==================================================
# CALLBACKS
# ==================================================

async def callback(update, context):
    q = update.callback_query
    await q.answer()

    uid = q.from_user.id
    register(q.from_user)

    if not active(uid):
        await q.edit_message_text("⛔ دسترسی محدود است.")
        return

    data = q.data

    actions = {
        "menu": ("🏠 منوی اصلی", menu()),
        "city": ("🌆 CAT CITY\n\nبه شهر مجازی خوش آمدی!", menu()),
        "cat": ("🐱 گربه شما\n\nبرای تغییر نام: /rename اسم", back()),
        "profile": ("👤 برای پروفایل از /profile استفاده کن.", back()),
        "wallet": ("👛 کیف پول\n/balance", back()),
        "bank": ("🏦 بانک\n/deposit مقدار\n/withdraw مقدار", back()),
        "home": ("🏠 خانه\n/upgradehome", back()),
        "factory": ("🏭 کارخانه\n/produce\n/upgradefactory", back()),
        "fish": ("🎣 برای ماهیگیری /fish را بزن.", back()),
        "market": ("🛒 بازار\n/buy food", back()),
        "collection": ("🎒 کلکسیون\n/collection", back()),
        "friends": ("👥 دوستان\n/friend USER_ID\n/friends", back()),
        "quests": ("📋 مأموریت‌ها\n/missions", back()),
        "vip": ("💎 امکانات VIP\n/vip", back()),
        "top": ("🏆 رتبه‌بندی\n/top", back()),
        "game": ("🎮 بازی\n/play", back())
    }

    if data in actions:
        msg, keyboard = actions[data]
        await q.edit_message_text(msg, reply_markup=keyboard)


# ==================================================
# BASIC COMMANDS
# ==================================================

async def balance(update, context):
    u = get_user(update.effective_user.id)
    if u:
        await update.message.reply_text(
            f"👛 کیف پول\n🪙 {u['coins']:,}\n🏦 بانک: {u['bank']:,}"
        )


async def play(update, context):
    uid = update.effective_user.id
    number = random.randint(1, 3)
    context.user_data["number"] = number

    await update.message.reply_text(
        "🎮 حدس عدد را شروع کن:",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton(str(i), callback_data=f"number_{i}")
            for i in range(1, 4)
        ]])
    )


async def game_callback(update, context):
    q = update.callback_query
    await q.answer()

    if not q.data.startswith("number_"):
        return

    answer = context.user_data.pop("number", None)
    if answer is None:
        await q.edit_message_text("بازی تمام شده؛ دوباره /play را بزن.")
        return

    guess = int(q.data.split("_")[1])

    if guess == answer:
        transaction(q.from_user.id, 50, "game_win")
        add_xp(q.from_user.id, 20)
        msg = "🎉 برنده شدی! ۵۰ سکه گرفتی."
    else:
        msg = f"جواب {answer} بود. دوباره تلاش کن!"

    await q.edit_message_text(msg)


# ==================================================
# ERROR HANDLER
# ==================================================

async def error_handler(update, context):
    log.error("Bot error: %s", context.error)


# ==================================================
# MAIN
# ==================================================

def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN تنظیم نشده است.")

    if OWNER_ID <= 0:
        raise RuntimeError("OWNER_ID تنظیم نشده است.")

    init_db()

    app = Application.builder().token(TOKEN).build()

    commands = {
        "start": start,
        "menu": menu_command,
        "profile": profile,
        "rename": rename,
        "admin": admin,
        "mycoins": mycoins,
        "give": give,
        "take": take,
        "ban": ban,
        "unban": unban,
        "stats": stats,
        "broadcast": broadcast,
        "deposit": deposit,
        "withdraw": withdraw,
        "transfer": transfer,
        "daily": daily,
        "work": work,
        "upgradehome": upgrade_home,
        "factory": factory,
        "produce": produce,
        "upgradefactory": upgrade_factory,
        "fish": fishing,
        "market": market,
        "buy": buy,
        "collection": collection,
        "friend": add_friend,
        "friends": friends,
        "missions": missions,
        "vip": vip,
        "setvip": setvip,
        "top": top,
        "balance": balance,
        "play": play
    }

    for name, handler in commands.items():
        app.add_handler(CommandHandler(name, handler))

    app.add_handler(CallbackQueryHandler(game_callback, pattern=r"^number_"))
    app.add_handler(CallbackQueryHandler(callback))

    app.add_error_handler(error_handler)

    print("CAT WORLD STARTED!")
    app.run_polling()


if __name__ == "__main__":
    main()
