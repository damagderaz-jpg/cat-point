
import os
import sqlite3
import logging
import secrets
import string
from datetime import datetime, date
from html import escape

from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup
)
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, ContextTypes, filters
)

# ==================================================
# CAT BOT - VIRTUAL SERVICES PLATFORM
# ==================================================

TOKEN = os.getenv("BOT_TOKEN", "")
OWNER_ID = int(os.getenv("OWNER_ID", "0"))
DB_PATH = os.getenv("DB_PATH", "cat_services.db")

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("CAT")

db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.row_factory = sqlite3.Row


def sql(query, args=()):
    cur = db.execute(query, args)
    db.commit()
    return cur


def init():
    db.executescript("""
    CREATE TABLE IF NOT EXISTS users(
        uid INTEGER PRIMARY KEY,
        name TEXT,
        coins INTEGER DEFAULT 100,
        xp INTEGER DEFAULT 0,
        referral INTEGER DEFAULT 0,
        created TEXT DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS services(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT,
        description TEXT,
        price INTEGER,
        active INTEGER DEFAULT 1,
        stock INTEGER DEFAULT -1
    );

    CREATE TABLE IF NOT EXISTS orders(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        uid INTEGER,
        service_id INTEGER,
        price INTEGER,
        status TEXT DEFAULT 'pending',
        details TEXT DEFAULT '',
        created TEXT DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS tickets(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        uid INTEGER,
        subject TEXT,
        status TEXT DEFAULT 'open',
        priority TEXT DEFAULT 'normal',
        created TEXT DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS ticket_messages(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ticket_id INTEGER,
        uid INTEGER,
        message TEXT,
        created TEXT DEFAULT CURRENT_TIMESTAMP
    );

    CREATE TABLE IF NOT EXISTS coupons(
        code TEXT PRIMARY KEY,
        discount INTEGER,
        uses INTEGER DEFAULT 0,
        max_uses INTEGER DEFAULT 100,
        active INTEGER DEFAULT 1
    );

    CREATE TABLE IF NOT EXISTS coupon_usage(
        uid INTEGER,
        code TEXT,
        UNIQUE(uid,code)
    );

    CREATE TABLE IF NOT EXISTS referrals(
        uid INTEGER PRIMARY KEY,
        inviter INTEGER
    );

    CREATE TABLE IF NOT EXISTS settings(
        key TEXT PRIMARY KEY,
        value TEXT
    );

    CREATE TABLE IF NOT EXISTS reviews(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        uid INTEGER,
        service_id INTEGER,
        rating INTEGER,
        comment TEXT
    );
    """)
    db.commit()

    count = db.execute(
        "SELECT COUNT(*) n FROM services"
    ).fetchone()["n"]

    if count == 0:
        examples = [
            ("طراحی پروفایل", "طراحی تصویر پروفایل اختصاصی", 200),
            ("طراحی بنر", "طراحی بنر اختصاصی", 350),
            ("ساخت ربات", "بررسی و سفارش ساخت ربات تلگرام", 1000),
            ("مشاوره دیجیتال", "مشاوره خدمات و کسب‌وکار دیجیتال", 150),
            ("طراحی لوگو", "طراحی لوگوی اختصاصی", 500),
        ]
        for item in examples:
            sql(
                "INSERT INTO services(title,description,price) VALUES(?,?,?)",
                item
            )


def get_user(uid, name="کاربر"):
    sql(
        "INSERT OR IGNORE INTO users(uid,name) VALUES(?,?)",
        (uid, name)
    )
    sql("UPDATE users SET name=? WHERE uid=?", (name, uid))
    return db.execute(
        "SELECT * FROM users WHERE uid=?", (uid,)
    ).fetchone()


def is_owner(uid):
    return uid == OWNER_ID


def kb(rows):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(label, callback_data=data)
         for label, data in row]
        for row in rows
    ])


def home_keyboard(uid):
    rows = [
        [("🛍 فروشگاه خدمات", "shop"),
         ("📦 سفارش‌های من", "orders")],
        [("🎫 پشتیبانی", "tickets"),
         ("💎 کیف پول", "wallet")],
        [("🎁 دعوت دوستان", "referral"),
         ("🏆 رتبه‌بندی", "leaderboard")],
        [("👤 پروفایل", "profile"),
         ("📚 راهنما", "help")],
    ]
    if is_owner(uid):
        rows.append([("👑 مدیریت مالک", "admin")])
    return kb(rows)


