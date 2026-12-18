import os
import sqlite3
import random
import logging
from datetime import datetime, timezone, timedelta

from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup
)
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    ContextTypes
)

# CAT POINT - Group points and free mini-games
# Set BOT_TOKEN in Railway Variables. Optional: set DATA_DIR=/data
TOKEN = os.getenv("BOT_TOKEN")
DATA_DIR = os.getenv("DATA_DIR", ".")
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "cat_point.db")

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
log = logging.getLogger(__name__)


def db():
    conn = sqlite3.connect(DB_PATH, timeout=20)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS players (
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            username TEXT,
            first_name TEXT NOT NULL,
            points INTEGER NOT NULL DEFAULT 100,
            last_daily TEXT,
            PRIMARY KEY (chat_id, user_id)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS transfers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            sender_id INTEGER NOT NULL,
            receiver_id INTEGER NOT NULL,
            amount INTEGER NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    conn.commit()
    return conn


def ensure_player(chat_id, user):
    with db() as conn:
        conn.execute("""
            INSERT INTO players(chat_id, user_id, username, first_name, points)
            VALUES (?, ?, ?, ?, 100)
            ON CONFLICT(chat_id, user_id) DO UPDATE SET
                username=excluded.username,
                first_name=excluded.first_name
        """, (chat_id, user.id, user.username, user.first_name or "کاربر"))


def get_points(chat_id, user_id):
    with db() as conn:
        row = conn.execute(
            "SELECT points FROM players WHERE chat_id=? AND user_id=?",
            (chat_id, user_id)
        ).fetchone()
        return row[0] if row else 0


def change_points(chat_id, user_id, amount):
    with db() as conn:
        conn.execute(
            "UPDATE players SET points=points+? WHERE chat_id=? AND user_id=?",
            (amount, chat_id, user_id)
        )


def main_menu():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("💰 موجودی من", callback_data="balance"),
            InlineKeyboardButton("🔁 راهنمای انتقال", callback_data="payhelp")
        ],
        [
            InlineKeyboardButton("🎮 بازی‌ها", callback_data="games"),
            InlineKeyboardButton("🏆 جدول برترین‌ها", callback_data="top")
        ],
        [InlineKeyboardButton("🎁 جایزه روزانه", callback_data="daily")]
    ])


def games_menu():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✊ سنگ کاغذ قیچی", callback_data="rps"),
            InlineKeyboardButton("🎲 تاس", callback_data="dice")
        ],
        [
            InlineKeyboardButton("🧠 سؤال اطلاعات عمومی", callback_data="quiz"),
            InlineKeyboardButton("🗝 صندوق رایگان", callback_data="chest")
        ],
        [InlineKeyboardButton("⬅️ منوی اصلی", callback_data="home")]
    ])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    user = update.effective_user
    if chat.type == "private":
        await update.message.reply_text(
            "🐱 سلام! من CAT POINT هستم.\n"
            "برای بازی گروهی من را به گروه اضافه کن و دستور /menu را بزن."
        )
        return
    ensure_player(chat.id, user)
    await update.message.reply_text(
        f"🐱 سلام {user.first_name}!\n"
        "به CAT POINT خوش اومدی.\n"
        "هر بازیکن در این گروه ۱۰۰ پوینت شروع دارد.",
        reply_markup=main_menu()
    )


async def menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type == "private":
        await update.message.reply_text("این منو را داخل گروه باز کن.")
        return
    ensure_player(update.effective_chat.id, update.effective_user)
    await update.message.reply_text("🐱 منوی CAT POINT", reply_markup=main_menu())


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🐱 راهنمای CAT POINT\n\n"
        "/menu — نمایش منو\n"
        "/balance — موجودی خودت\n"
        "/pay 20 — انتقال ۲۰ پوینت به کسی که به پیامش ریپلای کرده‌ای\n"
        "/top — جدول برترین‌های همین گروه\n"
        "/daily — دریافت جایزه روزانه\n"
        "/games — بازی‌ها\n\n"
        "برای انتقال: روی پیام طرف ریپلای کن و بنویس /pay 20\n"
        "پوینت‌ها فقط امتیاز مجازی و سرگرمی هستند."
    )


async def balance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    user = update.effective_user
    ensure_player(chat.id, user)
    if update.message.reply_to_message and update.message.reply_to_message.from_user:
        target = update.message.reply_to_message.from_user
        ensure_player(chat.id, target)
        amount = get_points(chat.id, target.id)
        await update.message.reply_text(f"💰 موجودی {target.first_name}: {amount} پوینت")
    else:
        amount = get_points(chat.id, user.id)
        await update.message.reply_text(f"💰 {user.first_name}، موجودی تو: {amount} پوینت")


