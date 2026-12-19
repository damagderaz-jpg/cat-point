
import os
import re
import random
import sqlite3
import logging
import hashlib
from datetime import datetime, date, timedelta

from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup
)
from telegram.constants import ChatType
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, ContextTypes, filters
)

# =====================================================
# CAT BOT - SINGLE FILE EDITION
# =====================================================

TOKEN = os.getenv("BOT_TOKEN", "")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))
DB_FILE = "cat_bot.db"

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("CATBOT")

GIFTS = {
    "cat": ("🐱 کت معمولی", 50, 5),
    "cute": ("😻 کت ناز", 100, 10),
    "gold": ("🐈 کت طلایی", 250, 25),
    "royal": ("👑 کت سلطنتی", 500, 50),
    "diamond": ("💎 کت الماسی", 1000, 100),
}

ELEMENTS = ["آتش", "یخ", "سم", "سایه", "نور"]

PERKS = {
    "تانک": "افزایش HP فانتزی",
    "سرعتی": "افزایش XP مأموریت",
    "درمانگر": "افزایش پاداش درمان",
    "شانس": "افزایش شانس جایزه ثابت",
}

FONT_MAP = {
    "bold": str.maketrans(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
        "𝗔𝗕𝗖𝗗𝗘𝗙𝗚𝗛𝗜𝗝𝗞𝗟𝗠𝗡𝗢𝗣𝗤𝗥𝗦𝗧𝗨𝗩𝗪𝗫𝗬𝗭"
        "𝗮𝗯𝗰𝗱𝗲𝗳𝗴𝗵𝗶𝗷𝗸𝗹𝗺𝗻𝗼𝗽𝗾𝗿𝘀𝘁𝘂𝘃𝘄𝘅𝘆𝘇"
    ),
    "italic": str.maketrans(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz",
        "𝘈𝘉𝘊𝘋𝘌𝘍𝘎𝘏𝘐𝘑𝘒𝘓𝘔𝘕𝘖𝘗𝘘𝘙𝘚𝘛𝘜𝘝𝘞𝘟𝘠𝘡"
        "𝘢𝘣𝘤𝘥𝘦𝘧𝘨𝘩𝘪𝘫𝘬𝘭𝘮𝘯𝘰𝘱𝘲𝘳𝘴𝘵𝘶𝘷𝘸𝘹𝘺𝘻"
    )
}

# =====================================================
# DATABASE
# =====================================================

def db():
    con = sqlite3.connect(DB_FILE, timeout=20)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


def init_db():
    con = db()

    con.executescript("""
    CREATE TABLE IF NOT EXISTS users(
        id INTEGER PRIMARY KEY,
        username TEXT DEFAULT '',
        name TEXT DEFAULT '',
        coins INTEGER DEFAULT 100,
        gems INTEGER DEFAULT 0,
        points INTEGER DEFAULT 0,
        xp INTEGER DEFAULT 0,
        level INTEGER DEFAULT 1,
        streak INTEGER DEFAULT 0,
        last_daily TEXT DEFAULT '',
        banned INTEGER DEFAULT 0,
        perk TEXT DEFAULT '',
        title TEXT DEFAULT '',
        badge TEXT DEFAULT '',
        art_profile INTEGER DEFAULT 0,
        created TEXT DEFAULT ''
    );

    CREATE TABLE IF NOT EXISTS gifts(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sender INTEGER,
        receiver INTEGER,
        gift TEXT,
        points INTEGER,
        created TEXT
    );

    CREATE TABLE IF NOT EXISTS inventory(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        item TEXT,
        amount INTEGER DEFAULT 1
    );

    CREATE TABLE IF NOT EXISTS tasks(
        user_id INTEGER,
        task_date TEXT,
        task_name TEXT,
        progress INTEGER DEFAULT 0,
        target INTEGER DEFAULT 1,
        reward INTEGER DEFAULT 50,
        claimed INTEGER DEFAULT 0,
        PRIMARY KEY(user_id, task_date, task_name)
    );

    CREATE TABLE IF NOT EXISTS squads(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE,
        leader INTEGER,
        treasury INTEGER DEFAULT 0,
        banner TEXT DEFAULT '🐱',
        level INTEGER DEFAULT 1,
        mine_balance INTEGER DEFAULT 0,
        last_mine TEXT DEFAULT ''
    );

    CREATE TABLE IF NOT EXISTS squad_members(
        squad_id INTEGER,
        user_id INTEGER UNIQUE,
        role TEXT DEFAULT 'عضو',
        joined TEXT,
        PRIMARY KEY(squad_id,user_id)
    );

    CREATE TABLE IF NOT EXISTS squad_log(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        squad_id INTEGER,
        user_id INTEGER,
        action TEXT,
        amount INTEGER DEFAULT 0,
        created TEXT
    );

    CREATE TABLE IF NOT EXISTS codes(
        code TEXT PRIMARY KEY,
        reward_type TEXT,
        amount INTEGER,
        max_uses INTEGER,
        uses INTEGER DEFAULT 0
    );

    CREATE TABLE IF NOT EXISTS code_users(
        code TEXT,
        user_id INTEGER,
        PRIMARY KEY(code,user_id)
    );

    CREATE TABLE IF NOT EXISTS polls(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER,
        creator INTEGER,
        question TEXT,
        options TEXT,
        votes TEXT DEFAULT '{}'
    );

    CREATE TABLE IF NOT EXISTS art(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        owner INTEGER,
        file_id TEXT,
        name TEXT,
        price INTEGER DEFAULT 0,
        for_sale INTEGER DEFAULT 0
    );

    CREATE TABLE IF NOT EXISTS bosses(
        chat_id INTEGER PRIMARY KEY,
        name TEXT,
        hp INTEGER,
        max_hp INTEGER,
        active INTEGER DEFAULT 1,
        winner INTEGER DEFAULT 0,
        last_hit INTEGER DEFAULT 0
    );

    CREATE TABLE IF NOT EXISTS boss_damage(
        chat_id INTEGER,
        user_id INTEGER,
        damage INTEGER DEFAULT 0,
        PRIMARY KEY(chat_id,user_id)
    );

    CREATE TABLE IF NOT EXISTS league(
        user_id INTEGER,
        week TEXT,
        score INTEGER DEFAULT 0,
        division TEXT DEFAULT 'برنز',
        PRIMARY KEY(user_id,week)
    );

    CREATE TABLE IF NOT EXISTS weekly_rewards(
        user_id INTEGER,
        week TEXT,
        PRIMARY KEY(user_id,week)
    );

    CREATE TABLE IF NOT EXISTS friendships(
        user_id INTEGER,
        friend_id INTEGER,
        created TEXT,
        PRIMARY KEY(user_id,friend_id)
    );

    CREATE TABLE IF NOT EXISTS loans(
        user_id INTEGER PRIMARY KEY,
        amount INTEGER,
        due TEXT
    );
    """)

    con.commit()
    con.close()


