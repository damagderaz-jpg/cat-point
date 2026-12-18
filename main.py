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
        [InlineKeyboardButton("⭕ دوز دونفره", callback_data="xo_create")],
        [InlineKeyboardButton("🪑 میزهای بازی گروه", callback_data="tables")],
        [InlineKeyboardButton("⬅️ منوی اصلی", callback_data="home")]
    ])


def rps_lobby_keyboard(game_id):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("🙋 پیوستن به بازی", callback_data=f"rjoin_{game_id}")
    ]])

def rps_choice_keyboard(game_id):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✊ سنگ", callback_data=f"rpick_{game_id}_rock"),
        InlineKeyboardButton("✋ کاغذ", callback_data=f"rpick_{game_id}_paper"),
        InlineKeyboardButton("✌️ قیچی", callback_data=f"rpick_{game_id}_scissors")
    ]])


def xo_keyboard(game_id, board, finished=False):
    rows = []
    for r in range(3):
        row = []
        for c in range(3):
            idx = r * 3 + c
            label = board[idx] if board[idx] else "▫️"
            row.append(InlineKeyboardButton(
                label, callback_data=f"xo_{game_id}_{idx}" if not finished and not board[idx] else "noop"
            ))
        rows.append(row)
    return InlineKeyboardMarkup(rows)