async def pay(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat
    sender = update.effective_user
    target_message = update.message.reply_to_message
    if not target_message or not target_message.from_user:
        await update.message.reply_text(
            "برای انتقال، روی پیام گیرنده ریپلای کن و بنویس:\n/pay 20"
        )
        return
    receiver = target_message.from_user
    if receiver.is_bot or receiver.id == sender.id:
        await update.message.reply_text("❌ نمی‌تونی به خودت یا ربات پوینت بفرستی.")
        return
    if not context.args or not context.args[0].isdigit():
        await update.message.reply_text("مقدار را درست بنویس؛ مثال: /pay 20")
        return
    amount = int(context.args[0])
    if amount <= 0 or amount > 10000:
        await update.message.reply_text("❌ مقدار باید بین ۱ تا ۱۰۰۰۰ باشد.")
        return

    ensure_player(chat.id, sender)
    ensure_player(chat.id, receiver)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT points FROM players WHERE chat_id=? AND user_id=?",
            (chat.id, sender.id)
        ).fetchone()
        if not row or row[0] < amount:
            conn.rollback()
            await update.message.reply_text("❌ موجودی کافی نداری.")
            return
        conn.execute(
            "UPDATE players SET points=points-? WHERE chat_id=? AND user_id=?",
            (amount, chat.id, sender.id)
        )
        conn.execute(
            "UPDATE players SET points=points+? WHERE chat_id=? AND user_id=?",
            (amount, chat.id, receiver.id)
        )
        conn.execute(
            "INSERT INTO transfers(chat_id,sender_id,receiver_id,amount,created_at) VALUES(?,?,?,?,?)",
            (chat.id, sender.id, receiver.id, amount, datetime.now(timezone.utc).isoformat())
        )
        conn.commit()

    await update.message.reply_text(
        f"✅ انتقال انجام شد!\n"
        f"👤 فرستنده: {sender.first_name}\n"
        f"👤 گیرنده: {receiver.first_name}\n"
        f"💰 مقدار: {amount} پوینت"
    )