# =====================================================
# USER HELPERS
# =====================================================

def register(user):
    con = db()
    con.execute("""
        INSERT INTO users(id,username,name,created)
        VALUES(?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET
        username=excluded.username,
        name=excluded.name
    """, (
        user.id,
        user.username or "",
        user.first_name or "Cat",
        datetime.now().isoformat()
    ))
    con.commit()
    con.close()


def get_user(uid):
    con = db()
    result = con.execute(
        "SELECT * FROM users WHERE id=?", (uid,)
    ).fetchone()
    con.close()
    return result


def banned(uid):
    u = get_user(uid)
    return not u or bool(u["banned"])


def add_coins(uid, amount):
    con = db()
    con.execute(
        "UPDATE users SET coins=coins+? WHERE id=?",
        (amount, uid)
    )
    con.commit()
    con.close()


def add_gems(uid, amount):
    con = db()
    con.execute(
        "UPDATE users SET gems=gems+? WHERE id=?",
        (amount, uid)
    )
    con.commit()
    con.close()


def add_xp(uid, amount):
    con = db()
    con.execute(
        "UPDATE users SET xp=xp+? WHERE id=?",
        (amount, uid)
    )
    row = con.execute(
        "SELECT xp,level FROM users WHERE id=?", (uid,)
    ).fetchone()

    new_level = 1 + row["xp"] // 200

    if new_level > row["level"]:
        con.execute(
            "UPDATE users SET level=? WHERE id=?",
            (new_level, uid)
        )
        con.execute(
            "INSERT INTO inventory(user_id,item,amount) VALUES(?,?,1)",
            (uid, "جعبه سطح")
        )

    con.commit()
    con.close()
    return new_level


def add_points(uid, amount):
    con = db()
    con.execute(
        "UPDATE users SET points=points+? WHERE id=?",
        (amount, uid)
    )
    con.commit()
    con.close()


def add_item(uid, item, amount=1):
    con = db()
    row = con.execute(
        "SELECT id FROM inventory WHERE user_id=? AND item=?",
        (uid, item)
    ).fetchone()

    if row:
        con.execute(
            "UPDATE inventory SET amount=amount+? WHERE id=?",
            (amount, row["id"])
        )
    else:
        con.execute(
            "INSERT INTO inventory(user_id,item,amount) VALUES(?,?,?)",
            (uid, item, amount)
        )

    con.commit()
    con.close()


def get_squad(uid):
    con = db()
    row = con.execute("""
        SELECT s.* FROM squads s
        JOIN squad_members m ON s.id=m.squad_id
        WHERE m.user_id=?
    """, (uid,)).fetchone()
    con.close()
    return row


def is_owner(uid):
    return uid == OWNER_ID


# =====================================================
# MENUS
# =====================================================

def menu():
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
            InlineKeyboardButton("📈 پیشرفت", callback_data="progress"),
            InlineKeyboardButton("🏆 لیگ", callback_data="league")
        ],
        [
            InlineKeyboardButton("👥 اسکواد", callback_data="squad"),
            InlineKeyboardButton("🎒 انبار", callback_data="inventory")
        ],
        [
            InlineKeyboardButton("🎁 جعبه‌های من", callback_data="boxes"),
            InlineKeyboardButton("📜 راهنما", callback_data="help")
        ]
    ])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    register(user)

    if banned(user.id):
        await update.message.reply_text("🚫 حسابت مسدود است.")
        return

    await update.message.reply_text(
        f"😻 سلام {user.first_name}!\n"
        "به دنیای CAT BOT خوش اومدی!\n\n"
        "برای شروع از منوی زیر استفاده کن.",
        reply_markup=menu()
    )


# =====================================================
# PROFILE / WALLET / INVENTORY
# =====================================================

async def show_profile(message, uid):
    u = get_user(uid)
    text = (
        f"👤 پروفایل {u['name']}\n\n"
        f"🪙 GP: {u['coins']}\n"
        f"💎 جم: {u['gems']}\n"
        f"⭐ پوینت: {u['points']}\n"
        f"✨ XP: {u['xp']}\n"
        f"🏅 سطح: {u['level']}\n"
        f"🔥 استریک: {u['streak']}\n"
        f"🎖 لقب: {u['title'] or 'ندارد'}\n"
        f"🏷 نشان: {u['badge'] or 'ندارد'}"
    )
    await message.reply_text(text)


async def show_wallet(message, uid):
    u = get_user(uid)
    await message.reply_text(
        "💰 کیف پول CAT\n\n"
        f"🪙 GP: {u['coins']}\n"
        f"💎 جم: {u['gems']}\n"
        f"⭐ پوینت: {u['points']}"
    )


async def show_inventory(message, uid):
    con = db()
    rows = con.execute(
        "SELECT item,amount FROM inventory WHERE user_id=?",
        (uid,)
    ).fetchall()
    con.close()

    text = "🎒 انبار تو\n\n"
    if not rows:
        text += "انبار خالی است."
    else:
        for r in rows:
            text += f"• {r['item']} × {r['amount']}\n"

    await message.reply_text(text)


# =====================================================
# GIFTS
# =====================================================

