import os
import sqlite3
import random
import logging
from datetime import datetime, date

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup
)
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters
)

# ================= CONFIG =================

TOKEN = os.getenv("BOT_TOKEN", "")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))
DB = "cat_world.db"

logging.basicConfig(level=logging.INFO)

# ================= DATABASE =================

def connect():
    return sqlite3.connect(DB)

def init_db():
    db = connect()
    c = db.cursor()

    c.execute("""
    CREATE TABLE IF NOT EXISTS users(
        uid INTEGER PRIMARY KEY,
        name TEXT,
        coins INTEGER DEFAULT 100,
        xp INTEGER DEFAULT 0,
        level INTEGER DEFAULT 1,
        cat_name TEXT DEFAULT 'Mimi',
        cat_level INTEGER DEFAULT 1,
        food INTEGER DEFAULT 5,
        energy INTEGER DEFAULT 100,
        happiness INTEGER DEFAULT 100,
        last_daily TEXT DEFAULT '',
        joined TEXT
    )
    """)

    db.commit()
    db.close()

def get_user(uid):
    db = connect()
    c = db.cursor()
    c.execute("SELECT * FROM users WHERE uid=?", (uid,))
    user = c.fetchone()
    db.close()
    return user

def create_user(uid, name):
    db = connect()
    c = db.cursor()
    c.execute(
        "INSERT OR IGNORE INTO users(uid,name,joined) VALUES(?,?,?)",
        (uid, name, datetime.now().isoformat())
    )
    db.commit()
    db.close()

def update(uid, field, value):
    allowed = {
        "coins", "xp", "level", "food",
        "energy", "happiness", "cat_level", "cat_name"
    }
    if field not in allowed:
        return

    db = connect()
    c = db.cursor()
    c.execute(f"UPDATE users SET {field}=? WHERE uid=?", (value, uid))
    db.commit()
    db.close()

def add_coins(uid, amount):
    user = get_user(uid)
    if user:
        update(uid, "coins", max(0, user[2] + amount))

def add_xp(uid, amount):
    user = get_user(uid)
    if not user:
        return

    xp = user[3] + amount
    level = user[4]

    while xp >= level * 100:
        xp -= level * 100
        level += 1
        add_coins(uid, 50)

    update(uid, "xp", xp)
    update(uid, "level", level)

# ================= MENUS =================

def main_menu():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🐱 گربه من", callback_data="cat"),
            InlineKeyboardButton("👤 پروفایل", callback_data="profile")
        ],
        [
            InlineKeyboardButton("💰 کیف پول", callback_data="wallet"),
            InlineKeyboardButton("🏪 فروشگاه", callback_data="shop")
        ],
        [
            InlineKeyboardButton("🎮 بازی", callback_data="game"),
            InlineKeyboardButton("🎁 جایزه روزانه", callback_data="daily")
        ],
        [
            InlineKeyboardButton("🏆 رتبه‌بندی", callback_data="rank"),
            InlineKeyboardButton("📜 مأموریت‌ها", callback_data="missions")
        ],
        [
            InlineKeyboardButton("ℹ️ راهنما", callback_data="help")
        ]
    ])

# ================= START =================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    create_user(user.id, user.first_name)

    await update.message.reply_text(
        f"🐱 سلام {user.first_name}!\n\n"
        "به دنیای CAT WORLD خوش اومدی!\n"
        "اینجا می‌تونی گربه خودت رو پرورش بدی.",
        reply_markup=main_menu()
    )

# ================= CALLBACKS =================