def back(page="home"):
    return kb([[("⬅️ بازگشت", page)]])


async def edit(q, text, keyboard=None):
    try:
        await q.edit_message_text(
            text,
            reply_markup=keyboard,
            parse_mode="HTML"
        )
    except Exception as e:
        if "Message is not modified" not in str(e):
            raise


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    u = get_user(
        update.effective_user.id,
        update.effective_user.first_name
    )

    if context.args and context.args[0].startswith("ref_"):
        try:
            inviter = int(context.args[0][4:])
            if inviter != u["uid"] and not u["referral"]:
                exists = db.execute(
                    "SELECT uid FROM users WHERE uid=?", (inviter,)
                ).fetchone()
                if exists:
                    sql(
                        "INSERT OR IGNORE INTO referrals(uid,inviter) VALUES(?,?)",
                        (u["uid"], inviter)
                    )
                    sql(
                        "UPDATE users SET referral=? WHERE uid=?",
                        (inviter, u["uid"])
                    )
                    sql(
                        "UPDATE users SET coins=coins+50 WHERE uid=?",
                        (inviter,)
                    )

        except ValueError:
            pass

    await update.message.reply_text(
        "🐈 <b>CAT VIRTUAL SERVICES</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "به مرکز خدمات مجازی CAT خوش آمدی!\n"
        "از پنل زیر استفاده کن.",
        reply_markup=home_keyboard(u["uid"]),
        parse_mode="HTML"
    )


async def panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    get_user(
        update.effective_user.id,
        update.effective_user.first_name
    )
    await update.message.reply_text(
        "🐈 <b>CAT CONTROL CENTER</b>",
        reply_markup=home_keyboard(update.effective_user.id),
        parse_mode="HTML"
    )