async def send_gift(update, context, args):
    msg = update.effective_message
    sender = update.effective_user

    if not msg.reply_to_message:
        await msg.reply_text("برای ارسال گیفت باید روی پیام گیرنده ریپلای کنی.")
        return

    if not args:
        await msg.reply_text("مثال: ریپلای کن و بنویس کت cat")
        return

    key = args[0].lower()
    if key not in GIFTS:
        await msg.reply_text("گیفت پیدا نشد. cat / cute / gold / royal / diamond")
        return

    receiver = msg.reply_to_message.from_user

    if receiver.is_bot or receiver.id == sender.id:
        await msg.reply_text("این گیرنده مجاز نیست.")
        return

    register(receiver)
    name, price, points = GIFTS[key]

    con = db()
    try:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "SELECT coins FROM users WHERE id=?", (sender.id,)
        ).fetchone()

        if row["coins"] < price:
            con.rollback()
            await msg.reply_text("❌ سکه کافی نداری.")
            return

        con.execute(
            "UPDATE users SET coins=coins-? WHERE id=?",
            (price, sender.id)
        )
        con.execute(
            "UPDATE users SET points=points+? WHERE id=?",
            (points, receiver.id)
        )
        con.execute("""
            INSERT INTO gifts(sender,receiver,gift,points,created)
            VALUES(?,?,?,?,?)
        """, (
            sender.id, receiver.id, key, points,
            datetime.now().isoformat()
        ))
        con.commit()
    except Exception:
        con.rollback()
        log.exception("gift transaction")
        await msg.reply_text("ارسال گیفت انجام نشد.")
        return
    finally:
        con.close()

    add_xp(sender.id, 5)
    add_xp(receiver.id, 5)

    await msg.reply_text(
        f"🎁 {name} برای {receiver.first_name} ارسال شد!\n"
        f"⭐ گیرنده +{points} پوینت گرفت."
    )

    try:
        await context.bot.send_message(
            receiver.id,
            f"🎉 یک گیفت از {sender.first_name} گرفتی!\n"
            f"{name}\n⭐ +{points} پوینت"
        )
    except Exception:
        pass


# =====================================================
# DAILY / TASKS / PROGRESS
# =====================================================

async def checkin(message, uid):
    today = date.today()
    yesterday = today - timedelta(days=1)

    con = db()
    u = con.execute(
        "SELECT streak,last_daily FROM users WHERE id=?",
        (uid,)
    ).fetchone()

    if u["last_daily"] == today.isoformat():
        con.close()
        await message.reply_text("⏳ امروز چک‌این کردی.")
        return

    streak = u["streak"] + 1 if u["last_daily"] == yesterday.isoformat() else 1
    reward = 100 + min(streak, 14) * 10

    con.execute("""
        UPDATE users SET streak=?,last_daily=?,coins=coins+?
        WHERE id=?
    """, (streak, today.isoformat(), reward, uid))

    if streak == 14:
        con.execute(
            "INSERT INTO inventory(user_id,item,amount) VALUES(?,?,1)",
            (uid, "جعبه ویژه")
        )

    con.commit()
    con.close()

    add_xp(uid, 20)

    await message.reply_text(
        f"🎉 چک‌این موفق!\n"
        f"🔥 استریک: {streak}\n"
        f"🪙 جایزه: {reward} GP\n"
        + ("🎁 جایزه ویژه روز ۱۴ دریافت کردی!" if streak == 14 else "")
    )


def ensure_tasks(uid):
    today = date.today().isoformat()
    con = db()
    tasks = [
        ("ارسال گیفت", 1, 50),
        ("ارسال پیام در گروه", 5, 40),
        ("جمع‌آوری XP", 50, 60),
    ]
    for name, target, reward in tasks:
        con.execute("""
            INSERT OR IGNORE INTO tasks
            (user_id,task_date,task_name,target,reward)
            VALUES(?,?,?,?,?)
        """, (uid, today, name, target, reward))
    con.commit()
    con.close()


async def show_tasks(message, uid):
    ensure_tasks(uid)
    today = date.today().isoformat()

    con = db()
    rows = con.execute("""
        SELECT * FROM tasks WHERE user_id=? AND task_date=?
    """, (uid, today)).fetchall()
    con.close()

    text = "📋 مأموریت‌های امروز\n\n"
    for r in rows:
        status = "✅ دریافت شد" if r["claimed"] else (
            "🎁 آماده دریافت" if r["progress"] >= r["target"] else "⏳ در حال انجام"
        )
        text += (
            f"• {r['task_name']}\n"
            f"پیشرفت: {r['progress']}/{r['target']}\n"
            f"جایزه: {r['reward']} GP\n{status}\n\n"
        )

    text += "برای دریافت مأموریت تکمیل‌شده: کت دریافت تسک"
    await message.reply_text(text)


async def claim_task(message, uid):
    today = date.today().isoformat()
    ensure_tasks(uid)

    con = db()
    rows = con.execute("""
        SELECT * FROM tasks
        WHERE user_id=? AND task_date=? AND claimed=0
        AND progress>=target
    """, (uid, today)).fetchall()

    total = sum(r["reward"] for r in rows)

    if total:
        con.execute("""
            UPDATE tasks SET claimed=1
            WHERE user_id=? AND task_date=? AND claimed=0
            AND progress>=target
        """, (uid, today))
        con.execute(
            "UPDATE users SET coins=coins+? WHERE id=?",
            (total, uid)
        )

    con.commit()
    con.close()

    await message.reply_text(
        f"🎉 {total} GP جایزه گرفتی!" if total else "فعلاً مأموریت تکمیل‌شده‌ای نداری."
    )


# =====================================================
# LEAGUE
# =====================================================

def current_week():
    today = date.today()
    return f"{today.isocalendar().year}-{today.isocalendar().week}"


def league_add(uid, score):
    week = current_week()
    con = db()
    con.execute("""
        INSERT INTO league(user_id,week,score)
        VALUES(?,?,?)
        ON CONFLICT(user_id,week)
        DO UPDATE SET score=score+excluded.score
    """, (uid, week, score))
    con.commit()
    con.close()