async def callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()

    uid = q.from_user.id
    user = get_user(uid)

    if not user:
        create_user(uid, q.from_user.first_name)
        user = get_user(uid)

    coins = user[2]
    xp = user[3]
    level = user[4]

    if q.data == "home":
        await q.edit_message_text(
            "🐱 به CAT WORLD خوش آمدی!",
            reply_markup=main_menu()
        )

    elif q.data == "cat":
        await q.edit_message_text(
            f"🐱 گربه تو: {user[5]}\n"
            f"⭐ سطح گربه: {user[6]}\n"
            f"🍗 غذا: {user[7]}\n"
            f"⚡ انرژی: {user[8]}\n"
            f"❤️ خوشحالی: {user[9]}",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🍗 غذا دادن", callback_data="feed")],
                [InlineKeyboardButton("🎾 بازی با گربه", callback_data="playcat")],
                [InlineKeyboardButton("🔙 بازگشت", callback_data="home")]
            ])
        )

    elif q.data == "feed":
        if user[7] <= 0:
            msg = "❌ غذای کافی نداری!"
        else:
            update(uid, "food", user[7] - 1)
            update(uid, "happiness", min(100, user[9] + 10))
            msg = "😻 گربه‌ات غذا خورد!"

        await q.edit_message_text(msg, reply_markup=main_menu())

    elif q.data == "playcat":
        update(uid, "energy", max(0, user[8] - 10))
        update(uid, "happiness", min(100, user[9] + 15))
        add_xp(uid, 10)

        await q.edit_message_text(
            "🎾 با گربه‌ات بازی کردی!\n+10 XP",
            reply_markup=main_menu()
        )

    elif q.data == "profile":
        await q.edit_message_text(
            f"👤 پروفایل {user[1]}\n\n"
            f"⭐ سطح: {level}\n"
            f"✨ XP: {xp}\n"
            f"💰 سکه: {coins}\n"
            f"🐱 گربه: {user[5]}",
            reply_markup=main_menu()
        )

    elif q.data == "wallet":
        await q.edit_message_text(
            f"💰 کیف پول CAT\n\n"
            f"موجودی: {coins} سکه",
            reply_markup=main_menu()
        )

    elif q.data == "shop":
        await q.edit_message_text(
            "🏪 فروشگاه CAT\n\n"
            "🍗 غذا: 20 سکه\n"
            "⭐ ارتقای گربه: 200 سکه",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🍗 خرید غذا", callback_data="buyfood")],
                [InlineKeyboardButton("⭐ ارتقای گربه", callback_data="upgrade")],
                [InlineKeyboardButton("🔙 بازگشت", callback_data="home")]
            ])
        )

    elif q.data == "buyfood":
        if coins < 20:
            msg = "❌ سکه کافی نداری."
        else:
            add_coins(uid, -20)
            update(uid, "food", user[7] + 5)
            msg = "✅ پنج غذا خریدی!"

        await q.edit_message_text(msg, reply_markup=main_menu())

    elif q.data == "upgrade":
        if coins < 200:
            msg = "❌ سکه کافی نداری."
        else:
            add_coins(uid, -200)
            update(uid, "cat_level", user[6] + 1)
            msg = "⭐ گربه‌ات ارتقا پیدا کرد!"

        await q.edit_message_text(msg, reply_markup=main_menu())

    elif q.data == "daily":
        today = date.today().isoformat()

        if user[10] == today:
            msg = "⏳ جایزه امروزت رو قبلاً گرفتی."
        else:
            add_coins(uid, 100)
            db = connect()
            db.execute(
                "UPDATE users SET last_daily=? WHERE uid=?",
                (today, uid)
            )
            db.commit()
            db.close()
            msg = "🎁 جایزه روزانه دریافت شد!\n+100 سکه"

        await q.edit_message_text(msg, reply_markup=main_menu())

    elif q.data == "game":
        number = random.randint(1, 3)
        context.user_data["game_number"] = number

        await q.edit_message_text(
            "🎮 بازی حدس عدد\n\n"
            "یک عدد بین ۱ تا ۳ انتخاب کن:",
            reply_markup=InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("۱", callback_data="guess_1"),
                    InlineKeyboardButton("۲", callback_data="guess_2"),
                    InlineKeyboardButton("۳", callback_data="guess_3")
                ],
                [InlineKeyboardButton("🔙 بازگشت", callback_data="home")]
            ])
        )

    elif q.data.startswith("guess_"):
        guess = int(q.data.split("_")[1])
        answer = context.user_data.pop("game_number", None)

        if answer is None:
            msg = "این بازی تمام شده؛ دوباره شروع کن."
        elif guess == answer:
            add_coins(uid, 50)
            add_xp(uid, 20)
            msg = "🎉 آفرین! برنده شدی!\n+50 سکه و +20 XP"
        else:
            msg = f"😺 این بار نشد! جواب {answer} بود."

        await q.edit_message_text(msg, reply_markup=main_menu())

    elif q.data == "missions":
        await q.edit_message_text(
            "📜 مأموریت‌های روزانه\n\n"
            "🎾 با گربه بازی کن: +10 XP\n"
            "🎁 جایزه روزانه: +100 سکه\n"
            "🐱 گربه‌ات را ارتقا بده.",
            reply_markup=main_menu()
        )

    elif q.data == "rank":
        db = connect()
        rows = db.execute(
            "SELECT name,level,coins FROM users "
            "ORDER BY level DESC, coins DESC LIMIT 10"
        ).fetchall()
        db.close()

        result = "🏆 برترین کاربران CAT WORLD\n\n"
        for i, row in enumerate(rows, 1):
            result += f"{i}. {row[0]} | سطح {row[1]} | 💰 {row[2]}\n"

        await q.edit_message_text(result, reply_markup=main_menu())

    elif q.data == "help":
        await q.edit_message_text(
            "ℹ️ راهنمای CAT BOT\n\n"
            "/start - شروع\n"
            "/profile - پروفایل\n"
            "/balance - موجودی\n"
            "/daily - جایزه روزانه\n"
            "/rename اسم - تغییر نام گربه\n",
            reply_markup=main_menu()
        )

