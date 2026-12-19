
import os
import sqlite3
import logging
import random
from datetime import datetime, date

from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup
)
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    ContextTypes
)

# ================= CONFIG =================

TOKEN = os.getenv("BOT_TOKEN", "")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))
DB = "cat_bot.db"

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("CATBOT")

# ================= GIFTS =================

GIFTS = {
    "cat": {
        "name": "🐱 کت معمولی",
        "price": 50,
        "points": 5
    },
    "cute": {
        "name": "😻 کت ناز",
        "price": 100,
        "points": 10
    },
    "gold": {
        "name": "🐈 کت طلایی",
        "price": 250,
        "points": 25
    },
    "royal": {
        "name": "👑 کت سلطنتی",
        "price": 500,
        "points": 50
    },
    "diamond": {
        "name": "💎 کت الماسی",
        "price": 1000,
        "points": 100
    }
}

# ================= DATABASE =================

def connect():
    db = sqlite3.connect(DB)
    db.row_factory = sqlite3.Row
    return db


def init_db():
    db = connect()
    db.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            username TEXT,
            name TEXT,
            coins INTEGER DEFAULT 100,
            points INTEGER DEFAULT 0,
            level INTEGER DEFAULT 1,
            joined TEXT,
            daily TEXT DEFAULT '',
            banned INTEGER DEFAULT 0
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS gifts_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sender INTEGER,
            receiver INTEGER,
            gift TEXT,
            points INTEGER,
            created TEXT
        )
    """)
    db.commit()
    db.close()


def register(user):
    db = connect()
    db.execute("""
        INSERT INTO users (id, username, name, joined)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
        username=excluded.username,
        name=excluded.name
    """, (
        user.id,
        user.username or "",
        user.first_name or "Cat",
        date.today().isoformat()
    ))
    db.commit()
    db.close()


def get_user(uid):
    db = connect()
    user = db.execute(
        "SELECT * FROM users WHERE id=?", (uid,)
    ).fetchone()
    db.close()
    return user


def change_coins(uid, amount):
    db = connect()
    db.execute(
        "UPDATE users SET coins=coins+? WHERE id=?",
        (amount, uid)
    )
    db.commit()
    db.close()


def change_points(uid, amount):
    db = connect()
    db.execute(
        "UPDATE users SET points=points+? WHERE id=?",
        (amount, uid)
    )
    db.commit()
    db.close()


def is_banned(uid):
    user = get_user(uid)
    return bool(user and user["banned"])


def owner(uid):
    return uid == OWNER_ID


# ================= MENUS =================

def main_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("👤 پروفایل", callback_data="profile"),
            InlineKeyboardButton("💰 کیف پول", callback_data="wallet")
        ],
        [
            InlineKeyboardButton("🎁 گیفت‌ها", callback_data="gifts"),
            InlineKeyboardButton("🛍 فروشگاه", callback_data="shop")
        ],
        [
            InlineKeyboardButton("🏆 رتبه‌بندی", callback_data="top"),
            InlineKeyboardButton("🐱 گربه من", callback_data="mycat")
        ],
        [
            InlineKeyboardButton("🎯 جایزه روزانه", callback_data="daily"),
            InlineKeyboardButton("📜 راهنما", callback_data="help")
        ],
        [
            InlineKeyboardButton("👑 پنل مدیریت", callback_data="admin")
        ]
    ])


def back_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔙 بازگشت", callback_data="home")]
    ])


# ================= START =================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    register(user)

    if is_banned(user.id):
        await update.message.reply_text("🚫 حساب شما مسدود شده است.")
        return

    await update.message.reply_text(
        f"😻 سلام {user.first_name}!\n\n"
        "به دنیای CAT BOT خوش اومدی!\n"
        "اینجا می‌تونی گیفت بفرستی، پوینت جمع کنی "
        "و با بقیه رقابت کنی. 🐾",
        reply_markup=main_keyboard()
    )


# ================= PROFILE =================

async def profile(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    user = get_user(uid)

    if not user:
        return

    text = (
        "👤 پروفایل شما\n\n"
        f"🐱 نام: {user['name']}\n"
        f"🆔 آیدی: {uid}\n"
        f"💰 سکه: {user['coins']}\n"
        f"⭐ پوینت: {user['points']}\n"
        f"🏅 سطح: {user['level']}\n"
        f"📅 عضویت: {user['joined']}"
    )

    await update.message.reply_text(text)


# ================= WALLET =================

async def wallet(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = get_user(update.effective_user.id)

    await update.message.reply_text(
        "💰 کیف پول CAT\n\n"
        f"🪙 سکه‌ها: {user['coins']}\n"
        f"⭐ پوینت‌ها: {user['points']}"
    )


# ================= SHOP =================

async def shop(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = "🛍 فروشگاه گیفت CAT\n\n"

    for key, gift in GIFTS.items():
        text += (
            f"{gift['name']}\n"
            f"💰 قیمت: {gift['price']} سکه\n"
            f"⭐ امتیاز گیرنده: {gift['points']}\n"
            f"دستور خرید و ارسال: /cat @username {key}\n\n"
        )

    await update.message.reply_text(text)


# ================= SEND CAT =================

async def send_cat(update: Update, context: ContextTypes.DEFAULT_TYPE):
    sender = update.effective_user
    register(sender)

    if is_banned(sender.id):
        return

    if len(context.args) != 2:
        await update.message.reply_text(
            "🐱 روش ارسال کت:\n"
            "/cat @username cat\n\n"
            "انواع کت:\n"
            "cat / cute / gold / royal / diamond"
        )
        return

    target_name = context.args[0].replace("@", "").lower()
    gift_key = context.args[1].lower()

    if gift_key not in GIFTS:
        await update.message.reply_text("❌ این گیفت وجود ندارد.")
        return

    if not target_name:
        return

    db = connect()
    receiver = db.execute(
        "SELECT * FROM users WHERE LOWER(username)=?",
        (target_name,)
    ).fetchone()

    if not receiver:
        db.close()
        await update.message.reply_text(
            "❌ کاربر پیدا نشد.\n"
            "گیرنده باید حداقل یک بار بات را /start کرده باشد."
        )
        return

    if receiver["id"] == sender.id:
        db.close()
        await update.message.reply_text("❌ نمی‌تونی به خودت کت بدی!")
        return

    if receiver["banned"]:
        db.close()
        await update.message.reply_text("❌ این کاربر مسدود شده است.")
        return

    gift = GIFTS[gift_key]
    sender_data = db.execute(
        "SELECT coins FROM users WHERE id=?", (sender.id,)
    ).fetchone()

    if not sender_data or sender_data["coins"] < gift["price"]:
        db.close()
        await update.message.reply_text("❌ سکه کافی نداری!")
        return

    # Atomic purchase + points + history
    try:
        db.execute("BEGIN IMMEDIATE")

        db.execute(
            "UPDATE users SET coins=coins-? WHERE id=?",
            (gift["price"], sender.id)
        )

        db.execute(
            "UPDATE users SET points=points+? WHERE id=?",
            (gift["points"], receiver["id"])
        )

        db.execute("""
            INSERT INTO gifts_history
            (sender, receiver, gift, points, created)
            VALUES (?, ?, ?, ?, ?)
        """, (
            sender.id,
            receiver["id"],
            gift_key,
            gift["points"],
            datetime.now().isoformat()
        ))

        db.commit()

    except Exception:
        db.rollback()
        db.close()
        await update.message.reply_text("❌ ارسال گیفت ناموفق بود.")
        return

    db.close()

    await update.message.reply_text(
        f"🎁 گیفت با موفقیت ارسال شد!\n\n"
        f"🐱 گیفت: {gift['name']}\n"
        f"👤 گیرنده: @{target_name}\n"
        f"⭐ پوینت دریافتی گیرنده: +{gift['points']}"
    )

    try:
        await context.bot.send_message(
            chat_id=receiver["id"],
            text=(
                "🎉 یک گیفت جدید دریافت کردی!\n\n"
                f"🎁 هدیه: {gift['name']}\n"
                f"⭐ پوینت دریافت‌شده: +{gift['points']}\n"
                f"🐱 فرستنده: {sender.first_name}"
            )
        )
    except Exception:
        pass


# ================= DAILY =================

async def daily(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    db = connect()

    user = db.execute(
        "SELECT daily FROM users WHERE id=?", (uid,)
    ).fetchone()

    today = date.today().isoformat()

    if user["daily"] == today:
        db.close()
        await update.message.reply_text(
            "⏳ جایزه امروزت رو قبلاً گرفتی!"
        )
        return

    reward = 100

    db.execute(
        "UPDATE users SET coins=coins+?, daily=? WHERE id=?",
        (reward, today, uid)
    )
    db.commit()
    db.close()

    await update.message.reply_text(
        f"🎉 جایزه روزانه دریافت شد!\n🪙 +{reward} سکه"
    )


# ================= LEADERBOARD =================

async def top(update: Update, context: ContextTypes.DEFAULT_TYPE):
    db = connect()
    users = db.execute("""
        SELECT name, points FROM users
        ORDER BY points DESC LIMIT 10
    """).fetchall()
    db.close()

    text = "🏆 برترین کاربران CAT\n\n"

    for i, user in enumerate(users, 1):
        text += f"{i}. {user['name']} — ⭐ {user['points']}\n"

    await update.message.reply_text(text)


# ================= GIFT HISTORY =================

async def history(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    db = connect()

    rows = db.execute("""
        SELECT sender, receiver, gift, points, created
        FROM gifts_history
        WHERE sender=? OR receiver=?
        ORDER BY id DESC LIMIT 15
    """, (uid, uid)).fetchall()

    db.close()

    if not rows:
        await update.message.reply_text("📭 هنوز گیفتی ثبت نشده.")
        return

    text = "📜 تاریخچه گیفت‌ها\n\n"

    for row in rows:
        gift = GIFTS.get(row["gift"], {}).get("name", row["gift"])
        direction = "ارسال کردی" if row["sender"] == uid else "دریافت کردی"
        text += f"{gift} — {direction} — ⭐ {row['points']} پوینت\n"

    await update.message.reply_text(text)


# ================= ADMIN =================

async def admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id

    if not owner(uid):
        await update.message.reply_text("⛔ دسترسی ندارید.")
        return

    db = connect()
    count = db.execute(
        "SELECT COUNT(*) FROM users"
    ).fetchone()[0]
    coins = db.execute(
        "SELECT SUM(coins) FROM users"
    ).fetchone()[0] or 0
    points = db.execute(
        "SELECT SUM(points) FROM users"
    ).fetchone()[0] or 0
    db.close()

    await update.message.reply_text(
        "👑 پنل مدیریت CAT BOT\n\n"
        f"👥 کاربران: {count}\n"
        f"🪙 مجموع سکه‌ها: {coins}\n"
        f"⭐ مجموع پوینت‌ها: {points}\n\n"
        "دستورات مدیریت:\n"
        "/givecoins USER_ID AMOUNT\n"
        "/givepoints USER_ID AMOUNT\n"
        "/takecoins USER_ID AMOUNT\n"
        "/ban USER_ID\n"
        "/unban USER_ID"
    )


async def givecoins(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not owner(update.effective_user.id):
        return

    if len(context.args) != 2:
        await update.message.reply_text(
            "/givecoins USER_ID AMOUNT"
        )
        return

    try:
        uid, amount = map(int, context.args)
        if amount <= 0:
            raise ValueError()
    except ValueError:
        await update.message.reply_text("❌ اطلاعات نامعتبر است.")
        return

    if not get_user(uid):
        await update.message.reply_text("❌ کاربر پیدا نشد.")
        return

    change_coins(uid, amount)
    await update.message.reply_text(
        f"✅ {amount} سکه به کاربر {uid} اضافه شد."
    )


async def givepoints(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not owner(update.effective_user.id):
        return

    if len(context.args) != 2:
        await update.message.reply_text(
            "/givepoints USER_ID AMOUNT"
        )
        return

    try:
        uid, amount = map(int, context.args)
        if amount <= 0:
            raise ValueError()
    except ValueError:
        await update.message.reply_text("❌ اطلاعات نامعتبر است.")
        return

    if not get_user(uid):
        await update.message.reply_text("❌ کاربر پیدا نشد.")
        return

    change_points(uid, amount)
    await update.message.reply_text(
        f"✅ {amount} پوینت به کاربر {uid} اضافه شد."
    )


async def takecoins(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not owner(update.effective_user.id):
        return

    if len(context.args) != 2:
        await update.message.reply_text(
            "/takecoins USER_ID AMOUNT"
        )
        return

    try:
        uid, amount = map(int, context.args)
        if amount <= 0:
            raise ValueError()
    except ValueError:
        await update.message.reply_text("❌ اطلاعات نامعتبر است.")
        return

    user = get_user(uid)
    if not user or user["coins"] < amount:
        await update.message.reply_text("❌ کاربر پیدا نشد یا سکه کافی ندارد.")
        return

    change_coins(uid, -amount)
    await update.message.reply_text("✅ سکه‌ها کم شدند.")


async def ban_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not owner(update.effective_user.id):
        return

    if len(context.args) != 1:
        await update.message.reply_text("/ban USER_ID")
        return

    try:
        uid = int(context.args[0])
    except ValueError:
        await update.message.reply_text("❌ آیدی نامعتبر است.")
        return

    db = connect()
    db.execute("UPDATE users SET banned=1 WHERE id=?", (uid,))
    db.commit()
    db.close()
    await update.message.reply_text("🚫 کاربر مسدود شد.")


async def unban_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not owner(update.effective_user.id):
        return

    if len(context.args) != 1:
        await update.message.reply_text("/unban USER_ID")
        return

    try:
        uid = int(context.args[0])
    except ValueError:
        await update.message.reply_text("❌ آیدی نامعتبر است.")
        return

    db = connect()
    db.execute("UPDATE users SET banned=0 WHERE id=?", (uid,))
    db.commit()
    db.close()
    await update.message.reply_text("✅ کاربر رفع مسدودی شد.")


# ================= CALLBACKS =================

async def buttons(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    uid = query.from_user.id
    register(query.from_user)

    if is_banned(uid):
        await query.edit_message_text("🚫 حساب شما مسدود شده است.")
        return

    data = query.data
    user = get_user(uid)

    if data == "home":
        await query.edit_message_text(
            "😻 به منوی اصلی CAT BOT خوش اومدی!",
            reply_markup=main_keyboard()
        )

    elif data == "profile":
        await query.edit_message_text(
            f"👤 پروفایل\n\n"
            f"🐱 {user['name']}\n"
            f"🪙 سکه: {user['coins']}\n"
            f"⭐ پوینت: {user['points']}\n"
            f"🏅 سطح: {user['level']}",
            reply_markup=back_keyboard()
        )

    elif data == "wallet":
        await query.edit_message_text(
            f"💰 کیف پول\n\n"
            f"🪙 سکه: {user['coins']}\n"
            f"⭐ پوینت: {user['points']}",
            reply_markup=back_keyboard()
        )

    elif data == "shop" or data == "gifts":
        text = "🎁 فروشگاه گیفت‌ها\n\n"
        for key, gift in GIFTS.items():
            text += (
                f"{gift['name']}\n"
                f"💰 {gift['price']} سکه | "
                f"⭐ {gift['points']} پوینت برای گیرنده\n"
                f"دستور: /cat @username {key}\n\n"
            )
        await query.edit_message_text(
            text, reply_markup=back_keyboard()
        )

    elif data == "top":
        db = connect()
        users = db.execute("""
            SELECT name, points FROM users
            ORDER BY points DESC LIMIT 10
        """).fetchall()
        db.close()

        text = "🏆 رتبه‌بندی CAT\n\n"
        for i, u in enumerate(users, 1):
            text += f"{i}. {u['name']} — ⭐ {u['points']}\n"

        await query.edit_message_text(
            text, reply_markup=back_keyboard()
        )

    elif data == "mycat":
        await query.edit_message_text(
            "🐱 گربه شخصی تو!\n\n"
            "گربه‌ات با جمع‌کردن پوینت و دریافت گیفت معروف‌تر می‌شه.\n"
            "⭐ پوینت فعلی: " + str(user["points"]),
            reply_markup=back_keyboard()
        )

    elif data == "daily":
        today = date.today().isoformat()
        if user["daily"] == today:
            msg = "⏳ جایزه امروزت رو گرفتی!"
        else:
            change_coins(uid, 100)
            db = connect()
            db.execute(
                "UPDATE users SET daily=? WHERE id=?",
                (today, uid)
            )
            db.commit()
            db.close()
            msg = "🎉 +100 سکه دریافت کردی!"

        await query.edit_message_text(
            msg, reply_markup=back_keyboard()
        )

    elif data == "help":
        await query.edit_message_text(
            "📜 راهنمای CAT BOT\n\n"
            "/start - منوی اصلی\n"
            "/cat @username cat - ارسال کت\n"
            "/shop - فروشگاه\n"
            "/wallet - کیف پول\n"
            "/profile - پروفایل\n"
            "/top - رتبه‌بندی\n"
            "/history - تاریخچه گیفت‌ها\n"
            "/daily - جایزه روزانه",
            reply_markup=back_keyboard()
        )

    elif data == "admin":
        if not owner(uid):
            await query.edit_message_text(
                "⛔ این بخش مخصوص مالک بات است."
            )
            return

        await query.edit_message_text(
            "👑 پنل مدیریت\n\n"
            "/admin\n"
            "/givecoins USER_ID AMOUNT\n"
            "/givepoints USER_ID AMOUNT\n"
            "/takecoins USER_ID AMOUNT\n"
            "/ban USER_ID\n"
            "/unban USER_ID",
            reply_markup=back_keyboard()
        )


# ================= MAIN =================

def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN تنظیم نشده است.")

    if OWNER_ID == 0:
        raise RuntimeError("OWNER_ID تنظیم نشده است.")

    init_db()

    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("profile", profile))
    app.add_handler(CommandHandler("wallet", wallet))
    app.add_handler(CommandHandler("shop", shop))
    app.add_handler(CommandHandler("cat", send_cat))
    app.add_handler(CommandHandler("daily", daily))
    app.add_handler(CommandHandler("top", top))
    app.add_handler(CommandHandler("history", history))

    app.add_handler(CommandHandler("admin", admin))
    app.add_handler(CommandHandler("givecoins", givecoins))
    app.add_handler(CommandHandler("givepoints", givepoints))
    app.add_handler(CommandHandler("takecoins", takecoins))
    app.add_handler(CommandHandler("ban", ban_user))
    app.add_handler(CommandHandler("unban", unban_user))

    app.add_handler(CallbackQueryHandler(buttons))

    print("CAT BOT is running...")
    app.run_polling()


if __name__ == "__main__":
    main()