async def show_league(message, uid):
    week = current_week()
    con = db()

    rows = con.execute("""
        SELECT l.*,u.name FROM league l
        JOIN users u ON u.id=l.user_id
        WHERE week=? ORDER BY score DESC LIMIT 10
    """, (week,)).fetchall()

    mine = con.execute(
        "SELECT score,division FROM league WHERE user_id=? AND week=?",
        (uid, week)
    ).fetchone()

    con.close()

    text = "🏆 لیگ هفتگی CAT\n\n"
    text += f"امتیاز تو: {mine['score'] if mine else 0}\n"
    text += f"دسته: {mine['division'] if mine else 'برنز'}\n\n"

    for i, r in enumerate(rows, 1):
        text += f"{i}. {r['name']} — {r['score']} امتیاز\n"

    await message.reply_text(text)


# =====================================================
# SQUADS
# =====================================================

async def create_squad(message, uid, name):
    if get_squad(uid):
        await message.reply_text("قبلاً عضو یک اسکواد هستی.")
        return

    name = name.strip()[:30]
    if len(name) < 2:
        await message.reply_text("اسم اسکواد حداقل دو حرف باشد.")
        return

    con = db()
    try:
        cur = con.execute(
            "INSERT INTO squads(name,leader) VALUES(?,?)",
            (name, uid)
        )
        sid = cur.lastrowid
        con.execute("""
            INSERT INTO squad_members(squad_id,user_id,role,joined)
            VALUES(?,?,?,?)
        """, (sid, uid, "رهبر", datetime.now().isoformat()))
        con.commit()
        await message.reply_text(f"👥 اسکواد «{name}» ساخته شد!")
    except sqlite3.IntegrityError:
        await message.reply_text("این اسم قبلاً استفاده شده.")
    finally:
        con.close()


async def squad_info(message, uid):
    s = get_squad(uid)
    if not s:
        await message.reply_text("هنوز عضو اسکوادی نیستی.")
        return

    con = db()
    members = con.execute("""
        SELECT u.name,m.role FROM squad_members m
        JOIN users u ON u.id=m.user_id
        WHERE m.squad_id=?
    """, (s["id"],)).fetchall()
    con.close()

    text = (
        f"{s['banner']} اسکواد {s['name']}\n"
        f"🏅 سطح: {s['level']}\n"
        f"🏦 صندوق: {s['treasury']} GP\n"
        f"⛏ GP آماده برداشت: {s['mine_balance']}\n\n"
        "اعضا:\n"
    )
    for m in members:
        text += f"• {m['name']} — {m['role']}\n"

    await message.reply_text(text)


async def squad_invite(message, uid):
    s = get_squad(uid)
    target_msg = message.reply_to_message

    if not s or not target_msg:
        await message.reply_text("باید روی پیام فرد موردنظر ریپلای کنی و عضو اسکواد باشی.")
        return

    if s["leader"] != uid:
        await message.reply_text("فقط رهبر می‌تواند عضو دعوت کند.")
        return

    target = target_msg.from_user
    register(target)

    if get_squad(target.id):
        await message.reply_text("این کاربر عضو اسکواد دیگری است.")
        return

    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton(
            "✅ قبول دعوت",
            callback_data=f"join:{s['id']}:{target.id}"
        )
    ]])

    await message.reply_text(
        f"👥 {target.first_name} برای عضویت در {s['name']} دعوت شد.",
        reply_markup=kb
    )


async def squad_deposit(message, uid, amount):
    s = get_squad(uid)
    if not s:
        await message.reply_text("عضو اسکواد نیستی.")
        return

    u = get_user(uid)
    if amount is None:
        await message.reply_text(f"🏦 موجودی صندوق: {s['treasury']} GP")
        return

    if amount <= 0 or u["coins"] < amount:
        await message.reply_text("مقدار نامعتبر یا موجودی ناکافی.")
        return

    con = db()
    try:
        con.execute("BEGIN IMMEDIATE")
        con.execute("UPDATE users SET coins=coins-? WHERE id=?", (amount, uid))
        con.execute("UPDATE squads SET treasury=treasury+? WHERE id=?", (amount, s["id"]))
        con.execute("""
            INSERT INTO squad_log(squad_id,user_id,action,amount,created)
            VALUES(?,?,?,?,?)
        """, (s["id"], uid, "واریز", amount, datetime.now().isoformat()))
        con.commit()
    except Exception:
        con.rollback()
        await message.reply_text("تراکنش انجام نشد.")
        return
    finally:
        con.close()

    await message.reply_text(f"✅ {amount} GP به صندوق واریز شد.")


async def squad_withdraw(message, uid):
    s = get_squad(uid)
    if not s:
        await message.reply_text("عضو اسکواد نیستی.")
        return

    con = db()
    row = con.execute(
        "SELECT role FROM squad_members WHERE squad_id=? AND user_id=?",
        (s["id"], uid)
    ).fetchone()

    if row["role"] not in ("رهبر", "خزانه‌دار"):
        con.close()
        await message.reply_text("اجازه برداشت نداری.")
        return

    con.execute("BEGIN IMMEDIATE")
    fresh = con.execute(
        "SELECT treasury FROM squads WHERE id=?", (s["id"],)
    ).fetchone()

    amount = fresh["treasury"]
    con.execute("UPDATE squads SET treasury=0 WHERE id=?", (s["id"],))
    con.execute("UPDATE users SET coins=coins+? WHERE id=?", (amount, uid))
    con.commit()
    con.close()

    await message.reply_text(f"🏦 {amount} GP برداشت شد.")