# ================= COMMANDS =================

async def profile_command(update, context):
    user = get_user(update.effective_user.id)

    if not user:
        await update.message.reply_text("ابتدا /start را بزن.")
        return

    await update.message.reply_text(
        f"👤 {user[1]}\n"
        f"⭐ سطح: {user[4]}\n"
        f"💰 سکه: {user[2]}\n"
        f"🐱 گربه: {user[5]}"
    )

async def balance_command(update, context):
    user = get_user(update.effective_user.id)
    if user:
        await update.message.reply_text(f"💰 موجودی: {user[2]} سکه")

async def daily_command(update, context):
    user = get_user(update.effective_user.id)
    if not user:
        await update.message.reply_text("ابتدا /start را بزن.")
        return

    today = date.today().isoformat()
    if user[10] == today:
        await update.message.reply_text("⏳ جایزه امروز را گرفتی.")
        return

    add_coins(user[0], 100)

    db = connect()
    db.execute(
        "UPDATE users SET last_daily=? WHERE uid=?",
        (today, user[0])
    )
    db.commit()
    db.close()

    await update.message.reply_text("🎁 +100 سکه دریافت کردی!")

async def rename_command(update, context):
    uid = update.effective_user.id

    if not context.args:
        await update.message.reply_text("مثال: /rename میلو")
        return

    name = " ".join(context.args)

    if len(name) > 20:
        await update.message.reply_text("نام حداکثر ۲۰ کاراکتر باشد.")
        return

    if not get_user(uid):
        await update.message.reply_text("ابتدا /start را بزن.")
        return

    update_name(uid, name)
    await update.message.reply_text(f"🐱 نام گربه تغییر کرد: {name}")

def update_name(uid, name):
    update(uid, "cat_name", name)

# ================= OWNER =================

async def admin_command(update, context):
    if update.effective_user.id != OWNER_ID:
        await update.message.reply_text("⛔ دسترسی ندارید.")
        return

    db = connect()
    total = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    db.close()

    await update.message.reply_text(
        f"👑 پنل مالک CAT BOT\n\n"
        f"👥 کاربران: {total}\n"
        f"🗄️ دیتابیس: فعال"
    )

# ================= MAIN =================

def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN تنظیم نشده است!")

    init_db()

    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("profile", profile_command))
    app.add_handler(CommandHandler("balance", balance_command))
    app.add_handler(CommandHandler("daily", daily_command))
    app.add_handler(CommandHandler("rename", rename_command))
    app.add_handler(CommandHandler("admin", admin_command))

    app.add_handler(CallbackQueryHandler(callbacks))

    print("CAT BOT IS RUNNING!")

    app.run_polling()

if __name__ == "__main__":
    main()
