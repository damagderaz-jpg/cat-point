# -*- coding: utf-8 -*-
# بات بازی تلگرام - نسخه کامل در یک فایل
# نصب: pip install python-telegram-bot
# اجرا: python gamesbot.py
# قبل از اجرا TOKEN را با توکن بات خودت جایگزین کن

import random
import json
import os
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, filters, ContextTypes
)

TOKEN = "توکن_بات_تو_را_اینجا_بگذار"
DATA_FILE = "data.json"

guess_game = {}

def load_data():
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except:
            return {}
    return {}

def save_data(data):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def get_user(data, user):
    uid = str(user.id)
    if uid not in data:
        data[uid] = {
            "name": user.first_name or "بازیکن",
            "points": 0,
            "games": 0,
            "wins": 0
        }
    else:
        data[uid]["name"] = user.first_name or data[uid]["name"]
    return data[uid]

def fa(n):
    return str(n).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))

def main_menu():
    keyboard = [
        [InlineKeyboardButton("🎲 بازی تاس", callback_data="game_dice"),
         InlineKeyboardButton("⚽ فوتبال", callback_data="game_football")],
        [InlineKeyboardButton("🏀 بسکتبال", callback_data="game_basketball"),
         InlineKeyboardButton("🎯 دارت", callback_data="game_dart")],
        [InlineKeyboardButton("🎳 بولینگ", callback_data="game_bowling"),
         InlineKeyboardButton("🎰 اسلات", callback_data="game_slot")],
        [InlineKeyboardButton("🔢 حدس عدد", callback_data="game_guess"),
         InlineKeyboardButton("✂️ سنگ کاغذ قیچی", callback_data="game_rps")],
        [InlineKeyboardButton("🏆 امتیاز من", callback_data="profile"),
         InlineKeyboardButton("🥇 لیدربورد", callback_data="top")],
    ]
    return InlineKeyboardMarkup(keyboard)

def rps_menu():
    keyboard = [[
        InlineKeyboardButton("🪨 سنگ", callback_data="rps_rock"),
        InlineKeyboardButton("📄 کاغذ", callback_data="rps_paper"),
        InlineKeyboardButton("✂️ قیچی", callback_data="rps_scissors"),
    ], [InlineKeyboardButton("🔙 بازگشت به منو", callback_data="back")]]
    return InlineKeyboardMarkup(keyboard)

WELCOME = "🎮 به بات بازی خوش اومدی!\n\nیه بازی انتخاب کن و امتیاز جمع کن 🏆\nهر برد = امتیاز بیشتر"

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    data = load_data()
    u = get_user(data, update.effective_user)
    save_data(data)
    await update.message.reply_text(f"سلام {u['name']} 👋\n\n{WELCOME}", reply_markup=main_menu())