async def show_page(q, page, context):
    uid = q.from_user.id
    u = get_user(uid, q.from_user.first_name)

    if page == "home":
        await edit(
            q, "🐈 <b>CAT VIRTUAL SERVICES</b>\n\n"
            "مرکز خدمات و سفارش‌های دیجیتال",
            home_keyboard(uid)
        )

    elif page == "shop":
        services = db.execute(
            "SELECT * FROM services WHERE active=1 ORDER BY id DESC"
        ).fetchall()

        rows = []
        text = "🛍 <b>فروشگاه خدمات</b>\n━━━━━━━━━━━━━━\n"
        for s in services:
            text += (
                f"\n<b>{escape(s['title'])}</b>\n"
                f"{escape(s['description'])}\n"
                f"💎 قیمت: {s['price']} سکه\n"
            )
            rows.append([
                (f"🛒 سفارش {s['title']}", f"service:{s['id']}")
            ])
        rows.append([("⬅️ بازگشت", "home")])
        await edit(q, text, kb(rows))

    elif page.startswith("service:"):
        sid = int(page.split(":")[1])
        s = db.execute(
            "SELECT * FROM services WHERE id=? AND active=1",
            (sid,)
        ).fetchone()
        if not s:
            await edit(q, "این خدمت دیگر فعال نیست.", back("shop"))
            return

        await edit(
            q,
            f"🛍 <b>{escape(s['title'])}</b>\n\n"
            f"{escape(s['description'])}\n\n"
            f"💎 قیمت: {s['price']} سکه\n\n"
            "برای ثبت سفارش دکمه زیر را بزن.",
            kb([
                [("✅ ثبت سفارش", f"order:{sid}")],
                [("⬅️ بازگشت", "shop")]
            ])
        )

    elif page == "orders":
        orders = db.execute(
            "SELECT * FROM orders WHERE uid=? ORDER BY id DESC LIMIT 15",
            (uid,)
        ).fetchall()
        text = "📦 <b>سفارش‌های من</b>\n━━━━━━━━━━━━━━\n"
        if not orders:
            text += "هنوز سفارشی ثبت نکرده‌ای."
        for o in orders:
            text += (
                f"\nشماره سفارش: <code>#{o['id']}</code>\n"
                f"قیمت: {o['price']} سکه\n"
                f"وضعیت: {escape(o['status'])}\n"
            )
        await edit(q, text, back())

    elif page == "wallet":
        await edit(
            q,
            f"💎 <b>کیف پول CAT</b>\n\n"
            f"موجودی: {u['coins']} سکه\n"
            f"امتیاز تجربه: {u['xp']}",
            back()
        )

    elif page == "profile":
        await edit(
            q,
            "👤 <b>پروفایل کاربر</b>\n"
            f"شناسه: <code>{uid}</code>\n"
            f"نام: {escape(u['name'])}\n"
            f"💎 موجودی: {u['coins']}\n"
            f"⭐ XP: {u['xp']}\n"
            f"🏅 سطح: {u['xp']//100+1}",
            back()
        )

    elif page == "tickets":
        tickets = db.execute(
            "SELECT * FROM tickets WHERE uid=? ORDER BY id DESC LIMIT 10",
            (uid,)
        ).fetchall()
        text = "🎫 <b>پشتیبانی CAT</b>\n\n"
        for t in tickets:
            text += f"#{t['id']} | {escape(t['subject'])} | {t['status']}\n"
        if not tickets:
            text += "تیکت فعالی نداری."
        await edit(
            q, text,
            kb([
                [("➕ ایجاد تیکت", "newticket")],
                [("⬅️ بازگشت", "home")]
            ])
        )

    elif page == "newticket":
        context.user_data["waiting"] = "ticket"
        await edit(
            q,
            "🎫 <b>ثبت تیکت جدید</b>\n\n"
            "موضوع و توضیح درخواستت را در یک پیام بنویس.",
            back("tickets")
        )

    elif page == "referral":
        bot = await context.bot.get_me()
        link = f"https://t.me/{bot.username}?start=ref_{uid}"
        total = db.execute(
            "SELECT COUNT(*) n FROM referrals WHERE inviter=?",
            (uid,)
        ).fetchone()["n"]
        await edit(
            q,
            "🎁 <b>دعوت دوستان</b>\n\n"
            f"تعداد دعوت موفق: {total}\n"
            f"لینک اختصاصی:\n<code>{link}</code>\n\n"
            "با دعوت هر کاربر جدید ۵۰ سکه دریافت می‌کنی.",
            back()
        )

    elif page == "leaderboard":
        rows = db.execute(
            "SELECT name,coins FROM users ORDER BY coins DESC LIMIT 10"
        ).fetchall()
        text = "🏆 <b>برترین کاربران</b>\n\n"
        for i, r in enumerate(rows, 1):
            text += f"{i}. {escape(r['name'])} — {r['coins']} سکه\n"
        await edit(q, text, back())

    elif page == "help":
        await edit(
            q,
            "📚 <b>راهنمای CAT</b>\n\n"
            "/start - شروع\n"
            "/panel - پنل\n"
            "/pay ID AMOUNT - انتقال سکه\n"
            "/ticket - ایجاد تیکت\n"
            "/cancel - لغو عملیات جاری\n\n"
            "تمام سفارش‌ها از بخش فروشگاه قابل ثبت هستند.",
            back()
        )

    elif page == "admin":
        if not is_owner(uid):
            await q.answer("دسترسی مخصوص مالک است.", show_alert=True)
            return
        await edit(
            q,
            "👑 <b>مدیریت CAT</b>\n\n"
            "از گزینه‌های زیر استفاده کن.",
            kb([
                [("📊 آمار", "adminstats")],
                [("📦 سفارش‌های جدید", "adminorders")],
                [("🎫 تیکت‌های باز", "admintickets")],
                [("➕ افزودن خدمت", "addservice")],
                [("🎟 ساخت کد تخفیف", "addcoupon")],
                [("⬅️ بازگشت", "home")]
            ])
        )

    elif page == "adminstats":
        if not is_owner(uid):
            return
        users = db.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
        orders = db.execute("SELECT COUNT(*) n FROM orders").fetchone()["n"]
        tickets = db.execute("SELECT COUNT(*) n FROM tickets").fetchone()["n"]
        sales = db.execute(
            "SELECT COALESCE(SUM(price),0) n FROM orders WHERE status='completed'"
        ).fetchone()["n"]
        await edit(
            q,
            "📊 <b>آمار CAT</b>\n\n"
            f"👥 کاربران: {users}\n"
            f"📦 سفارش‌ها: {orders}\n"
            f"🎫 تیکت‌ها: {tickets}\n"
            f"💎 ارزش سفارش‌های تکمیل‌شده: {sales}",
            back("admin")
        )

    elif page == "adminorders":
        if not is_owner(uid):
            return
        orders = db.execute(
            "SELECT * FROM orders WHERE status='pending' ORDER BY id LIMIT 15"
        ).fetchall()
        text = "📦 <b>سفارش‌های در انتظار</b>\n\n"
        rows = []
        for o in orders:
            text += f"#{o['id']} | کاربر {o['uid']} | {o['price']} سکه\n"
            rows.append([
                (f"بررسی سفارش #{o['id']}", f"manageorder:{o['id']}")
            ])
        rows.append([("⬅️ بازگشت", "admin")])
        await edit(q, text, kb(rows))

    elif page.startswith("manageorder:"):
        if not is_owner(uid):
            return
        oid = int(page.split(":")[1])
        o = db.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
        if not o:
            await edit(q, "سفارش پیدا نشد.", back("adminorders"))
            return
        await edit(
            q,
            f"📦 سفارش #{oid}\n"
            f"کاربر: {o['uid']}\n"
            f"مبلغ: {o['price']}\n"
            f"وضعیت: {o['status']}",
            kb([
                [("🟢 تکمیل سفارش", f"orderstatus:{oid}:completed")],
                [("🟡 در حال انجام", f"orderstatus:{oid}:processing")],
                [("🔴 لغو سفارش", f"orderstatus:{oid}:cancelled")],
                [("⬅️ بازگشت", "adminorders")]
            ])
        )

    elif page == "admintickets":
        if not is_owner(uid):
            return
        tickets = db.execute(
            "SELECT * FROM tickets WHERE status='open' ORDER BY id LIMIT 15"
        ).fetchall()
        text = "🎫 <b>تیکت‌های باز</b>\n\n"
        rows = []
        for t in tickets:
            text += f"#{t['id']} | کاربر {t['uid']} | {escape(t['subject'])}\n"
            rows.append([(f"تیکت #{t['id']}", f"manageticket:{t['id']}")])
        rows.append([("⬅️ بازگشت", "admin")])
        await edit(q, text, kb(rows))

    elif page.startswith("manageticket:"):
        if not is_owner(uid):
            return
        tid = int(page.split(":")[1])
        msgs = db.execute(
            "SELECT * FROM ticket_messages WHERE ticket_id=? ORDER BY id",
            (tid,)
        ).fetchall()
        text = f"🎫 <b>تیکت #{tid}</b>\n\n"
        for m in msgs[-10:]:
            text += f"{m['uid']}: {escape(m['message'])}\n"
        await edit(
            q, text,
            kb([
                [("✉️ پاسخ به تیکت", f"replyticket:{tid}")],
                [("🔒 بستن تیکت", f"closeticket:{tid}")],
                [("⬅️ بازگشت", "admintickets")]
            ])
        )

    elif page == "addservice":
        if not is_owner(uid):
            return
        context.user_data["waiting"] = "service"
        await edit(
            q,
            "➕ <b>افزودن خدمت</b>\n\n"
            "اطلاعات را با این قالب ارسال کن:\n"
            "<code>نام | توضیحات | قیمت</code>",
            back("admin")
        )

    elif page == "addcoupon":
        if not is_owner(uid):
            return
        context.user_data["waiting"] = "coupon"
        await edit(
            q,
            "🎟 <b>ساخت کد تخفیف</b>\n\n"
            "قالب:\n<code>CODE | درصد | تعداد</code>",
            back("admin")
        )


