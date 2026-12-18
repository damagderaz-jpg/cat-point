import os
import sqlite3
import random
import logging
from io import BytesIO
from datetime import datetime, timezone, timedelta

from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup
)
from PIL import Image, ImageDraw, ImageFont, ImageOps
import arabic_reshaper
from bidi.algorithm import get_display

from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    ContextTypes
)

# کَت‌پوینت - Group points and free mini-games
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
    # Simple collectible cards and virtual pet (daily rewards are free).
    conn.execute("""CREATE TABLE IF NOT EXISTS pets (
        chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
        pet_name TEXT NOT NULL DEFAULT 'Mimi', pet_xp INTEGER NOT NULL DEFAULT 0,
        fed_date TEXT, PRIMARY KEY(chat_id,user_id))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS cards (
        chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, card_id TEXT NOT NULL,
        quantity INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY(chat_id,user_id,card_id))""")
    conn.execute("""CREATE TABLE IF NOT EXISTS cardpack_claims (
        chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, claim_date TEXT NOT NULL,
        PRIMARY KEY(chat_id,user_id,claim_date))""")
    try:
        conn.execute("ALTER TABLE player_settings ADD COLUMN equipped_card TEXT")
    except sqlite3.OperationalError:
        pass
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
            InlineKeyboardButton("🛍 فروشگاه گربه‌ها", callback_data="shop"),
            InlineKeyboardButton("🎒 کوله‌پشتی", callback_data="inventory")
        ],
        [InlineKeyboardButton("🎁 جایزه روزانه", callback_data="daily")],
        [InlineKeyboardButton("👤 پروفایل", callback_data="profile")],
        [InlineKeyboardButton("🎁 گیفت‌ها", callback_data="gifts_help"),
         InlineKeyboardButton("🎯 مأموریت‌ها", callback_data="missions_help")],
        [InlineKeyboardButton("🏆 لیگ من", callback_data="league_help"),
         InlineKeyboardButton("⚔️ تیم‌ها", callback_data="teams_help")],
        [InlineKeyboardButton("🐈 پت من", callback_data="pet_help"),
         InlineKeyboardButton("🃏 کارت‌ها", callback_data="cards_help")]
    ])


SHOP_ITEMS = {
    "bronze": ("🏅 نشان برنزی", 100, "badge"),
    "vip": ("👑 نشان ویژه", 500, "badge"),
    "cat": ("🐱 آواتار پیشی", 300, "avatar"),
    "frame": ("💠 قاب پروفایل", 250, "frame"),
    "title_pro": ("⚡ لقب بازیکن حرفه‌ای", 200, "title"),
    "title_legend": ("🔥 لقب افسانه‌ی گروه", 700, "title"),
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
        return "🎒 کوله‌پشتی‌ات هنوز خالیه! سر بزن به فروشگاه و اولین آیتمت رو انتخاب کن. 🛍️"
    lines = ["🎒 گنجینه‌ی شخصی تو:"]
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
            "🐱 سلام! من گربه‌ی نگهبان امتیازهای گروهم!\n\n"
            "برای شروع، من رو به گروهت اضافه کن و اونجا /menu رو بزن.\n"
            "🎮 بازی کن، امتیاز جمع کن، کارت بگیر و پت خودت رو بزرگ کن!"
        )
        return
    ensure_player(chat.id, user)
    await update.message.reply_text(
        f"🐱 سلام {user.first_name}، خوش اومدی به جمع گربه‌بازها!\n\n"
        "اینجا می‌تونی بازی کنی، امتیاز جمع کنی، گیفت و کارت بگیری و پت اختصاصی خودت رو پرورش بدی.\n\n"
        "🎁 هدیه شروع: ۱۰۰ پوینت برای ورود به بازی!\n"
        "👇 از دکمه‌های زیر ماجراجویی رو شروع کن.",
        reply_markup=main_menu()
    )


async def menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if update.effective_chat.type == "private":
        await update.message.reply_text("🐾 این بخش مخصوص گروه‌هاست! من رو به گروهت اضافه کن و دوباره /menu رو بزن.")
        return
    ensure_player(update.effective_chat.id, update.effective_user)
    await update.message.reply_text("🐱 <b>پاتوق گربه‌بازها</b>\nاز اینجا هر کاری بخوای می‌تونی انجام بدی؛ بازی، رقابت، خرید آیتم و پرورش پت! 👇", reply_markup=main_menu(), parse_mode="HTML")


async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🐱 <b>راهنمای پاتوق گربه‌بازها</b>\nبا دستورهای زیر همه بخش‌ها در دسترسته. 👇\n\n"
        "/menu — نمایش منو\n"
        "/balance — موجودی خودت\n"
        "/pay 20 — انتقال ۲۰ پوینت به کسی که به پیامش ریپلای کرده‌ای\n"
        "/top — جدول برترین‌های همین گروه\n"
        "/daily — دریافت جایزه روزانه\n"
        "/games — فهرست بازی‌ها 🎮\n"
        "/shop — فروشگاه آیتم‌ها 🛍️\n/inventory — کوله‌پشتی من 🎒\n/profile — کارت بازیکن 👤\n"
        "/gift item_id — هدیه آیتم با ریپلای\n/equip title_pro — فعال کردن عنوان\n"
        "/gifts — راهنمای گیفت‌ها\n/giftbox — جعبه شانسی رایگان\n/equipgift gift_rose — نشان پروفایل\n"
        "/unequipgift — برداشتن نشان\n/missions — مأموریت‌ها\n/missionclaim — جایزه مأموریت\n"
        "/league — لیگ من\n/room — اتاق بازیکن\n/team — تیم‌ها\n/teamjoin نام — عضویت در تیم\n"
        "/teamleave — خروج از تیم\n/teamtop — رتبه‌بندی تیم‌ها\n"
        "/pet — دیدن پت کوچولوت 🐈\n/petname اسم — انتخاب اسم برای پت\n/petfeed — غذا دادن و گرفتن ۱۰ امتیاز تجربه روزانه\n"
        "/cardpack — باز کردن بسته کارت روزانه 🃏\n/cards — دیدن آلبوم کارت‌ها\n/equipcard شناسه — گذاشتن کارت روی پروفایل\n\n"
        "برای انتقال: روی پیام طرف ریپلای کن و بنویس /pay 20\n"
        "💛 پوینت‌ها و آیتم‌ها کاملاً مجازی و برای سرگرمی‌اند. در بازی‌ها از بازنده امتیازی کم نمی‌شود.",
        parse_mode="HTML"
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
    await update.message.reply_text("🛍 <b>بازارچه گربه‌ها</b>\nاینجا می‌تونی با امتیازهایی که از بازی و فعالیت جمع کردی، آیتم‌های نمایشی بخری.\n\n✨ هر خرید به کلکسیونت اضافه می‌شه!", reply_markup=shop_keyboard(), parse_mode="HTML")


async def inventory_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    ensure_player(update.effective_chat.id, update.effective_user)
    await update.message.reply_text(inventory_text(update.effective_chat.id, update.effective_user.id), parse_mode="Markdown")