async def games(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(WELCOME, reply_markup=main_menu())

async def profile_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    data = load_data()
    u = get_user(data, update.effective_user)
    save_data(data)
    await update.message.reply_text(
        f"👤 {u['name']}\n⭐ امتیاز: {fa(u['points'])}\n🎮 تعداد بازی: {fa(u['games'])}\n🏅 برد: {fa(u['wins'])}"
    )

async def top_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    data = load_data()
    if not data:
        await update.message.reply_text("هنوز کسی بازی نکرده!")
        return
    ranked = sorted(data.values(), key=lambda x: x["points"], reverse=True)[:10]
    text = "🥇 جدول امتیازات\n\n"
    for i, u in enumerate(ranked, 1):
        text += f"{fa(i)}. {u['name']} — ⭐ {fa(u['points'])}\n"
    await update.message.reply_text(text)

DICE_GAMES = {
    "game_dice": {"emoji": "🎲", "name": "تاس", "scores": {6: 50, 5: 30, 4: 10}},
    "game_football": {"emoji": "⚽", "name": "فوتبال", "scores": {5: 40, 4: 20, 3: 10}},
    "game_basketball": {"emoji": "🏀", "name": "بسکتبال", "scores": {5: 50, 4: 25}},
    "game_dart": {"emoji": "🎯", "name": "دارت", "scores": {6: 60, 5: 30}},
    "game_bowling": {"emoji": "🎳", "name": "بولینگ", "scores": {6: 60, 5: 30}},
    "game_slot": {"emoji": "🎰", "name": "اسلات", "scores": {64: 200, 22: 50, 43: 50, 55: 50}},
}

async def button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user = update.effective_user
    data = load_data()
    u = get_user(data, user)
    choice = query.data

    if choice in DICE_GAMES:
        g = DICE_GAMES[choice]
        msg = await context.bot.send_dice(chat_id=query.message.chat_id, emoji=g["emoji"])
        value = msg.dice.value
        points = g["scores"].get(value, 0)
        u["games"] += 1
        u["points"] += points
        if points > 0:
            u["wins"] += 1
        save_data(data)

        if choice == "game_slot" and value == 64:
            result = "🎉 جک‌پات! بردی 😎"
        elif points > 0:
            result = f"🎉 بردی! +{fa(points)} امتیاز گرفتی"
        else:
            result = "😅 نشد! دوباره تلاش کن"

        await query.message.reply_text(
            f"{g['emoji']} {g['name']}: {fa(value)}\n{result}\n⭐ مجموع امتیاز تو: {fa(u['points'])}",
            reply_markup=main_menu()
        )
        return

    if choice == "game_guess":
        guess_game[user.id] = random.randint(1, 10)
        await query.message.reply_text("🔢 عددی بین ۱ تا ۱۰ انتخاب کردم... حدست رو بفرست!")
        return

    if choice == "game_rps":
        await query.edit_message_text("✂️ انتخاب کن:", reply_markup=rps_menu())
        return

    if choice.startswith("rps_"):
        mine = choice.split("_")[1]
        bot = random.choice(["rock", "paper", "scissors"])
        names = {"rock": "🪨 سنگ", "paper": "📄 کاغذ", "scissors": "✂️ قیچی"}
        beats = {"rock": "scissors", "paper": "rock", "scissors": "paper"}
        u["games"] += 1
        if mine == bot:
            result, pts = "🤝 مساوی شد!", 5
        elif beats[mine] == bot:
            result, pts = "🎉 بردی!", 30
            u["wins"] += 1
        else:
            result, pts = "😅 باختی!", 0
        u["points"] += pts
        save_data(data)
        await query.edit_message_text(
            f"تو: {names[mine]}\nبات: {names[bot]}\n{result}\n⭐ +{fa(pts)} امتیاز",
            reply_markup=main_menu()
        )
        return

    if choice == "profile":
        await query.message.reply_text(
            f"👤 {u['name']}\n⭐ امتیاز: {fa(u['points'])}\n🎮 تعداد بازی: {fa(u['games'])}\n🏅 برد: {fa(u['wins'])}"
        )
        return

    if choice == "top":
        if not data:
            await query.message.reply_text("هنوز کسی بازی نکرده!")
            return
        ranked = sorted(data.values(), key=lambda x: x["points"], reverse=True)[:10]
        text = "🥇 جدول امتیازات\n\n" + "\n".join(
            f"{fa(i)}. {x['name']} — ⭐ {fa(x['points'])}" for i, x in enumerate(ranked, 1)
        )
        await query.message.reply_text(text)
        return

    if choice == "back":
        await query.edit_message_text(WELCOME, reply_markup=main_menu())

async def handle_guess(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if user.id not in guess_game:
        return
    try:
        guess = int(update.message.text.strip())
    except ValueError:
        await update.message.reply_text("یه عدد بفرست، مثلاً: ۷")
        return

    secret = guess_game.pop(user.id)
    data = load_data()
    u = get_user(data, user)
    u["games"] += 1

    if guess == secret:
        u["points"] += 50
        u["wins"] += 1
        save_data(data)
        await update.message.reply_text(
            f"🎉 آفرین! عدد {fa(secret)} بود. +۵۰ امتیاز گرفتی\n⭐ مجموع: {fa(u['points'])}",
            reply_markup=main_menu()
        )
    else:
        save_data(data)
        await update.message.reply_text(
            f"😅 عدد {fa(secret)} بود، نه {fa(guess)}!\nدوباره از منو بازی کن:",
            reply_markup=main_menu()
        )

def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("games", games))
    app.add_handler(CommandHandler("profile", profile_cmd))
    app.add_handler(CommandHandler("top", top_cmd))
    app.add_handler(CallbackQueryHandler(button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_guess))
    print("بات بازی در حال اجراست...")
    app.run_polling()

if __name__ == "__main__":
    main()