async def squad_mine(message, uid):
    s = get_squad(uid)
    if not s:
        await message.reply_text("عضو اسکواد نیستی.")
        return

    con = db()
    row = con.execute(
        "SELECT last_mine,mine_balance FROM squads WHERE id=?",
        (s["id"],)
    ).fetchone()

    now = datetime.now()
    last = datetime.fromisoformat(row["last_mine"]) if row["last_mine"] else now - timedelta(minutes=10)
    periods = min(int((now-last).total_seconds() // 600), 100)

    if periods <= 0:
        con.close()
        await message.reply_text(
            f"⛏ هنوز GP جدید آماده نیست.\nموجودی استخراج‌شده: {row['mine_balance']}"
        )
        return

    produced = periods * 10
    con.execute("""
        UPDATE squads SET mine_balance=mine_balance+?,
        last_mine=? WHERE id=?
    """, (produced, now.isoformat(), s["id"]))
    con.commit()
    con.close()

    await message.reply_text(
        f"⛏ معدن اسکواد {produced} GP تولید کرد.\n"
        "برای برداشت بنویس: کت استخراج"
    )


async def squad_collect(message, uid):
    s = get_squad(uid)
    if not s:
        await message.reply_text("عضو اسکواد نیستی.")
        return

    con = db()
    con.execute("BEGIN IMMEDIATE")
    row = con.execute(
        "SELECT mine_balance FROM squads WHERE id=?", (s["id"],)
    ).fetchone()
    amount = row["mine_balance"]

    if amount <= 0:
        con.rollback()
        con.close()
        await message.reply_text("معدن هنوز چیزی تولید نکرده.")
        return

    con.execute(
        "UPDATE squads SET mine_balance=0,treasury=treasury+? WHERE id=?",
        (amount, s["id"])
    )
    con.commit()
    con.close()

    await message.reply_text(f"⛏ {amount} GP به صندوق اسکواد اضافه شد.")


# =====================================================
# BOSS - FANTASY COOPERATIVE EVENT
# =====================================================

async def boss_start(message):
    if message.chat.type == ChatType.PRIVATE:
        await message.reply_text("باس گروهی فقط در گروه فعال می‌شود.")
        return

    con = db()
    row = con.execute(
        "SELECT * FROM bosses WHERE chat_id=? AND active=1",
        (message.chat_id,)
    ).fetchone()

    if row:
        con.close()
        await message.reply_text("یک باس در این گروه فعال است.")
        return

    hp = 1000
    con.execute("""
        INSERT OR REPLACE INTO bosses
        (chat_id,name,hp,max_hp,active)
        VALUES(?,?,?,?,1)
    """, (message.chat_id, "Shadow Cat", hp, hp))
    con.commit()
    con.close()

    await message.reply_text(
        "🌑 Shadow Boss ظاهر شد!\n"
        "برای شرکت در چالش بنویس: کت ضربه"
    )


async def boss_hit(message, uid):
    con = db()
    boss = con.execute(
        "SELECT * FROM bosses WHERE chat_id=? AND active=1",
        (message.chat_id,)
    ).fetchone()

    if not boss:
        con.close()
        await message.reply_text("باسی در این گروه فعال نیست.")
        return

    damage = random.randint(20, 60)
    hp = max(0, boss["hp"] - damage)

    con.execute(
        "UPDATE bosses SET hp=?,last_hit=? WHERE chat_id=?",
        (hp, uid, message.chat_id)
    )
    con.execute("""
        INSERT INTO boss_damage(chat_id,user_id,damage)
        VALUES(?,?,?)
        ON CONFLICT(chat_id,user_id)
        DO UPDATE SET damage=damage+excluded.damage
    """, (message.chat_id, uid, damage))

    if hp == 0:
        con.execute(
            "UPDATE bosses SET active=0,winner=? WHERE chat_id=?",
            (uid, message.chat_id)
        )
        con.execute(
            "UPDATE users SET coins=coins+300,xp=xp+100 WHERE id=?",
            (uid,)
        )
        con.commit()
        con.close()
        await message.reply_text(
            f"🌑 باس شکست خورد!\n"
            f"آخرین ضربه از {message.from_user.first_name}\n"
            "🎁 +300 GP و +100 XP"
        )
        return

    con.commit()
    con.close()

    league_add(uid, 5)
    await message.reply_text(
        f"✨ {message.from_user.first_name} به باس {damage} امتیاز آسیب فانتزی زد!\n"
        f"❤️ انرژی باس: {hp}/{boss['max_hp']}"
    )


async def boss_status(message):
    con = db()
    boss = con.execute(
        "SELECT * FROM bosses WHERE chat_id=? AND active=1",
        (message.chat_id,)
    ).fetchone()
    con.close()

    if not boss:
        await message.reply_text("فعلاً باس فعالی وجود ندارد.")
        return

    await message.reply_text(
        f"🌑 {boss['name']}\n"
        f"❤️ انرژی: {boss['hp']}/{boss['max_hp']}"
    )


# =====================================================
# ENTERTAINMENT
# =====================================================

async def magic(message, question):
    answers = [
        "حتماً! ✨", "احتمالش زیاده 😺",
        "فعلاً نه 🙀", "بعداً دوباره بپرس!",
        "نشونه‌ها مثبتن 🌟", "نمی‌تونم پیش‌بینی کنم!"
    ]
    await message.reply_text(
        f"🎱 سؤال: {question}\n\n🔮 جواب: {random.choice(answers)}"
    )


async def coinflip(message):
    await message.reply_text(
        random.choice(["🪙 شیر!", "🪙 خط!"])
    )


async def dice(message, sides=6):
    sides = max(2, min(sides, 100))
    result = random.randint(1, sides)
    await message.reply_text(f"🎲 تاس {sides} وجهی: {result}")


async def choose(message, choices):
    if len(choices) < 2:
        await message.reply_text("حداقل دو گزینه وارد کن.")
        return
    await message.reply_text(f"🎯 انتخاب من: {random.choice(choices)}")


async def ship(message, names):
    if len(names) < 2:
        await message.reply_text("دو اسم وارد کن.")
        return

    seed = hashlib.sha256(
        ("|".join(sorted(names[:2])) + date.today().isoformat()).encode()
    ).hexdigest()
    percent = int(seed[:8], 16) % 101

    text = f"💘 سازگاری {names[0]} و {names[1]}: {percent}%"

    if percent > 50:
        text += "\n💗 سازگاری خوب!"
    else:
        text += "\n😹 شاید فقط دوست باشید!"

    await message.reply_text(text + "\nاین نتیجه فقط برای سرگرمی است.")


async def random_member(message, question):
    if message.chat.type == ChatType.PRIVATE:
        await message.reply_text("این دستور در گروه کار می‌کند.")
        return

    con = db()
    rows = con.execute("""
        SELECT id,name FROM users
    """).fetchall()
    con.close()

    if not rows:
        await message.reply_text("هنوز بازیکنی ثبت نشده.")
        return

    member = random.choice(rows)
    await message.reply_text(
        f"👤 برای سؤال «{question}» انتخاب شد:\n{member['name']}"
    )


async def make_poll(message, raw):
    parts = [x.strip() for x in raw.split("|")]

    if len(parts) < 3:
        await message.reply_text(
            "مثال:\nکت نظرسنجی غذای موردعلاقه | پیتزا | برگر"
        )
        return

    question = parts[0]
    options = parts[1:11]

    if len(options) < 2:
        await message.reply_text("حداقل دو گزینه لازم است.")
        return

    kb = []
    for i, option in enumerate(options):
        kb.append([
            InlineKeyboardButton(
                f"▫️ {option}",
                callback_data=f"vote:{i}"
            )
        ])

    await message.reply_text(
        f"📊 {question}",
        reply_markup=InlineKeyboardMarkup(kb)
    )


async def quote(message):
    if not message.reply_to_message:
        await message.reply_text("برای نقل‌قول روی پیام ریپلای کن.")
        return

    source = message.reply_to_message
    content = source.text or source.caption or "پیام رسانه‌ای"
    content = content[:1000]

    await message.reply_text(
        f"💬 نقل‌قول از {source.from_user.first_name}:\n\n"
        f"«{content}»"
    )


async def fonts(message, text):
    result = (
        f"1) {text}\n"
        f"2) {text.translate(FONT_MAP['bold'])}\n"
        f"3) {text.translate(FONT_MAP['italic'])}\n"
        f"4) 『{text}』\n"
        f"5) 【{text}】\n"
        f"6) ✦ {text} ✦\n"
        f"7) ♡ {text} ♡\n"
        f"8) ꧁ {text} ꧂\n"
        f"9) ★彡 {text} 彡★\n"
        f"10) 〈{text}〉"
    )
    await message.reply_text(result)


# =====================================================
# GEMS / BOXES / CODES
# =====================================================

async def convert_gems(message, uid, amount):
    if amount <= 0:
        await message.reply_text("مقدار باید مثبت باشد.")
        return

    con = db()
    try:
        con.execute("BEGIN IMMEDIATE")
        u = con.execute(
            "SELECT gems FROM users WHERE id=?", (uid,)
        ).fetchone()

        if not u or u["gems"] < amount:
            con.rollback()
            await message.reply_text("جم کافی نداری.")
            return

        con.execute(
            "UPDATE users SET gems=gems-?,coins=coins+? WHERE id=?",
            (amount, amount * 100, uid)
        )
        con.commit()
    finally:
        con.close()

    await message.reply_text(f"💎 {amount} جم به {amount*100} GP تبدیل شد.")


async def show_gems(message, uid):
    u = get_user(uid)
    await message.reply_text(f"💎 موجودی جم: {u['gems']}")


async def buy_box(message, uid):
    cost = 2
    con = db()
    try:
        con.execute("BEGIN IMMEDIATE")
        u = con.execute(
            "SELECT gems FROM users WHERE id=?", (uid,)
        ).fetchone()

        if u["gems"] < cost:
            con.rollback()
            await message.reply_text("برای جعبه به ۲ جم نیاز داری.")
            return

        con.execute(
            "UPDATE users SET gems=gems-? WHERE id=?",
            (cost, uid)
        )
        con.execute(
            "INSERT INTO inventory(user_id,item,amount) VALUES(?,?,1)",
            (uid, "جعبه معمولی")
        )
        con.commit()
    finally:
        con.close()

    await message.reply_text("🎁 یک جعبه معمولی خریدی!")


async def open_boxes(message, uid):
    con = db()
    row = con.execute("""
        SELECT id FROM inventory
        WHERE user_id=? AND item LIKE 'جعبه%'
        AND amount>0 ORDER BY id LIMIT 1
    """, (uid,)).fetchone()

    if not row:
        con.close()
        await message.reply_text("جعبه‌ای نداری.")
        return

    con.execute(
        "UPDATE inventory SET amount=amount-1 WHERE id=?",
        (row["id"],)
    )

    prizes = [
        ("GP", 100, 50),
        ("GP", 250, 30),
        ("GP", 500, 15),
        ("نشان ستاره", 1, 5),
    ]
    names, weights = [], []
    for name, amount, weight in prizes:
        names.append((name, amount))
        weights.append(weight)

    prize = random.choices(names, weights=weights, k=1)[0]

    if prize[0] == "GP":
        con.execute(
            "UPDATE users SET coins=coins+? WHERE id=?",
            (prize[1], uid)
        )
    else:
        con.execute(
            "INSERT INTO inventory(user_id,item,amount) VALUES(?,?,1)",
            (uid, prize[0])
        )

    con.commit()
    con.close()

    await message.reply_text(
        f"🎁 جعبه باز شد!\nجایزه: {prize[0]} × {prize[1]}"
    )


async def redeem_code(message, uid, code):
    code = code.upper()
    con = db()

    try:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute(
            "SELECT * FROM codes WHERE code=?", (code,)
        ).fetchone()

        if not row or row["uses"] >= row["max_uses"]:
            con.rollback()
            await message.reply_text("کد نامعتبر یا تمام‌شده است.")
            return

        used = con.execute(
            "SELECT 1 FROM code_users WHERE code=? AND user_id=?",
            (code, uid)
        ).fetchone()

        if used:
            con.rollback()
            await message.reply_text("قبلاً از این کد استفاده کردی.")
            return

        if row["reward_type"] == "GP":
            con.execute(
                "UPDATE users SET coins=coins+? WHERE id=?",
                (row["amount"], uid)
            )
        elif row["reward_type"] == "GEM":
            con.execute(
                "UPDATE users SET gems=gems+? WHERE id=?",
                (row["amount"], uid)
            )
        else:
            con.execute(
                "INSERT INTO inventory(user_id,item,amount) VALUES(?,?,?)",
                (uid, row["reward_type"], row["amount"])
            )

        con.execute(
            "INSERT INTO code_users(code,user_id) VALUES(?,?)",
            (code, uid)
        )
        con.execute(
            "UPDATE codes SET uses=uses+1 WHERE code=?", (code,)
        )
        con.commit()
    finally:
        con.close()

    await message.reply_text("🎉 کد هدیه با موفقیت فعال شد!")


# =====================================================
# ADMIN
# =====================================================

async def admin_panel(message, uid):
    if not is_owner(uid):
        await message.reply_text("⛔ دسترسی ندارید.")
        return

    con = db()
    users = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    coins = con.execute("SELECT SUM(coins) FROM users").fetchone()[0] or 0
    gems = con.execute("SELECT SUM(gems) FROM users").fetchone()[0] or 0
    con.close()

    await message.reply_text(
        "👑 CAT ADMIN\n\n"
        f"👥 کاربران: {users}\n"
        f"🪙 GP کل: {coins}\n"
        f"💎 جم کل: {gems}\n\n"
        "دستورات:\n"
        "ادمین سکه ID AMOUNT\n"
        "ادمین جم ID AMOUNT\n"
        "ادمین پوینت ID AMOUNT\n"
        "ادمین کد CODE GP AMOUNT USES"
    )


async def admin_command(message, uid, args):
    if not is_owner(uid):
        return

    if len(args) < 1:
        await admin_panel(message, uid)
        return

    action = args[0]

    try:
        if action in ("سکه", "جم", "پوینت") and len(args) == 3:
            target, amount = int(args[1]), int(args[2])
            if amount <= 0 or not get_user(target):
                raise ValueError

            if action == "سکه":
                add_coins(target, amount)
            elif action == "جم":
                add_gems(target, amount)
            else:
                add_points(target, amount)

            await message.reply_text("✅ انجام شد.")

        elif action == "کد" and len(args) == 5:
            code = args[1].upper()
            kind = args[2].upper()
            amount = int(args[3])
            uses = int(args[4])

            if kind not in ("GP", "GEM") or amount <= 0 or uses <= 0:
                raise ValueError

            con = db()
            con.execute("""
                INSERT INTO codes(code,reward_type,amount,max_uses)
                VALUES(?,?,?,?)
            """, (code, kind, amount, uses))
            con.commit()
            con.close()

            await message.reply_text(f"🎟 کد {code} ساخته شد.")

        else:
            await message.reply_text("فرمت دستور نامعتبر است.")

    except (ValueError, sqlite3.IntegrityError):
        await message.reply_text("❌ اطلاعات نامعتبر یا کد تکراری است.")


# =====================================================
# TEXT COMMAND ROUTER
# =====================================================

async def route(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    user = update.effective_user

    if not message or not user or user.is_bot:
        return

    register(user)

    if banned(user.id):
        return

    text = (message.text or "").strip()
    if not text:
        return

    # Accept both /commands and Persian CAT commands.
    text = text.replace("پیو ", "کت ", 1) if text.startswith("پیو ") else text
    text = text.replace("کیو", "کت", 1) if text.startswith("کیو") else text

    parts = text.split()
    cmd = parts[0].lower()
    args = parts[1:]

    if cmd.startswith("/"):
        cmd = cmd[1:].split("@")[0]

    uid = user.id

    if cmd in ("من", "profile", "پروفایل"):
        await show_profile(message, uid)

    elif cmd in ("wallet", "کیف", "کیفپول"):
        await show_wallet(message, uid)

    elif cmd in ("shop", "شاپ", "فروشگاه", "گیفت", "گیفتها"):
        text_out = "🎁 فروشگاه گیفت CAT\n\n"
        for key, (name, price, points) in GIFTS.items():
            text_out += (
                f"{name}\n"
                f"قیمت: {price} GP | امتیاز گیرنده: {points}\n"
                f"ارسال: ریپلای + کت {key}\n\n"
            )
        text_out += "برای خرید و ارسال باید روی پیام گیرنده ریپلای کنی."
        await message.reply_text(text_out)

    elif cmd == "cat":
        await send_gift(update, context, args)

    elif cmd in ("چکاین", "چک‌این", "daily"):
        await checkin(message, uid)

    elif cmd in ("تسک", "مأموریت", "ماموریت"):
        await show_tasks(message, uid)

    elif cmd in ("دریافت",) and args and args[0] == "تسک":
        await claim_task(message, uid)

    elif cmd in ("برترین", "top"):
        con = db()
        rows = con.execute(
            "SELECT name,points FROM users ORDER BY points DESC LIMIT 10"
        ).fetchall()
        con.close()
        out = "🏆 برترین کاربران\n\n"
        for i, r in enumerate(rows, 1):
            out += f"{i}. {r['name']} — {r['points']} پوینت\n"
        await message.reply_text(out)

    elif cmd in ("لیگ", "league"):
        await show_league(message, uid)

    elif cmd in ("انبار", "inventory"):
        await show_inventory(message, uid)

    elif cmd == "جم":
        await show_gems(message, uid)

    elif cmd == "تبدیل" and args:
        try:
            await convert_gems(message, uid, int(args[0]))
        except ValueError:
            await message.reply_text("مثال: کت تبدیل 5")

    elif cmd == "جعبه":
        if args and args[0] == "خرید":
            await buy_box(message, uid)
        else:
            await open_boxes(message, uid)

    elif cmd == "کد" and args:
        await redeem_code(message, uid, args[0])

    elif cmd == "ساخت" and len(args) >= 2 and args[0] == "اسکواد":
        await create_squad(message, uid, " ".join(args[1:]))

    elif cmd == "اسکواد":
        if args and args[0] == "دعوت":
            await squad_invite(message, uid)
        elif args and args[0] == "واریز":
            try:
                await squad_deposit(message, uid, int(args[1]))
            except (ValueError, IndexError):
                await message.reply_text("مثال: کت اسکواد واریز 100")
        elif args and args[0] == "برداشت":
            await squad_withdraw(message, uid)
        else:
            await squad_info(message, uid)

    elif cmd == "استخراج":
        await squad_mine(message, uid)

    elif cmd == "جمعآوری":
        await squad_collect(message, uid)

    elif cmd == "باس":
        if args and args[0] == "ساخت":
            await boss_start(message)
        else:
            await boss_status(message)

    elif cmd == "ضربه":
        await boss_hit(message, uid)

    elif cmd == "جادو":
        await magic(message, " ".join(args) or "امروز چه خبر می‌شود؟")

    elif cmd == "شیرخط":
        await coinflip(message)

    elif cmd == "تاس":
        try:
            sides = int(args[0]) if args else 6
        except ValueError:
            sides = 6
        await dice(message, sides)

    elif cmd == "انتخاب":
        raw = " ".join(args)
        choices = [x.strip() for x in raw.split(",")]
        await choose(message, choices)

    elif cmd == "کی":
        await random_member(message, " ".join(args) or "چه کسی؟")

    elif cmd == "نظرسنجی":
        await make_poll(message, " ".join(args))

    elif cmd == "نقلقول" or cmd == "نقل‌قول":
        await quote(message)

    elif cmd == "شیپ":
        raw = " ".join(args).replace(" و ", " ")
        await ship(message, raw.split())

    elif cmd == "فونت":
        await fonts(message, " ".join(args))

    elif cmd == "دادن" and args:
        if not message.reply_to_message:
            await message.reply_text("برای انتقال GP روی پیام گیرنده ریپلای کن.")
            return

        target = message.reply_to_message.from_user
        try:
            amount = int(args[0])
        except ValueError:
            await message.reply_text("مقدار نامعتبر.")
            return

        if amount <= 0 or target.id == uid:
            await message.reply_text("مقدار یا گیرنده نامعتبر است.")
            return

        con = db()
        try:
            con.execute("BEGIN IMMEDIATE")
            sender = con.execute(
                "SELECT coins FROM users WHERE id=?", (uid,)
            ).fetchone()

            if sender["coins"] < amount:
                con.rollback()
                await message.reply_text("سکه کافی نداری.")
                return

            register(target)
            con.execute(
                "UPDATE users SET coins=coins-? WHERE id=?",
                (amount, uid)
            )
            con.execute(
                "UPDATE users SET coins=coins+? WHERE id=?",
                (amount, target.id)
            )
            con.commit()
        finally:
            con.close()

        await message.reply_text(f"✅ {amount} GP منتقل شد.")

    elif cmd == "ادمین":
        await admin_command(message, uid, args)

    elif cmd == "راهنما":
        await message.reply_text(
            "🐱 راهنمای CAT BOT\n\n"
            "کت من\nکت کیف\nکت شاپ\nکت چک‌این\n"
            "کت تسک\nکت برترین\nکت لیگ\nکت انبار\n"
            "کت جم\nکت تبدیل 5\nکت جعبه\n"
            "کت ساخت اسکواد نام\nکت اسکواد\n"
            "کت استخراج\nکت باس ساخت\nکت باس\nکت ضربه\n"
            "کت جادو سوال\nکت شیرخط\nکت تاس 20\n"
            "کت انتخاب گزینه۱,گزینه۲\nکت کی سوال\n"
            "کت نظرسنجی سوال | گزینه۱ | گزینه۲\n"
            "کت نقل‌قول (با ریپلای)\nکت شیپ اسم۱ و اسم۲\n"
            "کت فونت متن\nکت دادن 100 (با ریپلای)\n"
            "کت کد CODE\n"
        )


# =====================================================
# CALLBACKS
# =====================================================

async def callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    uid = query.from_user.id
    register(query.from_user)

    if banned(uid):
        await query.edit_message_text("🚫 دسترسی ندارید.")
        return

    data = query.data

    if data == "profile":
        u = get_user(uid)
        await query.edit_message_text(
            f"👤 {u['name']}\n"
            f"🪙 GP: {u['coins']}\n"
            f"💎 جم: {u['gems']}\n"
            f"⭐ پوینت: {u['points']}\n"
            f"🏅 سطح: {u['level']}",
            reply_markup=menu()
        )

    elif data == "wallet":
        u = get_user(uid)
        await query.edit_message_text(
            f"💰 GP: {u['coins']}\n💎 جم: {u['gems']}",
            reply_markup=menu()
        )

    elif data == "gifts" or data == "shop":
        text = "🎁 فروشگاه CAT\n\n"
        for _, (name, price, points) in GIFTS.items():
            text += f"{name} — {price} GP — {points} پوینت\n"
        await query.edit_message_text(text, reply_markup=menu())

    elif data == "progress":
        u = get_user(uid)
        await query.edit_message_text(
            f"📈 پیشرفت\nسطح: {u['level']}\nXP: {u['xp']}\nاستریک: {u['streak']}",
            reply_markup=menu()
        )

    elif data == "league":
        await show_league(query.message, uid)

    elif data == "inventory":
        await show_inventory(query.message, uid)

    elif data == "squad":
        await squad_info(query.message, uid)

    elif data == "boxes":
        await open_boxes(query.message, uid)

    elif data == "help":
        await query.edit_message_text(
            "برای دیدن دستورات بنویس: کت راهنما",
            reply_markup=menu()
        )

    elif data.startswith("join:"):
        _, sid, target = data.split(":")
        sid, target = int(sid), int(target)

        if target != uid:
            await query.answer("این دعوت برای شما نیست.", show_alert=True)
            return

        if get_squad(uid):
            await query.edit_message_text("قبلاً عضو اسکواد هستی.")
            return

        con = db()
        try:
            con.execute(
                "INSERT INTO squad_members(squad_id,user_id,role,joined) VALUES(?,?,?,?)",
                (sid, uid, "عضو", datetime.now().isoformat())
            )
            con.commit()
            await query.edit_message_text("🎉 به اسکواد پیوستی!")
        except sqlite3.IntegrityError:
            await query.edit_message_text("دعوت نامعتبر است یا قبلاً عضو شده‌ای.")
        finally:
            con.close()


# =====================================================
# ERROR HANDLER
# =====================================================

async def error_handler(update, context):
    log.exception("Unhandled bot error", exc_info=context.error)


# =====================================================
# MAIN
# =====================================================

def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN تنظیم نشده است.")

    if OWNER_ID <= 0:
        raise RuntimeError("OWNER_ID تنظیم نشده است.")

    init_db()

    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(callbacks))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, route))
    app.add_handler(MessageHandler(filters.COMMAND, route))
    app.add_error_handler(error_handler)

    print("🐱 CAT BOT started successfully!")
    app.run_polling()


if __name__ == "__main__":
    main()