async def callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    data = q.data
    uid = q.from_user.id
    get_user(uid, q.from_user.first_name)

    if data.startswith("order:"):
        sid = int(data.split(":")[1])
        s = db.execute(
            "SELECT * FROM services WHERE id=? AND active=1", (sid,)
        ).fetchone()
        u = get_user(uid)
        if not s:
            await edit(q, "خدمت پیدا نشد.", back("shop"))
            return
        if u["coins"] < s["price"]:
            await edit(
                q,
                "❌ موجودی کافی نیست.\n"
                f"قیمت: {s['price']} سکه\n"
                f"موجودی: {u['coins']} سکه",
                back("wallet")
            )
            return

        # Atomic order + wallet update
        try:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "UPDATE users SET coins=coins-? WHERE uid=?",
                (s["price"], uid)
            )
            cur = db.execute(
                "INSERT INTO orders(uid,service_id,price) VALUES(?,?,?)",
                (uid, sid, s["price"])
            )
            oid = cur.lastrowid
            db.commit()
        except Exception:
            db.rollback()
            log.exception("order create failed")
            await edit(q, "خطا در ثبت سفارش.", back("shop"))
            return

        await edit(
            q,
            f"✅ <b>سفارش ثبت شد!</b>\n\n"
            f"شماره سفارش: <code>#{oid}</code>\n"
            f"خدمت: {escape(s['title'])}\n"
            f"مبلغ: {s['price']} سکه\n"
            "وضعیت: در انتظار بررسی",
            back("orders")
        )
        return

    if data.startswith("orderstatus:"):
        if not is_owner(uid):
            return
        _, oid, status = data.split(":")
        o = db.execute(
            "SELECT * FROM orders WHERE id=?", (int(oid),)
        ).fetchone()
        if not o:
            await edit(q, "سفارش پیدا نشد.", back("adminorders"))
            return

        if o["status"] == "cancelled" and status != "cancelled":
            await edit(q, "سفارش لغوشده را نمی‌توان تغییر داد.", back("adminorders"))
            return

        if status == "cancelled" and o["status"] != "cancelled":
            sql(
                "UPDATE users SET coins=coins+? WHERE uid=?",
                (o["price"], o["uid"])
            )

        sql("UPDATE orders SET status=? WHERE id=?", (status, int(oid)))
        try:
            await context.bot.send_message(
                o["uid"],
                f"📦 وضعیت سفارش #{oid} تغییر کرد:\n{status}"
            )
        except Exception:
            pass
        await edit(q, f"وضعیت سفارش #{oid} تغییر کرد.", back("adminorders"))
        return

    if data.startswith("replyticket:"):
        if not is_owner(uid):
            return
        tid = int(data.split(":")[1])
        context.user_data["waiting"] = f"reply:{tid}"
        await edit(q, f"✉️ پاسخ تیکت #{tid} را ارسال کن.", back("admintickets"))
        return

    if data.startswith("closeticket:"):
        if not is_owner(uid):
            return
        tid = int(data.split(":")[1])
        sql("UPDATE tickets SET status='closed' WHERE id=?", (tid,))
        await edit(q, f"تیکت #{tid} بسته شد.", back("admintickets"))
        return

    await show_page(q, data, context)


