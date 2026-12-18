
import os
import json
import random
from datetime import datetime, timezone

from telegram import (
    Update,
    ReplyKeyboardMarkup,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    CallbackQueryHandler,
    ContextTypes,
    filters,
)

TOKEN = os.getenv("BOT_TOKEN")
DB_FILE = "cat_point.json"

users = {}

def load_data():
    global users
    try:
        with open(DB_FILE, "r", encoding="utf-8") as f:
            users = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        users = {}

def save_data():
    with open(DB_FILE, "w", encoding="utf-8") as f:
        json.dump(users, f, ensure_ascii=False, indent=2)

def get_user(user):
    uid = str(user.id)
    if uid not in users:
        users[uid] = {
            "name": user.first_name or "Player",
            "points": 0,
            "xp": 0,
            "daily": "",
            "games": 0,
        }
    users[uid]["name"] = user.first_name or "Player"
    return users[uid]

def menu():
    return ReplyKeyboardMarkup(
        [
            ["👤 پروفایل", "🎮 بازی‌ها"],
            ["🎁 جایزه روزانه", "🏆 برترین‌ها"],
            ["📊 راهنما"],
        ],
        resize_keyboard=True
    )

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    get_user(update.effective_user)
    save_data()
    await update.message.reply_text(
        "🐱 به CAT POINT خوش اومدی!\n\n"
        "اینجا بازی کن، امتیاز بگیر و رتبه‌ات رو بالا ببر.",
        reply_markup=menu()
    )

async def profile(update: Update, context: ContextTypes.DEFAULT_TYPE):
    u = get_user(update.effective_user)
    await update.message.reply_text(
        f"👤 پروفایل {u['name']}\n\n"
        f"💎 امتیاز: {u['points']}\n"
        f"⭐ تجربه: {u['xp']}\n"
        f"🎮 تعداد بازی: {u['games']}"
    )

async def daily(update: Update, context: ContextTypes.DEFAULT_TYPE):
    u = get_user(update.effective_user)
    today = datetime.now(timezone.utc).date().isoformat()

    if u["daily"] == today:
        await update.message.reply_text("⏳ جایزه امروزت رو قبلاً گرفتی!")
        return

    u["daily"] = today
    u["points"] += 20
    u["xp"] += 5
    save_data()

    await update.message.reply_text(
        "🎁 جایزه روزانه دریافت شد!\n"
        "💎 ۲۰ امتیاز و ⭐ ۵ تجربه"
    )

async def games(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [
        [InlineKeyboardButton("✊ سنگ کاغذ قیچی", callback_data="rps")],
        [InlineKeyboardButton("🧠 مسابقه اطلاعات عمومی", callback_data="quiz")],
    ]
    await update.message.reply_text(
        "🎮 یکی از بازی‌ها رو انتخاب کن:",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def buttons(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    u = get_user(query.from_user)

    if query.data == "rps":
        keyboard = [
            [
                InlineKeyboardButton("✊ سنگ", callback_data="play:سنگ"),
                InlineKeyboardButton("✋ کاغذ", callback_data="play:کاغذ"),
                InlineKeyboardButton("✌️ قیچی", callback_data="play:قیچی"),
            ]
        ]
        await query.edit_message_text(
            "یکی رو انتخاب کن:",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return

    if query.data.startswith("play:"):
        choice = query.data.split(":", 1)[1]
        bot_choice = random.choice(["سنگ", "کاغذ", "قیچی"])

        if choice == bot_choice:
            result = "🤝 مساوی شد!"
        elif (
            (choice == "سنگ" and bot_choice == "قیچی")
            or (choice == "کاغذ" and bot_choice == "سنگ")
            or (choice == "قیچی" and bot_choice == "کاغذ")
        ):
            result = "🎉 برنده شدی! ۵ امتیاز گرفتی."
            u["points"] += 5
            u["xp"] += 5
        else:
            result = "😺 این بار ربات برنده شد!"

        u["games"] += 1
        save_data()
        await query.edit_message_text(
            f"انتخاب تو: {choice}\n"
            f"انتخاب ربات: {bot_choice}\n\n{result}"
        )
        return

    if query.data == "quiz":
        questions = [
            ("پایتخت ایران کجاست؟", ["تهران", "شیراز", "تبریز"], 0),
            ("کدام سیاره به سیاره سرخ معروف است؟", ["زمین", "مریخ", "زهره"], 1),
            ("چند ضلع در مثلث وجود دارد؟", ["سه", "چهار", "پنج"], 0),
        ]
        q, options, correct = random.choice(questions)
        context.user_data["quiz_answer"] = options[correct]
        keyboard = [
            [InlineKeyboardButton(opt, callback_data=f"answer:{i}")]
            for i, opt in enumerate(options)
        ]
        context.user_data["quiz_options"] = options
        await query.edit_message_text(
            f"🧠 سوال:\n{q}",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return

    if query.data.startswith("answer:"):
        options = context.user_data.get("quiz_options", [])
        answer = context.user_data.get("quiz_answer")
        try:
            selected = options[int(query.data.split(":")[1])]
        except (ValueError, IndexError):
            await query.edit_message_text("این سوال منقضی شده؛ دوباره بازی کن.")
            return

        if selected == answer:
            u["points"] += 10
            u["xp"] += 10
            result = "🎉 آفرین! ۱۰ امتیاز گرفتی."
        else:
            result = f"جواب درست: {answer}"

        u["games"] += 1
        save_data()
        await query.edit_message_text(result)

async def leaderboard(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not users:
        await update.message.reply_text("هنوز بازیکنی ثبت نشده!")
        return

    top = sorted(
        users.values(),
        key=lambda x: x["points"],
        reverse=True
    )[:10]

    text = "🏆 جدول برترین بازیکنان\n\n"
    for i, player in enumerate(top, 1):
        text += f"{i}. {player['name']} — 💎 {player['points']}\n"

    await update.message.reply_text(text)

async def help_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "📊 راهنمای CAT POINT\n\n"
        "/start - شروع ربات\n"
        "/profile - پروفایل\n"
        "/daily - جایزه روزانه\n"
        "/games - بازی‌ها\n"
        "/top - برترین‌ها\n\n"
        "با بازی و فعالیت امتیاز جمع کن!"
    )

async def messages(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text

    if text == "👤 پروفایل":
        await profile(update, context)
    elif text == "🎮 بازی‌ها":
        await games(update, context)
    elif text == "🎁 جایزه روزانه":
        await daily(update, context)
    elif text == "🏆 برترین‌ها":
        await leaderboard(update, context)
    elif text == "📊 راهنما":
        await help_menu(update, context)
    else:
        await update.message.reply_text(
            "از دکمه‌های منو استفاده کن یا /help رو بزن."
        )

def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN environment variable is missing")

    load_data()
    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("profile", profile))
    app.add_handler(CommandHandler("daily", daily))
    app.add_handler(CommandHandler("games", games))
    app.add_handler(CommandHandler("top", leaderboard))
    app.add_handler(CommandHandler("help", help_menu))
    app.add_handler(CallbackQueryHandler(buttons))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, messages))

    print("CAT POINT is running!")
    app.run_polling()

if __name__ == "__main__":
    main()