def _profile_rtl(value):
    """Shape Persian text for Pillow rendering."""
    return get_display(arabic_reshaper.reshape(str(value)))


def _profile_font(size, bold=False):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    ]
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    return ImageFont.load_default()


def _make_profile_card(user, points, title, gift, pet_line, card, avatar_bytes):
    width, height = 1200, 700
    canvas = Image.new("RGB", (width, height), (18, 24, 39))
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((24, 24, width-24, height-24), radius=42, fill=(29, 39, 59), outline=(104, 187, 176), width=5)
    draw.rounded_rectangle((52, 52, width-52, 190), radius=30, fill=(42, 57, 82))
    title_font = _profile_font(54, True)
    heading_font = _profile_font(38, True)
    body_font = _profile_font(31)
    small_font = _profile_font(25)
    draw.text((width-95, 92), _profile_rtl("کارت بازیکن CAT POINT"), font=title_font, fill=(245, 220, 150), anchor="ra")

    # Telegram avatar, with a safe fallback when the account has no public photo.
    avatar_box = (80, 235, 400, 555)
    try:
        avatar = Image.open(BytesIO(avatar_bytes)).convert("RGB")
        avatar = ImageOps.fit(avatar, (300, 300))
    except Exception:
        avatar = Image.new("RGB", (300, 300), (75, 96, 125))
        ad = ImageDraw.Draw(avatar)
        ad.text((150, 150), "CAT", font=_profile_font(58, True), fill="white", anchor="mm")
    mask = Image.new("L", (300, 300), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, 300, 300), radius=48, fill=255)
    canvas.paste(avatar, (90, 245), mask)
    draw.rounded_rectangle((80, 235, 400, 555), radius=54, outline=(245, 220, 150), width=6)

    name = user.first_name or "بازیکن"
    if user.last_name:
        name += " " + user.last_name
    draw.text((width-90, 245), _profile_rtl(name), font=heading_font, fill=(255,255,255), anchor="ra")
    draw.text((width-90, 315), _profile_rtl(f"موجودی: {points} پوینت"), font=body_font, fill=(245,220,150), anchor="ra")
    draw.text((width-90, 375), _profile_rtl(f"عنوان: {title}"), font=body_font, fill=(225,235,245), anchor="ra")
    draw.text((width-90, 435), _profile_rtl(f"نشان: {gift}"), font=body_font, fill=(225,235,245), anchor="ra")
    draw.text((width-90, 495), _profile_rtl(pet_line), font=body_font, fill=(225,235,245), anchor="ra")
    draw.text((width-90, 555), _profile_rtl(f"کارت فعال: {card}"), font=body_font, fill=(225,235,245), anchor="ra")
    draw.text((width//2, 635), _profile_rtl("برای دیدن جزئیات بیشتر از دستورهای بات استفاده کن 🐾"), font=small_font, fill=(160,190,205), anchor="mm")
    output = BytesIO()
    canvas.save(output, format="PNG", optimize=True)
    output.seek(0)
    output.name = "cat_point_profile.png"
    return output


async def profile_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id, user = update.effective_chat.id, update.effective_user
    ensure_player(chat_id, user)
    with db() as conn:
        row = conn.execute(
            "SELECT equipped_title, equipped_gift, equipped_card FROM player_settings WHERE chat_id=? AND user_id=?",
            (chat_id, user.id)
        ).fetchone()
        pet = conn.execute("SELECT pet_name,pet_xp FROM pets WHERE chat_id=? AND user_id=?", (chat_id,user.id)).fetchone()
    title = SHOP_ITEMS.get(row[0], ("", 0, ""))[0] if row and row[0] else "بدون عنوان"
    gift = SHOP_ITEMS.get(row[1], ("", 0, ""))[0] if row and row[1] else "بدون نشان"
    card = CARD_POOL.get(row[2], ("", ""))[0] if row and len(row)>2 and row[2] else "بدون کارت فعال"
    pet_line = f"پت: {pet[0]} | سطح {pet[1] // 50 + 1}" if pet else "پت: هنوز انتخاب نشده"
    points = get_points(chat_id, user.id)

    avatar_bytes = None
    try:
        photos = await context.bot.get_user_profile_photos(user.id, limit=1)
        if photos.total_count and photos.photos:
            photo_file = await context.bot.get_file(photos.photos[0][-1].file_id)
            avatar_stream = BytesIO()
            await photo_file.download_to_memory(out=avatar_stream)
            avatar_bytes = avatar_stream.getvalue()
    except Exception:
        log.exception("Could not fetch Telegram profile photo for user %s", user.id)

    if not avatar_bytes:
        await update.message.reply_text(
            f"👤 پروفایل {user.first_name}\n🏅 موجودی: {points} پوینت\n✨ عنوان: {title}\n🎁 نشان: {gift}\n🐈 {pet_line}\n🃏 کارت فعال: {card}\n\nبرای نمایش عکس، یک عکس پروفایل تلگرام تنظیم کن و دوباره /profile را بزن."
        )
        return

    try:
        card_image = _make_profile_card(user, points, title, gift, pet_line, card, avatar_bytes)
        await update.message.reply_photo(
            photo=card_image,
            caption=f"😼 پروفایل {user.first_name}\n🏅 {points} پوینت | 🐾 CAT POINT"
        )
    except Exception:
        log.exception("Could not create profile card")
        await update.message.reply_text("فعلاً ساخت کارت تصویری انجام نشد؛ کمی بعد دوباره /profile رو امتحان کن.")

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
        await update.message.reply_text("برای فعال کردن عنوان بنویس: /equip title_pro")
        return
    item_id = context.args[0]
    with db() as conn:
        row = conn.execute("SELECT quantity FROM inventory WHERE chat_id=? AND user_id=? AND item_id=?", (chat_id, user.id, item_id)).fetchone()
        if not row or row[0] < 1:
            await update.message.reply_text("❌ این عنوان را نداری؛ اول از /shop بخر.")
            return
        conn.execute("INSERT INTO player_settings(chat_id,user_id,equipped_title) VALUES(?,?,?) ON CONFLICT(chat_id,user_id) DO UPDATE SET equipped_title=excluded.equipped_title", (chat_id, user.id, item_id))
    await update.message.reply_text(f"✨ عنوان فعال شد: {SHOP_ITEMS[item_id][0]}")



GIFT_GUIDE = (
    "🎁 <b>گیفت‌های کَت‌پوینت</b>\n"
    "🌹 گل رز — ۴۰ پوینت\n💖 قلب درخشان — ۶۰ پوینت\n"
    "⭐ ستاره جادویی — ۸۰ پوینت\n🧸 خرس کوچولو — ۱۲۰ پوینت\n"
    "👑 تاج طلایی — ۲۰۰ پوینت\n\n"
    "برای خرید از /shop استفاده کن. برای فرستادن، روی پیام دوستت ریپلای کن و بنویس:\n"
    "/gift gift_rose"
)

async def gifts_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        GIFT_GUIDE + "\n\n🎁 جعبه شانسی رایگان: /giftbox\n"
        "برای انتخاب نشان پروفایل: /equipgift gift_rose\n"
        "برای برداشتن نشان: /unequipgift",
        parse_mode="HTML"
    )


async def giftbox_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id, user = update.effective_chat.id, update.effective_user
    ensure_player(chat_id, user)
    today = datetime.now(timezone.utc).date().isoformat()
    # All prizes are cosmetic collection items; the box is free.
    pool = ["gift_rose", "gift_heart", "gift_star", "gift_teddy", "gift_crown"]
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        claimed = conn.execute(
            "SELECT 1 FROM giftbox_claims WHERE chat_id=? AND user_id=? AND claim_date=?",
            (chat_id, user.id, today)
        ).fetchone()
        if claimed:
            await update.message.reply_text("🎁 جعبه شانسی امروزت رو قبلاً باز کردی؛ فردا دوباره امتحان کن!")
            return
        item_id = random.choice(pool)
        conn.execute(
            "INSERT INTO giftbox_claims(chat_id,user_id,claim_date) VALUES(?,?,?)",
            (chat_id, user.id, today)
        )
        conn.execute(
            "INSERT INTO inventory(chat_id,user_id,item_id,quantity) VALUES(?,?,?,1) "
            "ON CONFLICT(chat_id,user_id,item_id) DO UPDATE SET quantity=quantity+1",
            (chat_id, user.id, item_id)
        )
    await update.message.reply_text(
        f"🎉 جعبه شانسی باز شد!\n\n✨ جایزه تو: {SHOP_ITEMS[item_id][0]}\n"
        "به کلکسیونت اضافه شد.\nبرای نمایش در پروفایل: /equipgift " + item_id
    )


async def equipgift_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id, user = update.effective_chat.id, update.effective_user
    if not context.args:
        await update.message.reply_text("شناسه گیفت رو وارد کن؛ مثال: /equipgift gift_rose")
        return
    item_id = context.args[0]
    if item_id not in SHOP_ITEMS or SHOP_ITEMS[item_id][2] != "gift":
        await update.message.reply_text("این شناسه، گیفت قابل نمایش نیست. از /gifts راهنما بگیر.")
        return
    with db() as conn:
        row = conn.execute(
            "SELECT quantity FROM inventory WHERE chat_id=? AND user_id=? AND item_id=?",
            (chat_id, user.id, item_id)
        ).fetchone()
        if not row or row[0] < 1:
            await update.message.reply_text("این گیفت رو توی کلکسیونت نداری؛ اول /giftbox رو امتحان کن.")
            return
        conn.execute(
            "INSERT INTO player_settings(chat_id,user_id,equipped_gift) VALUES(?,?,?) "
            "ON CONFLICT(chat_id,user_id) DO UPDATE SET equipped_gift=excluded.equipped_gift",
            (chat_id, user.id, item_id)
        )
    await update.message.reply_text(f"✨ نشان پروفایلت تغییر کرد: {SHOP_ITEMS[item_id][0]}\nبا /profile ببینش!")


async def unequipgift_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id, user = update.effective_chat.id, update.effective_user
    with db() as conn:
        conn.execute(
            "INSERT INTO player_settings(chat_id,user_id,equipped_gift) VALUES(?,?,NULL) "
            "ON CONFLICT(chat_id,user_id) DO UPDATE SET equipped_gift=NULL",
            (chat_id, user.id)
        )
    await update.message.reply_text("✅ نشان گیفت از پروفایلت برداشته شد.")

async def missions_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🎯 <b>مأموریت‌های روزانه</b>\n"
        "۱) یک بازی انجام بده.\n۲) موجودی‌ات را بررسی کن.\n۳) به یک دوست گیفت بفرست.\n\n"
        "🎁 جایزه تکمیل مأموریت روزانه: ۳۰ پوینت\n"
        "برای دریافت جایزه بنویس: /missionclaim\n"
        "این جایزه روزی یک بار قابل دریافت است.",
        parse_mode="HTML"
    )