async def top(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    with db() as conn:
        rows = conn.execute(
            "SELECT first_name, points FROM players WHERE chat_id=? ORDER BY points DESC LIMIT 10",
            (chat_id,)
        ).fetchall()
    if not rows:
        await update.message.reply_text("هنوز بازیکنی ثبت نشده؛ /menu را بزن.")
        return
    lines = ["🏆 برترین‌های این گروه"]
    for i, (name, points) in enumerate(rows, 1):
        lines.append(f"{i}. {name} — {points} پوینت")
    await update.message.reply_text("\n".join(lines))


async def daily(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user = update.effective_user
    ensure_player(chat_id, user)
    today = datetime.now(timezone.utc).date().isoformat()
    with db() as conn:
        row = conn.execute(
            "SELECT last_daily FROM players WHERE chat_id=? AND user_id=?",
            (chat_id, user.id)
        ).fetchone()
        if row and row[0] == today:
            await update.message.reply_text("🎁 جایزه امروزت را قبلاً گرفتی؛ فردا دوباره بیا!")
            return
        conn.execute(
            "UPDATE players SET points=points+50, last_daily=? WHERE chat_id=? AND user_id=?",
            (today, chat_id, user.id)
        )
    await update.message.reply_text("🎁 جایزه روزانه‌ات: ۵۰ پوینت! 💰")


async def games(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🎮 یکی از بازی‌ها را انتخاب کن:", reply_markup=games_menu())


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    chat = query.message.chat
    user = query.from_user
    ensure_player(chat.id, user)
    data = query.data

    if data == "home":
        await query.edit_message_text("🐱 منوی CAT POINT", reply_markup=main_menu())
    elif data == "balance":
        await query.edit_message_text(
            f"💰 موجودی {user.first_name}: {get_points(chat.id, user.id)} پوینت",
            reply_markup=main_menu()
        )
    elif data == "payhelp":
        await query.edit_message_text(
            "🔁 **انتقال پوینت**\n"
            "۱) روی پیام کسی که می‌خواهی برایش پوینت بفرستی ریپلای کن.\n"
            "۲) بنویس: /pay 20\n"
            "برای نمونه ۲۰ پوینت منتقل می‌شود.",
            reply_markup=main_menu(),
            parse_mode="Markdown"
        )
    elif data == "top":
        with db() as conn:
            rows = conn.execute(
                "SELECT first_name, points FROM players WHERE chat_id=? ORDER BY points DESC LIMIT 10",
                (chat.id,)
            ).fetchall()
        text = "🏆 برترین‌های این گروه\n" + (
            "\n".join(f"{i}. {n} — {p} پوینت" for i, (n, p) in enumerate(rows, 1))
            if rows else "هنوز بازیکنی ثبت نشده."
        )
        await query.edit_message_text(text, reply_markup=main_menu())
    elif data == "daily":
        today = datetime.now(timezone.utc).date().isoformat()
        with db() as conn:
            row = conn.execute(
                "SELECT last_daily FROM players WHERE chat_id=? AND user_id=?",
                (chat.id, user.id)
            ).fetchone()
            if row and row[0] == today:
                msg = "🎁 جایزه امروزت را قبلاً گرفتی."
            else:
                conn.execute(
                    "UPDATE players SET points=points+50, last_daily=? WHERE chat_id=? AND user_id=?",
                    (today, chat.id, user.id)
                )
                msg = "🎁 ۵۰ پوینت جایزه روزانه گرفتی!"
        await query.edit_message_text(msg, reply_markup=main_menu())
    elif data == "games":
        await query.edit_message_text("🎮 بازی‌ها:", reply_markup=games_menu())
    elif data == "rps":
        keyboard = InlineKeyboardMarkup([[
            InlineKeyboardButton("✊ سنگ", callback_data="rps_rock"),
            InlineKeyboardButton("✋ کاغذ", callback_data="rps_paper"),
            InlineKeyboardButton("✌️ قیچی", callback_data="rps_scissors")
        ], [InlineKeyboardButton("⬅️ بازگشت", callback_data="games")]])
        await query.edit_message_text("✊ انتخابت را بزن؛ برد ۱۵ پوینت جایزه دارد.", reply_markup=keyboard)
    elif data.startswith("rps_"):
        choice = data.split("_", 1)[1]
        bot_choice = random.choice(["rock", "paper", "scissors"])
        names = {"rock": "سنگ ✊", "paper": "کاغذ ✋", "scissors": "قیچی ✌️"}
        if choice == bot_choice:
            msg = f"🤝 مساوی شد!\nتو: {names[choice]}\nمن: {names[bot_choice]}"
        elif (choice, bot_choice) in [("rock", "scissors"), ("paper", "rock"), ("scissors", "paper")]:
            change_points(chat.id, user.id, 15)
            msg = f"🎉 بردی! ۱۵ پوینت جایزه گرفتی.\nتو: {names[choice]}\nمن: {names[bot_choice]}"
        else:
            msg = f"این بار من بردم!\nتو: {names[choice]}\nمن: {names[bot_choice]}"
        await query.edit_message_text(msg, reply_markup=games_menu())
    elif data == "dice":
        roll = random.randint(1, 6)
        if roll >= 4:
            change_points(chat.id, user.id, 10)
            msg = f"🎲 عدد تاس: {roll}\nآفرین! ۱۰ پوینت جایزه گرفتی."
        else:
            msg = f"🎲 عدد تاس: {roll}\nاین بار جایزه‌ای نشد؛ دوباره امتحان کن."
        await query.edit_message_text(msg, reply_markup=games_menu())
    elif data == "quiz":
        questions = [
            ("بزرگ‌ترین سیاره منظومه شمسی کدام است؟", ["مریخ", "مشتری", "زهره"], 1),
            ("آب از چند اتم هیدروژن و اکسیژن ساخته شده؟", ["۲ هیدروژن و ۱ اکسیژن", "۱ هیدروژن و ۲ اکسیژن", "۳ اکسیژن"], 0),
            ("پایتخت ژاپن کدام است؟", ["سئول", "پکن", "توکیو"], 2),
        ]
        q, opts, correct = random.choice(questions)
        context.user_data["quiz_answer"] = correct
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton(opt, callback_data=f"answer_{i}")]
            for i, opt in enumerate(opts)
        ] + [[InlineKeyboardButton("⬅️ بازگشت", callback_data="games")]])
        context.user_data["quiz_question"] = q
        await query.edit_message_text("🧠 " + q, reply_markup=keyboard)
    elif data.startswith("answer_"):
        correct = context.user_data.get("quiz_answer")
        if correct is not None and int(data.split("_")[1]) == correct:
            change_points(chat.id, user.id, 20)
            msg = "✅ درست گفتی! ۲۰ پوینت گرفتی."
        else:
            msg = "❌ پاسخ درست نبود؛ دفعه بعد موفق می‌شی!"
        context.user_data.pop("quiz_answer", None)
        await query.edit_message_text(msg, reply_markup=games_menu())
    elif data == "chest":
        # Free daily chest; no entry fee and no points are risked.
        today = datetime.now(timezone.utc).date().isoformat()
        key = f"chest_{chat.id}_{user.id}"
        if context.user_data.get(key) == today:
            msg = "🗝 صندوق رایگان امروزت را باز کردی؛ فردا برگرد!"
        else:
            reward = random.choice([5, 10, 15, 20, 25])
            change_points(chat.id, user.id, reward)
            context.user_data[key] = today
            msg = f"🎉 صندوق رایگان باز شد و {reward} پوینت گرفتی!"
        await query.edit_message_text(msg, reply_markup=games_menu())


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    log.exception("Unhandled error: %s", context.error)


def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN is missing. Add it in Railway Variables.")
    db().close()
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("menu", menu))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("balance", balance))
    app.add_handler(CommandHandler("pay", pay))
    app.add_handler(CommandHandler("top", top))
    app.add_handler(CommandHandler("daily", daily))
    app.add_handler(CommandHandler("games", games))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_error_handler(error_handler)
    log.info("CAT POINT is starting...")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