async def incoming(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message or not update.effective_user:
        return

    uid = update.effective_user.id
    text = update.message.text or ""
    waiting = context.user_data.get("waiting")

    if waiting:
        if waiting == "ticket":
            cur = sql(
                "INSERT INTO tickets(uid,subject) VALUES(?,?)",
                (uid, text[:200])
            )
            tid = cur.lastrowid
            sql(
                "INSERT INTO ticket_messages(ticket_id,uid,message) VALUES(?,?,?)",
                (tid, uid, text)
            )
            context.user_data.pop("waiting", None)
            await update.message.reply_text(
                f"🎫 تیکت #{tid} ثبت شد."
            )
            return

        if waiting == "service":
            if not is_owner(uid):
                return
            try:
                title, desc, price = [x.strip() for x in text.split("|", 2)]
                price = int(price)
                if price < 0:
                    raise ValueError
                sql(
                    "INSERT INTO services(title,description,price) VALUES(?,?,?)",
                    (title, desc, price)
                )
                await update.message.reply_text("✅ خدمت اضافه شد.")
            except Exception:
                await update.message.reply_text(
                    "قالب صحیح: نام | توضیحات | قیمت"
                )
            context.user_data.pop("waiting", None)
            return

        if waiting == "coupon":
            if not is_owner(uid):
                return
            try:
                code, discount, maximum = [x.strip() for x in text.split("|")]
                discount, maximum = int(discount), int(maximum)
                if not 1 <= discount <= 90 or maximum < 1:
                    raise ValueError
                sql(
                    "INSERT INTO coupons(code,discount,max_uses) VALUES(?,?,?)",
                    (code.upper(), discount, maximum)
                )
                await update.message.reply_text("🎟 کد تخفیف ساخته شد.")
            except Exception:
                await update.message.reply_text(
                    "قالب صحیح: CODE | درصد | تعداد"
                )
            context.user_data.pop("waiting", None)
            return

        if waiting.startswith("reply:"):
            if not is_owner(uid):
                return
            tid = int(waiting.split(":")[1])
            t = db.execute(
                "SELECT uid FROM tickets WHERE id=?", (tid,)
            ).fetchone()
            if t:
                sql(
                    "INSERT INTO ticket_messages(ticket_id,uid,message) VALUES(?,?,?)",
                    (tid, uid, text)
                )
                try:
                    await context.bot.send_message(
                        t["uid"],
                        f"✉️ پاسخ پشتیبانی به تیکت #{tid}:\n{text}"
                    )
                except Exception:
                    pass
                await update.message.reply_text("پاسخ ارسال شد.")
            context.user_data.pop("waiting", None)
            return

    if update.effective_chat.type != "private":
        return

    # Customer support replies to an existing ticket
    if text.startswith("/"):
        return


async def pay(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if len(context.args) != 2:
        await update.message.reply_text("/pay USER_ID AMOUNT")
        return
    try:
        target, amount = map(int, context.args)
        uid = update.effective_user.id
        if amount <= 0 or target == uid:
            raise ValueError
        db.execute("BEGIN IMMEDIATE")
        sender = db.execute(
            "SELECT coins FROM users WHERE uid=?", (uid,)
        ).fetchone()
        receiver = db.execute(
            "SELECT uid FROM users WHERE uid=?", (target,)
        ).fetchone()
        if not sender or not receiver or sender["coins"] < amount:
            db.rollback()
            await update.message.reply_text("اطلاعات یا موجودی نامعتبر است.")
            return
        db.execute("UPDATE users SET coins=coins-? WHERE uid=?", (amount, uid))
        db.execute("UPDATE users SET coins=coins+? WHERE uid=?", (amount, target))
        db.commit()
        await update.message.reply_text("✅ انتقال انجام شد.")
    except ValueError:
        await update.message.reply_text("فرمت: /pay USER_ID AMOUNT")
    except Exception:
        db.rollback()
        log.exception("transfer error")
        await update.message.reply_text("خطا در انتقال.")


async def ticket_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["waiting"] = "ticket"
    await update.message.reply_text("موضوع و توضیح تیکت را ارسال کن.")


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.pop("waiting", None)
    await update.message.reply_text("عملیات لغو شد.")


async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update.effective_user.id):
        return
    users = db.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
    orders = db.execute("SELECT COUNT(*) n FROM orders").fetchone()["n"]
    tickets = db.execute("SELECT COUNT(*) n FROM tickets").fetchone()["n"]
    await update.message.reply_text(
        f"📊 CAT STATS\nکاربران: {users}\n"
        f"سفارش‌ها: {orders}\nتیکت‌ها: {tickets}"
    )


async def broadcast(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update.effective_user.id):
        return
    if not context.args:
        await update.message.reply_text("/broadcast MESSAGE")
        return

    message = " ".join(context.args)
    users = db.execute("SELECT uid FROM users").fetchall()
    success = 0
    failed = 0
    for row in users:
        try:
            await context.bot.send_message(row["uid"], message)
            success += 1
        except Exception:
            failed += 1
    await update.message.reply_text(
        f"ارسال تمام شد.\nموفق: {success}\nناموفق: {failed}"
    )


async def error_handler(update, context):
    log.exception("Unhandled bot error", exc_info=context.error)


def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN is missing")

    init()
    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("panel", panel))
    app.add_handler(CommandHandler("pay", pay))
    app.add_handler(CommandHandler("ticket", ticket_command))
    app.add_handler(CommandHandler("cancel", cancel))
    app.add_handler(CommandHandler("stats", stats))
    app.add_handler(CommandHandler("broadcast", broadcast))

    app.add_handler(CallbackQueryHandler(callback))
    app.add_handler(
        MessageHandler(filters.TEXT & ~filters.COMMAND, incoming)
    )
    app.add_error_handler(error_handler)

    log.info("CAT VIRTUAL SERVICES started")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
async def addcoins(update, context):
    if update.effective_user.id != OWNER_ID:
        return

    if len(context.args) != 2:
        await update.message.reply_text(
            "فرمت:\n/addcoins USER_ID AMOUNT"
        )
        return

    try:
        uid = int(context.args[0])
        amount = int(context.args[1])

        if amount <= 0 or amount > 100000000:
            raise ValueError

        target = db.execute(
            "SELECT uid FROM users WHERE uid=?", (uid,)
        ).fetchone()

        if not target:
            await update.message.reply_text("کاربر پیدا نشد.")
            return

        sql(
            "UPDATE users SET coins=coins+? WHERE uid=?",
            (amount, uid)
        )

        await update.message.reply_text(
            f"✅ {amount} سکه به کاربر {uid} اضافه شد."
        )

    except ValueError:
        await update.message.reply_text(
            "اطلاعات نامعتبر است."
        )