def xo_board_text(game):
    return (
        f"⭕ دوز دونفره\\n"
        f"❎ {game['x_name']}  |  ⭕ {game['o_name']}\\n"
        f"نوبت: {'❎ ' + game['x_name'] if game['turn'] == 'X' else '⭕ ' + game['o_name']}"
    )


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
        active = context.chat_data.get("active_rps")
        if active:
            await query.edit_message_text(
                "⚠️ همین الان یک بازی سنگ‌کاغذقیچی در این گروه در جریانه.",
                reply_markup=games_menu()
            )
            return
        game_id = str(random.randint(100000, 999999))
        context.chat_data["active_rps"] = {
            "id": game_id,
            "creator_id": user.id,
            "creator_name": user.first_name,
            "opponent_id": None,
            "opponent_name": None,
            "choices": {}
        }
        await query.edit_message_text(
            f"✊ **چالش سنگ‌کاغذقیچی!**\\n"
            f"👤 سازنده بازی: {user.first_name}\\n"
            "برای شرکت، دکمه زیر را بزنید.\\n"
            "🏆 جایزه برنده: ۲۰ پوینت",
            reply_markup=rps_lobby_keyboard(game_id),
            parse_mode="Markdown"
        )
    elif data.startswith("rjoin_"):
        game_id = data.split("_", 1)[1]
        game = context.chat_data.get("active_rps")
        if not game or game["id"] != game_id:
            await query.answer("این بازی دیگر فعال نیست.", show_alert=True)
            return
        if user.id == game["creator_id"]:
            await query.answer("نمی‌تونی با خودت بازی کنی!", show_alert=True)
            return
        if game["opponent_id"] is not None:
            await query.answer("یک نفر قبلاً وارد این بازی شده.", show_alert=True)
            return
        game["opponent_id"] = user.id
        game["opponent_name"] = user.first_name
        game["choices"] = {}
        await query.edit_message_text(
            f"🎮 بازی شروع شد!\\n"
            f"👤 بازیکن اول: {game['creator_name']}\\n"
            f"👤 بازیکن دوم: {game['opponent_name']}\\n\\n"
            "هر بازیکن انتخاب خودش را مخفیانه بزند. "
            "نتیجه بعد از انتخاب هر دو اعلام می‌شود.",
            reply_markup=rps_choice_keyboard(game_id)
        )
    elif data.startswith("rpick_"):
        parts = data.split("_")
        if len(parts) != 3:
            return
        game_id, choice = parts[1], parts[2]
        game = context.chat_data.get("active_rps")
        if not game or game["id"] != game_id or game["opponent_id"] is None:
            await query.answer("این بازی دیگر فعال نیست.", show_alert=True)
            return
        if user.id not in (game["creator_id"], game["opponent_id"]):
            await query.answer("این بازی مخصوص دو بازیکن ثبت‌شده است.", show_alert=True)
            return
        if user.id in game["choices"]:
            await query.answer("انتخابت قبلاً ثبت شده؛ منتظر حریف بمان.", show_alert=True)
            return
        game["choices"][user.id] = choice
        await query.answer("انتخابت مخفیانه ثبت شد! 🔒")
        if len(game["choices"]) < 2:
            await query.edit_message_text(
                f"✊ بازی بین {game['creator_name']} و {game['opponent_name']} در جریانه.\\n"
                "🔒 انتخاب یک نفر ثبت شده؛ نفر دوم انتخابش را بزند.",
                reply_markup=rps_choice_keyboard(game_id)
            )
            return
        a = game["choices"][game["creator_id"]]
        b = game["choices"][game["opponent_id"]]
        names = {"rock": "سنگ ✊", "paper": "کاغذ ✋", "scissors": "قیچی ✌️"}
        if a == b:
            result = "🤝 بازی مساوی شد؛ هیچ‌کس پوینت از دست نداد."
        elif (a, b) in [("rock", "scissors"), ("paper", "rock"), ("scissors", "paper")]:
            change_points(chat.id, game["creator_id"], 20)
            result = f"🏆 {game['creator_name']} برنده شد و ۲۰ پوینت جایزه گرفت!"
        else:
            change_points(chat.id, game["opponent_id"], 20)
            result = f"🏆 {game['opponent_name']} برنده شد و ۲۰ پوینت جایزه گرفت!"
        final_text = (
            f"✊ نتیجه سنگ‌کاغذقیچی\\n"
            f"👤 {game['creator_name']}: {names[a]}\\n"
            f"👤 {game['opponent_name']}: {names[b]}\\n\\n"
            f"{result}\\n"
            "💰 بازنده هیچ پوینتی از دست نداد."
        )
        context.chat_data.pop("active_rps", None)
        await query.edit_message_text(final_text, reply_markup=games_menu())
    elif data == "tables":
        active_rps = context.chat_data.get("active_rps")
        active_xo = context.chat_data.get("active_xo")
        status = []
        if active_rps:
            status.append("✊ یک میز سنگ‌کاغذقیچی در انتظار بازیکن دوم است.")
        if active_xo:
            status.append("⭕ یک میز دوز در حال بازی است.")
        if not status:
            status.append("هنوز میزی فعال نیست. از منوی بازی‌ها یک میز جدید بساز!")
        await query.edit_message_text(
            "🪑 میزهای بازی این گروه\\n\\n" + "\\n".join(status),
            reply_markup=games_menu()
        )
    elif data == "xo_create":
        if context.chat_data.get("active_xo"):
            await query.answer("یک میز دوز از قبل در این گروه فعال است.", show_alert=True)
            return
        game_id = str(random.randint(100000, 999999))
        context.chat_data["active_xo"] = {
            "id": game_id, "x_id": user.id, "x_name": user.first_name,
            "o_id": None, "o_name": None, "board": [""] * 9,
            "turn": "X", "finished": False
        }
        await query.edit_message_text(
            f"⭕ میز دوز ساخته شد!\\n👤 سازنده: {user.first_name}\\n"
            "بازیکن دوم برای پیوستن دکمه زیر را بزند.\\n"
            "🏆 بازی دوستانه است؛ بدون شرط و بدون کم شدن پوینت.",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("🙋 پیوستن به میز دوز", callback_data=f"xo_join_{game_id}")
            ]])
        )
    elif data.startswith("xo_join_"):
        game_id = data.split("_", 2)[2]
        game = context.chat_data.get("active_xo")
        if not game or game["id"] != game_id:
            await query.answer("این میز دیگر فعال نیست.", show_alert=True)
            return
        if user.id == game["x_id"]:
            await query.answer("سازنده نمی‌تواند با خودش بازی کند.", show_alert=True)
            return
        if game["o_id"] is not None:
            await query.answer("این میز قبلاً پر شده.", show_alert=True)
            return
        game["o_id"] = user.id
        game["o_name"] = user.first_name
        await query.edit_message_text(
            xo_board_text(game),
            reply_markup=xo_keyboard(game_id, game["board"])
        )
    elif data.startswith("xo_") and data != "xo_create":
        parts = data.split("_")
        if len(parts) != 3:
            return
        game_id, cell = parts[1], int(parts[2])
        game = context.chat_data.get("active_xo")
        if not game or game["id"] != game_id or game["o_id"] is None or game["finished"]:
            await query.answer("این بازی فعال نیست.", show_alert=True)
            return
        if user.id not in (game["x_id"], game["o_id"]):
            await query.answer("تماشاگرها نمی‌توانند مهره بگذارند.", show_alert=True)
            return
        expected = game["x_id"] if game["turn"] == "X" else game["o_id"]
        if user.id != expected:
            await query.answer("الان نوبت حریف است.", show_alert=True)
            return
        if game["board"][cell]:
            await query.answer("این خانه پر است.", show_alert=True)
            return
        mark = game["turn"]
        game["board"][cell] = mark
        wins = [(0,1,2),(3,4,5),(6,7,8),(0,3,6),(1,4,7),(2,5,8),(0,4,8),(2,4,6)]
        winner = any(all(game["board"][i] == mark for i in line) for line in wins)
        if winner:
            game["finished"] = True
            winner_id = game["x_id"] if mark == "X" else game["o_id"]
            winner_name = game["x_name"] if mark == "X" else game["o_name"]
            change_points(chat.id, winner_id, 20)
            result = f"🏆 {winner_name} برنده دوز شد و ۲۰ پوینت جایزه گرفت!"
            # Free reward only: no entry fee and no points are deducted.
            context.chat_data.pop("active_xo", None)
            await query.edit_message_text(
                f"{xo_board_text(game)}\\n\\n{result}\\n🤝 بازی دوستانه بود.",
                reply_markup=xo_keyboard(game_id, game["board"], finished=True)
            )
            return
        if all(game["board"]):
            context.chat_data.pop("active_xo", None)
            await query.edit_message_text(
                f"⭕ بازی مساوی شد!\\n{game['x_name']} و {game['o_name']} مساوی کردند.",
                reply_markup=xo_keyboard(game_id, game["board"], finished=True)
            )
            return
        game["turn"] = "O" if mark == "X" else "X"
        await query.edit_message_text(
            xo_board_text(game),
            reply_markup=xo_keyboard(game_id, game["board"])
        )
    elif data == "noop":
        await query.answer("این خانه قابل انتخاب نیست.", show_alert=False)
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