async def mission_claim(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id, user = update.effective_chat.id, update.effective_user
    ensure_player(chat_id, user)
    today = datetime.now(timezone.utc).date().isoformat()
    with db() as conn:
        row = conn.execute(
            "SELECT 1 FROM mission_claims WHERE chat_id=? AND user_id=? AND claim_date=?",
            (chat_id, user.id, today)
        ).fetchone()
        if row:
            await update.message.reply_text("🎯 جایزه مأموریت امروزت را قبلاً گرفتی؛ فردا دوباره بیا!")
            return
        conn.execute(
            "INSERT INTO mission_claims(chat_id,user_id,claim_date) VALUES(?,?,?)",
            (chat_id, user.id, today)
        )
        conn.execute(
            "UPDATE players SET points=points+30 WHERE chat_id=? AND user_id=?",
            (chat_id, user.id)
        )
    await update.message.reply_text("🎉 ۳۰ پوینت جایزه مأموریت روزانه گرفتی!")

def league_for(points):
    if points >= 2000: return "💎 لیگ الماس"
    if points >= 1000: return "👑 لیگ پلاتین"
    if points >= 500: return "🥇 لیگ طلا"
    if points >= 200: return "🥈 لیگ نقره"
    return "🥉 لیگ برنز"

async def league_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id, user = update.effective_chat.id, update.effective_user
    ensure_player(chat_id, user)
    points = get_points(chat_id, user.id)
    await update.message.reply_text(
        f"🏆 لیگ تو: {league_for(points)}\n💰 امتیاز فعلی: {points}\n"
        "برنز: ۰ | نقره: ۲۰۰ | طلا: ۵۰۰ | پلاتین: ۱۰۰۰ | الماس: ۲۰۰۰"
    )

async def room_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id, user = update.effective_chat.id, update.effective_user
    ensure_player(chat_id, user)
    points = get_points(chat_id, user.id)
    with db() as conn:
        title = conn.execute(
            "SELECT equipped_title, equipped_gift FROM player_settings WHERE chat_id=? AND user_id=?",
            (chat_id, user.id)
        ).fetchone()
        items = conn.execute(
            "SELECT item_id, quantity FROM inventory WHERE chat_id=? AND user_id=? AND quantity>0",
            (chat_id, user.id)
        ).fetchall()
        team = conn.execute(
            "SELECT t.name FROM teams t JOIN team_members m ON m.team_id=t.id "
            "WHERE m.chat_id=? AND m.user_id=?",
            (chat_id, user.id)
        ).fetchone()
    title_name = SHOP_ITEMS.get(title[0], ("بدون عنوان",0,""))[0] if title and title[0] else "بدون عنوان"
    gift_name = SHOP_ITEMS.get(title[1], ("بدون نشان",0,""))[0] if title and len(title)>1 and title[1] else "بدون نشان"
    item_lines = [f"• {SHOP_ITEMS.get(i,(i,0,''))[0]} × {q}" for i,q in items] or ["• هنوز آیتمی نداری"]
    await update.message.reply_text(
        f"🏠 <b>اتاق بازیکن: {user.first_name}</b>\n"
        f"🏅 {points} پوینت | {league_for(points)}\n✨ عنوان: {title_name}\n🎁 نشان کنار نام: {gift_name}\n"
        f"⚔️ تیم: {team[0] if team else 'بدون تیم'}\n\n🎒 کلکسیون:\n" + "\n".join(item_lines),
        parse_mode="HTML"
    )

async def team_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id, user = update.effective_chat.id, update.effective_user
    ensure_player(chat_id, user)
    if not context.args:
        with db() as conn:
            row = conn.execute(
                "SELECT t.name, t.captain_id FROM teams t JOIN team_members m ON m.team_id=t.id "
                "WHERE m.chat_id=? AND m.user_id=?",
                (chat_id, user.id)
            ).fetchone()
            teams = conn.execute(
                "SELECT t.name, COUNT(m.user_id) FROM teams t LEFT JOIN team_members m "
                "ON m.team_id=t.id AND m.chat_id=t.chat_id WHERE t.chat_id=? GROUP BY t.id ORDER BY COUNT(m.user_id) DESC",
                (chat_id,)
            ).fetchall()
        if row:
            status = f"تیم فعلی تو: {row[0]}"
        else:
            status = "هنوز عضو تیمی نیستی."
        listing = "\n".join(f"• {name} ({count} عضو)" for name,count in teams) or "هنوز تیمی ساخته نشده."
        await update.message.reply_text(
            "⚔️ <b>تیم‌های کَت‌پوینت</b>\n" + status +
            "\n\nتیم بساز: /team نام_تیم\nعضویت: /teamjoin نام_تیم\n\n" + listing,
            parse_mode="HTML"
        )
        return
    name = " ".join(context.args).strip()[:30]
    with db() as conn:
        existing = conn.execute(
            "SELECT 1 FROM team_members WHERE chat_id=? AND user_id=?", (chat_id,user.id)
        ).fetchone()
        if existing:
            await update.message.reply_text("اول باید از تیم فعلی خارج شوی؛ فعلاً هر نفر فقط عضو یک تیم می‌تواند باشد.")
            return
        try:
            cur = conn.execute(
                "INSERT INTO teams(chat_id,name,captain_id) VALUES(?,?,?)", (chat_id,name,user.id)
            )
        except sqlite3.IntegrityError:
            await update.message.reply_text("این اسم تیم قبلاً استفاده شده؛ یک اسم دیگر انتخاب کن.")
            return
        conn.execute(
            "INSERT INTO team_members(chat_id,user_id,team_id) VALUES(?,?,?)",
            (chat_id,user.id,cur.lastrowid)
        )
    await update.message.reply_text(f"⚔️ تیم «{name}» ساخته شد! برای دعوت دوستان، اسم تیم را به آن‌ها بده.")

async def teamjoin_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id, user = update.effective_chat.id, update.effective_user
    if not context.args:
        await update.message.reply_text("مثال: /teamjoin CAT")
        return
    name = " ".join(context.args).strip()
    with db() as conn:
        member = conn.execute(
            "SELECT 1 FROM team_members WHERE chat_id=? AND user_id=?", (chat_id,user.id)
        ).fetchone()
        team = conn.execute(
            "SELECT id FROM teams WHERE chat_id=? AND name=?", (chat_id,name)
        ).fetchone()
        if member:
            await update.message.reply_text("تو از قبل عضو یک تیم هستی.")
            return
        if not team:
            await update.message.reply_text("این تیم پیدا نشد.")
            return
        conn.execute(
            "INSERT INTO team_members(chat_id,user_id,team_id) VALUES(?,?,?)",
            (chat_id,user.id,team[0])
        )
    await update.message.reply_text(f"✅ به تیم «{name}» پیوستی!")

async def teamleave_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id, user = update.effective_chat.id, update.effective_user
    with db() as conn:
        conn.execute("DELETE FROM team_members WHERE chat_id=? AND user_id=?", (chat_id,user.id))
    await update.message.reply_text("از تیم خارج شدی. هر وقت خواستی می‌تونی به تیم دیگری بپیوندی.")

async def teamtop_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    with db() as conn:
        rows = conn.execute(
            "SELECT t.name, COALESCE(SUM(p.points),0) AS total, COUNT(m.user_id) "
            "FROM teams t LEFT JOIN team_members m ON m.team_id=t.id AND m.chat_id=t.chat_id "
            "LEFT JOIN players p ON p.chat_id=m.chat_id AND p.user_id=m.user_id "
            "WHERE t.chat_id=? GROUP BY t.id ORDER BY total DESC LIMIT 10", (chat_id,)
        ).fetchall()
    if not rows:
        await update.message.reply_text("هنوز تیمی ساخته نشده؛ با /team نام_تیم شروع کن.")
        return
    await update.message.reply_text(
        "🏆 رتبه‌بندی تیم‌ها\n" + "\n".join(
            f"{i}. {name} — {total} پوینت | {members} عضو"
            for i,(name,total,members) in enumerate(rows,1)
        )
    )


async def games(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("🎮 <b>وقت رقابته!</b>\nیکی از بازی‌ها رو انتخاب کن. برنده‌ها جایزه می‌گیرن و از بازنده‌ها چیزی کم نمی‌شه. 😎", reply_markup=games_menu(), parse_mode="HTML")


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    chat = query.message.chat
    user = query.from_user
    ensure_player(chat.id, user)
    data = query.data

    if data == "gifts_help":
        await query.edit_message_text(GIFT_GUIDE, parse_mode="HTML", reply_markup=main_menu())
    elif data == "missions_help":
        await query.edit_message_text(
            "🎯 مأموریت روزانه: یک بازی انجام بده، موجودی‌ات را ببین و به دوستی گیفت بده.\n"
            "برای دریافت پاداش ۳۰ پوینتی: /missionclaim",
            reply_markup=main_menu()
        )
    elif data == "league_help":
        pts = get_points(chat.id, user.id)
        await query.edit_message_text(
            f"🏆 لیگ تو: {league_for(pts)}\n💰 {pts} پوینت",
            reply_markup=main_menu()
        )
    elif data == "teams_help":
        await query.edit_message_text(
            "⚔️ تیم‌سازی کَت‌پوینت\n/team نام_تیم — ساخت تیم\n"
            "/teamjoin نام_تیم — عضویت\n/teamleave — خروج\n/teamtop — رتبه تیم‌ها",
            reply_markup=main_menu()
        )
    elif data == "pet_help":
        await query.edit_message_text("🐈 پت من\n/pet — نمایش پت\n/petname اسم — تغییر اسم\n/petfeed — غذای رایگان روزانه و ۱۰ تجربه", reply_markup=main_menu())
    elif data == "cards_help":
        await query.edit_message_text("🃏 کارت‌ها\n/cardpack — بسته رایگان روزانه\n/cards — کلکسیون\n/equipcard شناسه — نمایش در پروفایل", reply_markup=main_menu())
    elif data == "home":
        await query.edit_message_text("🐱 <b>پاتوق گربه‌بازها</b>\nبزن بریم! از دکمه‌های زیر انتخاب کن. 👇", reply_markup=main_menu(), parse_mode="HTML")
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
    elif data == "shop":
        await query.edit_message_text("🛍 <b>بازارچه گربه‌ها</b>\nیکی از آیتم‌ها رو انتخاب کن و به کلکسیونت اضافه کن. ✨", reply_markup=shop_keyboard(), parse_mode="HTML")
    elif data == "inventory":
        await query.edit_message_text(inventory_text(chat.id, user.id), reply_markup=main_menu(), parse_mode="Markdown")
    elif data == "profile":
        with db() as conn:
            row = conn.execute("SELECT equipped_title FROM player_settings WHERE chat_id=? AND user_id=?", (chat.id, user.id)).fetchone()
        title = SHOP_ITEMS.get(row[0], ("", 0, ""))[0] if row and row[0] else "بدون عنوان"
        await query.edit_message_text(f"👤 پروفایل {user.first_name}\n🏅 موجودی: {get_points(chat.id, user.id)} پوینت\n✨ عنوان فعال: {title}\n\nبرای آیتم‌ها کوله‌پشتی را باز کن.", reply_markup=main_menu())
    elif data.startswith("buy_"):
        item_id = data[4:]
        if item_id not in SHOP_ITEMS:
            await query.answer("این آیتم پیدا نشد.", show_alert=True)
            return
        item_name, price, _kind = SHOP_ITEMS[item_id]
        with db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT points FROM players WHERE chat_id=? AND user_id=?", (chat.id, user.id)).fetchone()
            if not row or row[0] < price:
                conn.rollback()
                await query.answer(f"پوینت کافی نداری؛ قیمت {price} پوینته.", show_alert=True)
                return
            conn.execute("UPDATE players SET points=points-? WHERE chat_id=? AND user_id=?", (price, chat.id, user.id))
            conn.execute("INSERT INTO inventory(chat_id,user_id,item_id,quantity) VALUES(?,?,?,1) ON CONFLICT(chat_id,user_id,item_id) DO UPDATE SET quantity=quantity+1", (chat.id, user.id, item_id))
        await query.edit_message_text(f"✅ خرید موفق!\n{item_name} به کوله‌پشتی‌ات اضافه شد.\n💰 هزینه: {price} پوینت\nموجودی جدید: {get_points(chat.id, user.id)} پوینت", reply_markup=shop_keyboard())
    elif data == "games":
        await query.edit_message_text("🎮 <b>اتاق بازی‌ها</b>\nکدوم چالش رو انتخاب می‌کنی؟ برنده جایزه می‌گیره! 🏆", reply_markup=games_menu(), parse_mode="HTML")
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
        active_dd = context.chat_data.get("active_duel_dice")
        active_dq = context.chat_data.get("active_duel_quiz")
        active_det = context.chat_data.get("active_detective")
        active_guess = context.chat_data.get("active_guess")
        active_speed = context.chat_data.get("active_speed")
        status = []
        if active_rps:
            status.append("✊ یک میز سنگ‌کاغذقیچی در انتظار بازیکن دوم است.")
        if active_xo:
            status.append("⭕ یک میز دوز در حال بازی است.")
        if active_dd:
            status.append("🎲 یک میز دوئل تاس فعال است.")
        if active_dq:
            status.append("🧠 یک میز مسابقه اطلاعات فعال است.")
        if active_det:
            status.append("🕵️ یک میز کارآگاه دونفره فعال است.")
        if active_guess:
            status.append("🔢 یک میز حدس عدد دونفره فعال است.")
        if active_speed:
            status.append("⚡ یک میز سرعت عمل دونفره فعال است.")
        if not status:
            status.append("هنوز میزی فعال نیست. از منوی بازی‌ها یک میز جدید بساز!")
        await query.edit_message_text(
            "🪑 میزهای بازی این گروه\\n\\n" + "\\n".join(status),
            reply_markup=games_menu()
        )
    elif data == "duel_dice_create":
        if context.chat_data.get("active_duel_dice"):
            await query.answer("یک میز دوئل تاس از قبل فعال است.", show_alert=True)
            return
        game_id = str(random.randint(100000, 999999))
        context.chat_data["active_duel_dice"] = {
            "id": game_id, "p1": user.id, "n1": user.first_name,
            "p2": None, "n2": None, "rolls": {}
        }
        await query.edit_message_text(
            f"🎲 میز دوئل تاس ساخته شد!\\n👤 سازنده: {user.first_name}\\n"
            "بازیکن دوم برای پیوستن دکمه زیر را بزند.\\n"
            "هر دو بازیکن تاس می‌اندازند؛ عدد بالاتر برنده ۲۰ پوینت جایزه می‌شود.",
            reply_markup=duel_lobby_keyboard("dd", game_id)
        )
    elif data.startswith("dd_join_"):
        game_id = data.split("_", 2)[2]
        game = context.chat_data.get("active_duel_dice")
        if not game or game["id"] != game_id:
            await query.answer("این میز دیگر فعال نیست.", show_alert=True)
            return
        if user.id == game["p1"]:
            await query.answer("نمی‌تونی با خودت بازی کنی.", show_alert=True)
            return
        if game["p2"] is not None:
            await query.answer("این میز پر شده.", show_alert=True)
            return
        game["p2"], game["n2"] = user.id, user.first_name
        await query.edit_message_text(
            f"🎲 دوئل شروع شد!\\n👤 {game['n1']} در برابر {game['n2']}\\n"
            "هر بازیکن دکمه تاس را فقط یک بار بزند.",
            reply_markup=duel_roll_keyboard(game_id)
        )
    elif data.startswith("dd_roll_"):
        game_id = data.split("_", 2)[2]
        game = context.chat_data.get("active_duel_dice")
        if not game or game["id"] != game_id or game["p2"] is None:
            await query.answer("این میز دیگر فعال نیست.", show_alert=True)
            return
        if user.id not in (game["p1"], game["p2"]):
            await query.answer("این دوئل مخصوص دو بازیکن است.", show_alert=True)
            return
        if user.id in game["rolls"]:
            await query.answer("تاس تو قبلاً ثبت شده؛ منتظر حریف بمان.", show_alert=True)
            return
        game["rolls"][user.id] = random.randint(1, 6)
        await query.answer("تاس تو ثبت شد! 🎲")
        if len(game["rolls"]) < 2:
            await query.edit_message_text(
                f"🎲 دوئل {game['n1']} و {game['n2']} در جریانه.\\n"
                "یک تاس ثبت شده؛ منتظر بازیکن دوم هستیم.",
                reply_markup=duel_roll_keyboard(game_id)
            )
            return
        r1, r2 = game["rolls"][game["p1"]], game["rolls"][game["p2"]]
        if r1 > r2:
            change_points(chat.id, game["p1"], 20)
            result = f"🏆 {game['n1']} برنده شد و ۲۰ پوینت جایزه گرفت!"
        elif r2 > r1:
            change_points(chat.id, game["p2"], 20)
            result = f"🏆 {game['n2']} برنده شد و ۲۰ پوینت جایزه گرفت!"
        else:
            result = "🤝 مساوی شد؛ هر دو عدد یکسان آوردید."
        context.chat_data.pop("active_duel_dice", None)
        await query.edit_message_text(
            f"🎲 نتیجه دوئل تاس\\n{game['n1']}: {r1}\\n{game['n2']}: {r2}\\n\\n"
            f"{result}\\nهیچ پوینتی از بازنده کم نشد.",
            reply_markup=games_menu()
        )
    elif data == "duel_quiz_create":
        if context.chat_data.get("active_duel_quiz"):
            await query.answer("یک میز مسابقه اطلاعات از قبل فعال است.", show_alert=True)
            return
        game_id = str(random.randint(100000, 999999))
        context.chat_data["active_duel_quiz"] = {
            "id": game_id, "p1": user.id, "n1": user.first_name,
            "p2": None, "n2": None, "finished": False
        }
        await query.edit_message_text(
            f"🧠 میز مسابقه اطلاعات ساخته شد!\\n👤 سازنده: {user.first_name}\\n"
            "بازیکن دوم برای پیوستن دکمه زیر را بزند.",
            reply_markup=duel_lobby_keyboard("dq", game_id)
        )
    elif data.startswith("dq_join_"):
        game_id = data.split("_", 2)[2]
        game = context.chat_data.get("active_duel_quiz")
        if not game or game["id"] != game_id:
            await query.answer("این میز دیگر فعال نیست.", show_alert=True)
            return
        if user.id == game["p1"]:
            await query.answer("نمی‌تونی با خودت مسابقه بدی.", show_alert=True)
            return
        if game["p2"] is not None:
            await query.answer("این میز پر شده.", show_alert=True)
            return
        game["p2"], game["n2"] = user.id, user.first_name
        await query.edit_message_text(
            f"🧠 مسابقه اطلاعات شروع شد!\\n{game['n1']} در برابر {game['n2']}\\n"
            "سؤال: بزرگ‌ترین سیاره منظومه شمسی کدام است؟\\n"
            "هر دو نفر پاسخ می‌دهند؛ اولین پاسخ درست برنده ۲۰ پوینت جایزه می‌شود.",
            reply_markup=duel_quiz_keyboard(game_id)
        )
    elif data.startswith("dq_answer_"):
        parts = data.split("_")
        if len(parts) != 4:
            return
        game_id, answer = parts[2], int(parts[3])
        game = context.chat_data.get("active_duel_quiz")
        if not game or game["id"] != game_id or game["p2"] is None or game["finished"]:
            await query.answer("این مسابقه دیگر فعال نیست.", show_alert=True)
            return
        if user.id not in (game["p1"], game["p2"]):
            await query.answer("این مسابقه مخصوص دو بازیکن ثبت‌شده است.", show_alert=True)
            return
        if answer != 1:
            await query.answer("پاسخ درست نیست؛ دوباره تلاش کن.", show_alert=True)
            return
        game["finished"] = True
        change_points(chat.id, user.id, 20)
        winner_name = game["n1"] if user.id == game["p1"] else game["n2"]
        context.chat_data.pop("active_duel_quiz", None)
        await query.edit_message_text(
            f"🧠 پاسخ درست: مشتری 🪐\\n🏆 {winner_name} زودتر جواب درست داد و ۲۰ پوینت جایزه گرفت!\\n"
            "هیچ پوینتی از بازنده کم نشد.",
            reply_markup=games_menu()
        )
    elif data == "detective_create":
        if context.chat_data.get("active_detective"):
            await query.answer("یک میز کارآگاه از قبل فعال است.", show_alert=True)
            return
        game_id = str(random.randint(100000, 999999))
        context.chat_data["active_detective"] = {
            "id": game_id, "p1": user.id, "n1": user.first_name,
            "p2": None, "n2": None, "finished": False
        }
        await query.edit_message_text(
            f"🕵️ میز کارآگاه ساخته شد!\n👤 سازنده: {user.first_name}\n"
            "بازیکن دوم برای پیوستن دکمه زیر را بزند.\n"
            "بعد از شروع، هر دو باید معمای کارآگاهی را حل کنند. برنده ۲۰ پوینت جایزه می‌گیرد؛ هیچ پوینتی کم نمی‌شود.",
            reply_markup=duel_lobby_keyboard("det", game_id)
        )
    elif data.startswith("det_join_"):
        game_id = data.split("_", 2)[2]
        game = context.chat_data.get("active_detective")
        if not game or game["id"] != game_id:
            await query.answer("این میز دیگر فعال نیست.", show_alert=True)
            return
        if user.id == game["p1"]:
            await query.answer("نمی‌تونی با خودت بازی کنی.", show_alert=True)
            return
        if game["p2"] is not None:
            await query.answer("این میز پر شده.", show_alert=True)
            return
        game["p2"], game["n2"] = user.id, user.first_name
        await query.edit_message_text(
            f"🕵️ پرونده باز شد!\n{game['n1']} در برابر {game['n2']}\n\n"
            "🔎 معما: من کلیدهای زیادی دارم، اما هیچ دری را باز نمی‌کنم. من چی هستم؟\n"
            "هر دو بازیکن می‌توانند پاسخ بدهند؛ اولین پاسخ درست برنده ۲۰ پوینت می‌گیرد.",
            reply_markup=detective_keyboard(game_id)
        )
    elif data.startswith("det_answer_"):
        parts = data.split("_")
        if len(parts) != 4:
            return
        game_id, answer = parts[2], int(parts[3])
        game = context.chat_data.get("active_detective")
        if not game or game["id"] != game_id or game["p2"] is None or game["finished"]:
            await query.answer("این پرونده دیگر فعال نیست.", show_alert=True)
            return
        if user.id not in (game["p1"], game["p2"]):
            await query.answer("این معما مخصوص دو بازیکن ثبت‌شده است.", show_alert=True)
            return
        if answer != 0:
            await query.answer("این گزینه درست نیست؛ دوباره فکر کن! 🔍", show_alert=True)
            return
        game["finished"] = True
        change_points(chat.id, user.id, 20)
        winner_name = game["n1"] if user.id == game["p1"] else game["n2"]
        context.chat_data.pop("active_detective", None)
        await query.edit_message_text(
            f"🕵️ پرونده حل شد! پاسخ درست: پیانو 🎹\n"
            f"🏆 {winner_name} زودتر معما را حل کرد و ۲۰ پوینت جایزه گرفت!\n"
            "هیچ پوینتی از بازنده کم نشد.",
            reply_markup=games_menu()
        )
    elif data == "guess_create":
        if context.chat_data.get("active_guess"):
            await query.answer("یک میز حدس عدد از قبل فعال است.", show_alert=True)
            return
        game_id = str(random.randint(100000, 999999))
        context.chat_data["active_guess"] = {
            "id": game_id, "p1": user.id, "n1": user.first_name,
            "p2": None, "n2": None, "picks": {}, "target": random.randint(1, 5)
        }
        await query.edit_message_text(
            f"🔢 میز حدس عدد ساخته شد!\n👤 سازنده: {user.first_name}\n"
            "بازیکن دوم برای پیوستن دکمه زیر را بزند.",
            reply_markup=duel_lobby_keyboard("gn", game_id)
        )
    elif data.startswith("gn_join_"):
        game_id = data.split("_", 2)[2]
        game = context.chat_data.get("active_guess")
        if not game or game["id"] != game_id:
            await query.answer("این میز دیگر فعال نیست.", show_alert=True)
            return
        if user.id == game["p1"]:
            await query.answer("نمی‌تونی با خودت بازی کنی.", show_alert=True)
            return
        if game["p2"] is not None:
            await query.answer("این میز پر شده.", show_alert=True)
            return
        game["p2"], game["n2"] = user.id, user.first_name
        await query.edit_message_text(
            f"🔢 {game['n1']} در برابر {game['n2']}\n"
            "یک عدد از ۱ تا ۵ انتخاب کنید؛ هرکس به عدد مخفی نزدیک‌تر باشد برنده ۲۰ پوینت می‌شود.",
            reply_markup=guess_number_keyboard(game_id)
        )
    elif data.startswith("gn_pick_"):
        parts = data.split("_")
        if len(parts) != 4:
            return
        game_id, pick = parts[2], int(parts[3])
        game = context.chat_data.get("active_guess")
        if not game or game["id"] != game_id or game["p2"] is None:
            await query.answer("این بازی دیگر فعال نیست.", show_alert=True)
            return
        if user.id not in (game["p1"], game["p2"]):
            await query.answer("این بازی مخصوص دو بازیکن ثبت‌شده است.", show_alert=True)
            return
        if user.id in game["picks"]:
            await query.answer("انتخابت قبلاً ثبت شده؛ منتظر حریف بمان.", show_alert=True)
            return
        game["picks"][user.id] = pick
        await query.answer("حدست ثبت شد!")
        if len(game["picks"]) < 2:
            await query.edit_message_text(
                "🔢 حدس یک بازیکن ثبت شد؛ منتظر بازیکن دوم هستیم.",
                reply_markup=guess_number_keyboard(game_id)
            )
            return
        p1, p2, target = game["p1"], game["p2"], game["target"]
        d1, d2 = abs(game["picks"][p1] - target), abs(game["picks"][p2] - target)
        if d1 < d2:
            change_points(chat.id, p1, 20)
            result = f"🏆 {game['n1']} برنده شد و ۲۰ پوینت جایزه گرفت!"
        elif d2 < d1:
            change_points(chat.id, p2, 20)
            result = f"🏆 {game['n2']} برنده شد و ۲۰ پوینت جایزه گرفت!"
        else:
            result = "🤝 مساوی شدید؛ این دور برنده‌ای نداشت."
        context.chat_data.pop("active_guess", None)
        await query.edit_message_text(
            f"🔢 عدد مخفی {target} بود.\n{game['n1']}: {game['picks'][p1]} | {game['n2']}: {game['picks'][p2]}\n\n"
            f"{result}\nهیچ پوینتی از کسی کم نشد.", reply_markup=games_menu()
        )
    elif data == "speed_create":
        if context.chat_data.get("active_speed"):
            await query.answer("یک میز سرعت عمل از قبل فعال است.", show_alert=True)
            return
        game_id = str(random.randint(100000, 999999))
        context.chat_data["active_speed"] = {
            "id": game_id, "p1": user.id, "n1": user.first_name,
            "p2": None, "n2": None
        }
        await query.edit_message_text(
            f"⚡ میز سرعت عمل ساخته شد!\n👤 سازنده: {user.first_name}\n"
            "بازیکن دوم برای شروع رقابت بپیوندد.",
            reply_markup=duel_lobby_keyboard("sp", game_id)
        )
    elif data.startswith("sp_join_"):
        game_id = data.split("_", 2)[2]
        game = context.chat_data.get("active_speed")
        if not game or game["id"] != game_id:
            await query.answer("این میز دیگر فعال نیست.", show_alert=True)
            return
        if user.id == game["p1"]:
            await query.answer("نمی‌تونی با خودت رقابت کنی.", show_alert=True)
            return
        if game["p2"] is not None:
            await query.answer("این میز پر شده.", show_alert=True)
            return
        game["p2"], game["n2"] = user.id, user.first_name
        await query.edit_message_text(
            f"⚡ رقابت شروع شد: {game['n1']} در برابر {game['n2']}\n"
            "هر دو بازیکن دکمه را بزنند؛ اولین نفر ۲۰ پوینت جایزه می‌گیرد!",
            reply_markup=speed_keyboard(game_id)
        )
    elif data.startswith("sp_hit_"):
        game_id = data.split("_", 2)[2]
        game = context.chat_data.get("active_speed")
        if not game or game["id"] != game_id or game["p2"] is None:
            await query.answer("این رقابت دیگر فعال نیست.", show_alert=True)
            return
        if user.id not in (game["p1"], game["p2"]):
            await query.answer("این رقابت مخصوص دو بازیکن ثبت‌شده است.", show_alert=True)
            return
        change_points(chat.id, user.id, 20)
        context.chat_data.pop("active_speed", None)
        await query.edit_message_text(
            f"⚡ {user.first_name} زودتر دکمه را زد و ۲۰ پوینت جایزه گرفت!\n"
            "هیچ پوینتی از بازیکن دیگر کم نشد.", reply_markup=games_menu()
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


CARD_POOL = {
    "cat_ninja": ("🥷 گربه نینجا", "معمولی"),
    "cat_king": ("👑 گربه پادشاه", "کمیاب"),
    "space_cat": ("🚀 گربه فضایی", "کمیاب"),
    "dragon_cat": ("🐉 گربه اژدهایی", "حماسی"),
    "ghost_cat": ("👻 گربه شبح", "معمولی"),
    "gold_cat": ("🌟 گربه طلایی", "افسانه‌ای"),
    "ice_cat": ("❄️ گربه یخی", "حماسی"),
    "pixel_cat": ("👾 گربه پیکسلی", "معمولی"),
}

async def pet_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id, user = update.effective_chat.id, update.effective_user
    ensure_player(chat_id, user)
    with db() as conn:
        conn.execute("INSERT OR IGNORE INTO pets(chat_id,user_id) VALUES(?,?)", (chat_id,user.id))
        pet = conn.execute("SELECT pet_name,pet_xp FROM pets WHERE chat_id=? AND user_id=?", (chat_id,user.id)).fetchone()
    name, xp = pet
    level = xp // 50 + 1
    progress = xp % 50
    await update.message.reply_text(
        f"🐈 <b>رفیق پشمالوی تو</b>\n━━━━━━━━━━━━━━\n"
        f"😺 اسم: {name}\n🌟 سطح: {level}\n✨ تجربه: {xp}\n📈 پیشرفت تا سطح بعد: {progress}/50\n━━━━━━━━━━━━━━\n\n"
        "✏️ تغییر اسم: /petname اسم جدید\n🍎 غذای روزانه و تجربه رایگان: /petfeed"
    )

async def petname_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id, user = update.effective_chat.id, update.effective_user
    ensure_player(chat_id, user)
    name = " ".join(context.args).strip()
    if not name or len(name) > 20:
        await update.message.reply_text("اسم پت باید بین ۱ تا ۲۰ کاراکتر باشد. نمونه: /petname میمی")
        return
    with db() as conn:
        conn.execute("INSERT OR IGNORE INTO pets(chat_id,user_id) VALUES(?,?)", (chat_id,user.id))
        conn.execute("UPDATE pets SET pet_name=? WHERE chat_id=? AND user_id=?", (name,chat_id,user.id))
    await update.message.reply_text(f"🐈 اسم پتت شد: {name}")

async def petfeed_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id, user = update.effective_chat.id, update.effective_user
    ensure_player(chat_id, user)
    today = datetime.now(timezone.utc).date().isoformat()
    with db() as conn:
        conn.execute("INSERT OR IGNORE INTO pets(chat_id,user_id) VALUES(?,?)", (chat_id,user.id))
        row = conn.execute("SELECT fed_date,pet_name,pet_xp FROM pets WHERE chat_id=? AND user_id=?", (chat_id,user.id)).fetchone()
        if row[0] == today:
            await update.message.reply_text("🍎 امروز به پتت غذا دادی! فردا دوباره می‌تونی ۱۰ تجربه بگیری.")
            return
        conn.execute("UPDATE pets SET pet_xp=pet_xp+10,fed_date=? WHERE chat_id=? AND user_id=?", (today,chat_id,user.id))
        new_xp = row[2] + 10
    old_level, new_level = row[2] // 50 + 1, new_xp // 50 + 1
    msg = f"🍎 {row[1]} غذا خورد و ۱۰ تجربه گرفت!\nسطح فعلی: {new_level}"
    if new_level > old_level:
        msg += "\n🎉 پتت یک سطح ارتقا پیدا کرد!"
    await update.message.reply_text(msg)

async def cardpack_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id, user = update.effective_chat.id, update.effective_user
    ensure_player(chat_id, user)
    today = datetime.now(timezone.utc).date().isoformat()
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        claimed = conn.execute("SELECT 1 FROM cardpack_claims WHERE chat_id=? AND user_id=? AND claim_date=?", (chat_id,user.id,today)).fetchone()
        if claimed:
            await update.message.reply_text("🃏 بسته کارت رایگان امروزت رو گرفتی؛ فردا دوباره بیا!")
            return
        # Weighted rarity, but every card is a free cosmetic collectible.
        card_id = random.choices(
            ["cat_ninja","cat_king","space_cat","dragon_cat","ghost_cat","gold_cat","ice_cat","pixel_cat"],
            weights=[25,15,15,7,18,3,7,10], k=1
        )[0]
        conn.execute("INSERT INTO cardpack_claims(chat_id,user_id,claim_date) VALUES(?,?,?)", (chat_id,user.id,today))
        conn.execute("INSERT INTO cards(chat_id,user_id,card_id,quantity) VALUES(?,?,?,1) ON CONFLICT(chat_id,user_id,card_id) DO UPDATE SET quantity=quantity+1", (chat_id,user.id,card_id))
    label, rarity = CARD_POOL[card_id]
    await update.message.reply_text(f"🎊 چه شانسی! بسته کارتت باز شد!\n\n🃏 کارت تازه: {label}\n💎 درجه کمیابی: {rarity}\n\nبرای دیدن آلبومت /cards رو بزن و برای نمایش این کارت /equipcard {card_id} رو وارد کن.")

async def cards_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id, user = update.effective_chat.id, update.effective_user
    ensure_player(chat_id,user)
    with db() as conn:
        rows = conn.execute("SELECT card_id,quantity FROM cards WHERE chat_id=? AND user_id=? AND quantity>0 ORDER BY card_id", (chat_id,user.id)).fetchall()
    if not rows:
        await update.message.reply_text("🃏 هنوز کارتی نداری. بسته رایگان روزانه: /cardpack")
        return
    lines = ["🃏 <b>آلبوم افتخارات تو</b>\nاین کارت‌ها رو تا الان جمع کردی:"]
    for cid, qty in rows:
        label, rarity = CARD_POOL.get(cid,(cid,"نامشخص"))
        lines.append(f"• {label} ×{qty} — {rarity} — شناسه: {cid}")
    lines.append("\nبرای نمایش کارت در پروفایل: /equipcard شناسه")
    await update.message.reply_text("\n".join(lines))

async def equipcard_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id, user = update.effective_chat.id, update.effective_user
    ensure_player(chat_id,user)
    if not context.args or context.args[0] not in CARD_POOL:
        await update.message.reply_text("شناسه کارت را وارد کن. شناسه‌ها در /cards دیده می‌شوند.")
        return
    cid = context.args[0]
    with db() as conn:
        owned = conn.execute("SELECT quantity FROM cards WHERE chat_id=? AND user_id=? AND card_id=?", (chat_id,user.id,cid)).fetchone()
        if not owned or owned[0] < 1:
            await update.message.reply_text("این کارت در کلکسیونت نیست؛ اول /cardpack را امتحان کن.")
            return
        conn.execute("INSERT INTO player_settings(chat_id,user_id,equipped_card) VALUES(?,?,?) ON CONFLICT(chat_id,user_id) DO UPDATE SET equipped_card=excluded.equipped_card", (chat_id,user.id,cid))
    await update.message.reply_text(f"✨ کارت {CARD_POOL[cid][0]} روی پروفایلت فعال شد!")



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
    app.add_handler(CommandHandler("shop", shop_cmd))
    app.add_handler(CommandHandler("inventory", inventory_cmd))
    app.add_handler(CommandHandler("profile", profile_cmd))
    app.add_handler(CommandHandler("gift", gift_item))
    app.add_handler(CommandHandler("equip", equip_item))
    app.add_handler(CommandHandler("gifts", gifts_cmd))
    app.add_handler(CommandHandler("giftbox", giftbox_cmd))
    app.add_handler(CommandHandler("equipgift", equipgift_cmd))
    app.add_handler(CommandHandler("unequipgift", unequipgift_cmd))
    app.add_handler(CommandHandler("missions", missions_cmd))
    app.add_handler(CommandHandler("missionclaim", mission_claim))
    app.add_handler(CommandHandler("league", league_cmd))
    app.add_handler(CommandHandler("room", room_cmd))
    app.add_handler(CommandHandler("team", team_cmd))
    app.add_handler(CommandHandler("teamjoin", teamjoin_cmd))
    app.add_handler(CommandHandler("teamleave", teamleave_cmd))
    app.add_handler(CommandHandler("teamtop", teamtop_cmd))
    app.add_handler(CommandHandler("pet", pet_cmd))
    app.add_handler(CommandHandler("petname", petname_cmd))
    app.add_handler(CommandHandler("petfeed", petfeed_cmd))
    app.add_handler(CommandHandler("cardpack", cardpack_cmd))
    app.add_handler(CommandHandler("cards", cards_cmd))
    app.add_handler(CommandHandler("equipcard", equipcard_cmd))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_error_handler(error_handler)
    log.info("کت‌پوینت آماده‌ی بازیه!")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
