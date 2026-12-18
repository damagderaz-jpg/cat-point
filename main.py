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
    conn.execute("""
        CREATE TABLE IF NOT EXISTS inventory (
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            item_id TEXT NOT NULL,
            quantity INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (chat_id, user_id, item_id)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS player_settings (
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            equipped_title TEXT,
            PRIMARY KEY (chat_id, user_id)
        )
    """)
    # Migration: selected decorative gift shown on the player's profile
    try:
        conn.execute("ALTER TABLE player_settings ADD COLUMN equipped_gift TEXT")
    except sqlite3.OperationalError:
        pass
    conn.execute("""
        CREATE TABLE IF NOT EXISTS giftbox_claims (
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            claim_date TEXT NOT NULL,
            PRIMARY KEY (chat_id, user_id, claim_date)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS mission_claims (
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            claim_date TEXT NOT NULL,
            PRIMARY KEY (chat_id, user_id, claim_date)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS teams (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            captain_id INTEGER NOT NULL,
            UNIQUE(chat_id, name)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS team_members (
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            team_id INTEGER NOT NULL,
            PRIMARY KEY(chat_id, user_id)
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
        [
            InlineKeyboardButton("🛍 CAT SHOP", callback_data="shop"),
            InlineKeyboardButton("🎒 کوله‌پشتی", callback_data="inventory")
        ],
        [InlineKeyboardButton("🎁 جایزه روزانه", callback_data="daily")],
        [InlineKeyboardButton("👤 پروفایل", callback_data="profile")],
        [InlineKeyboardButton("🎁 گیفت‌ها", callback_data="gifts_help"),
         InlineKeyboardButton("🎯 مأموریت‌ها", callback_data="missions_help")],
        [InlineKeyboardButton("🏆 لیگ من", callback_data="league_help"),
         InlineKeyboardButton("⚔️ تیم‌ها", callback_data="teams_help")]
    ])


SHOP_ITEMS = {
    "bronze": ("🏅 نشان برنزی", 100, "badge"),
    "vip": ("👑 نشان VIP", 500, "badge"),
    "cat": ("🐱 آواتار گربه", 300, "avatar"),
    "frame": ("💠 قاب پروفایل", 250, "frame"),
    "title_pro": ("⚡ عنوان بازیکن حرفه‌ای", 200, "title"),
    "title_legend": ("🔥 عنوان افسانه گروه", 700, "title"),
    "gift_rose": ("🌹 گل رز", 40, "gift"),
    "gift_heart": ("💖 قلب درخشان", 60, "gift"),
    "gift_teddy": ("🧸 خرس کوچولو", 120, "gift"),
    "gift_crown": ("👑 تاج طلایی", 200, "gift"),
    "gift_star": ("⭐ ستاره جادویی", 80, "gift"),
}


def shop_keyboard():
    rows = []
    for item_id, (name, price, _kind) in SHOP_ITEMS.items():
        rows.append([InlineKeyboardButton(f"{name} — {price} پوینت", callback_data=f"buy_{item_id}")])
    rows.extend([
        [InlineKeyboardButton("🎒 کوله‌پشتی من", callback_data="inventory")],
        [InlineKeyboardButton("⬅️ منوی اصلی", callback_data="home")]
    ])
    return InlineKeyboardMarkup(rows)


def inventory_text(chat_id, user_id):
    with db() as conn:
        rows = conn.execute(
            "SELECT item_id, quantity FROM inventory WHERE chat_id=? AND user_id=? AND quantity>0",
            (chat_id, user_id)
        ).fetchall()
        setting = conn.execute(
            "SELECT equipped_title, equipped_gift FROM player_settings WHERE chat_id=? AND user_id=?",
            (chat_id, user_id)
        ).fetchone()
    if not rows:
        return "🎒 کوله‌پشتی خالیه! از CAT SHOP یک آیتم بخر."
    lines = ["🎒 آیتم‌های تو:"]
    for item_id, qty in rows:
        name = SHOP_ITEMS.get(item_id, (item_id, 0, ""))[0]
        lines.append(f"• {name} × {qty}  (`{item_id}`)")
    if setting and setting[0]:
        title_name = SHOP_ITEMS.get(setting[0], (setting[0], 0, ""))[0]
        lines.append(f"\n✨ عنوان فعال: {title_name}")
    lines.append("\nبرای هدیه دادن: روی پیام دوستت ریپلای کن و بنویس /gift gift_rose")
    lines.append("برای فعال کردن عنوان: /equip title_pro")
    return "\n".join(lines)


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
        [InlineKeyboardButton("🔢 حدس عدد دونفره", callback_data="guess_create")],
        [InlineKeyboardButton("⚡ سرعت عمل دونفره", callback_data="speed_create")],
        [InlineKeyboardButton("🎲 دوئل تاس دونفره", callback_data="duel_dice_create")],
        [InlineKeyboardButton("🧠 مسابقه اطلاعات دونفره", callback_data="duel_quiz_create")],
        [InlineKeyboardButton("🕵️ کارآگاه دونفره", callback_data="detective_create")],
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


def duel_lobby_keyboard(prefix, game_id):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("🙋 پیوستن به میز", callback_data=f"{prefix}_join_{game_id}")
    ]])

def duel_roll_keyboard(game_id):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("🎲 تاس بنداز!", callback_data=f"dd_roll_{game_id}")
    ]])

def duel_quiz_keyboard(game_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🌍 زمین", callback_data=f"dq_answer_{game_id}_0"),
         InlineKeyboardButton("🪐 مشتری", callback_data=f"dq_answer_{game_id}_1"),
         InlineKeyboardButton("🌙 ماه", callback_data=f"dq_answer_{game_id}_2")]
    ])

def detective_keyboard(game_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🎹 پیانو", callback_data=f"det_answer_{game_id}_0"),
         InlineKeyboardButton("🔐 گاوصندوق", callback_data=f"det_answer_{game_id}_1")],
        [InlineKeyboardButton("⌨️ کیبورد", callback_data=f"det_answer_{game_id}_2")]
    ])


def guess_number_keyboard(game_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(str(n), callback_data=f"gn_pick_{game_id}_{n}") for n in range(1, 6)]
    ])


def speed_keyboard(game_id):
    return InlineKeyboardMarkup([[InlineKeyboardButton("⚡ همین الان بزن!", callback_data=f"sp_hit_{game_id}")]])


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
        "/games — بازی‌ها\n"
        "/shop — فروشگاه\n/inventory — کوله‌پشتی\n/profile — پروفایل\n"
        "/gift item_id — هدیه آیتم با ریپلای\n/equip title_pro — فعال کردن عنوان\n"
        "/gifts — راهنمای گیفت‌ها\n/giftbox — جعبه شانسی رایگان\n/equipgift gift_rose — نشان پروفایل\n"
        "/unequipgift — برداشتن نشان\n/missions — مأموریت‌ها\n/missionclaim — جایزه مأموریت\n"
        "/league — لیگ من\n/room — اتاق بازیکن\n/team — تیم‌ها\n/teamjoin نام — عضویت در تیم\n"
        "/teamleave — خروج از تیم\n/teamtop — رتبه‌بندی تیم‌ها\n\n"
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


async def shop_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    ensure_player(update.effective_chat.id, update.effective_user)
    await update.message.reply_text("🛍 CAT SHOP\nبا پوینت‌هایی که از بازی و فعالیت می‌گیری آیتم بخر!", reply_markup=shop_keyboard())


async def inventory_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    ensure_player(update.effective_chat.id, update.effective_user)
    await update.message.reply_text(inventory_text(update.effective_chat.id, update.effective_user.id), parse_mode="Markdown")


async def profile_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id, user = update.effective_chat.id, update.effective_user
    ensure_player(chat_id, user)
    with db() as conn:
        row = conn.execute(
            "SELECT equipped_title, equipped_gift FROM player_settings WHERE chat_id=? AND user_id=?",
            (chat_id, user.id)
        ).fetchone()
    title = SHOP_ITEMS.get(row[0], ("", 0, ""))[0] if row and row[0] else "بدون عنوان"
    gift = SHOP_ITEMS.get(row[1], ("", 0, ""))[0] if row and len(row)>1 and row[1] else "بدون نشان"
    await update.message.reply_text(
        f"👤 پروفایل {user.first_name}\n🏅 موجودی: {get_points(chat_id, user.id)} پوینت\n"
        f"✨ عنوان: {title}\n🎁 نشان کنار نام: {gift}\n\nبرای دیدن کلکسیون /inventory را بزن."
    )

async def gift_item(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id, sender = update.effective_chat.id, update.effective_user
    reply = update.message.reply_to_message
    if not reply or not reply.from_user or reply.from_user.is_bot or reply.from_user.id == sender.id:
        await update.message.reply_text("برای هدیه دادن، روی پیام دوستت ریپلای کن و بنویس: /gift cat")
        return
    if not context.args or context.args[0] not in SHOP_ITEMS:
        await update.message.reply_text("شناسه آیتم را درست وارد کن. مثال: /gift vip\nشناسه‌ها در /inventory نمایش داده می‌شوند.")
        return
    item_id = context.args[0]
    receiver = reply.from_user
    ensure_player(chat_id, sender)
    ensure_player(chat_id, receiver)
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT quantity FROM inventory WHERE chat_id=? AND user_id=? AND item_id=?", (chat_id, sender.id, item_id)).fetchone()
        if not row or row[0] < 1:
            conn.rollback()
            await update.message.reply_text("❌ این آیتم را در کوله‌پشتی‌ات نداری.")
            return
        conn.execute("UPDATE inventory SET quantity=quantity-1 WHERE chat_id=? AND user_id=? AND item_id=?", (chat_id, sender.id, item_id))
        conn.execute("INSERT INTO inventory(chat_id,user_id,item_id,quantity) VALUES(?,?,?,1) ON CONFLICT(chat_id,user_id,item_id) DO UPDATE SET quantity=quantity+1", (chat_id, receiver.id, item_id))
    await update.message.reply_text(f"🎁 {SHOP_ITEMS[item_id][0]} به {receiver.first_name} هدیه داده شد!")


async def equip_item(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id, user = update.effective_chat.id, update.effective_user
    if not context.args or context.args[0] not in SHOP_ITEMS or SHOP_ITEMS[context.args[0]][2] != "title":
        await update.message.reply_text("برای فعال کردن عنوان بنویس: /equip 
