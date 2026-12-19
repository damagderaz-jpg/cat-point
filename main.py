import os, re, time, random, sqlite3, logging, secrets
from collections import defaultdict, deque
from datetime import datetime, timezone
from types import SimpleNamespace
from urllib.parse import urlparse

from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup,
    ChatPermissions
)
from telegram.constants import ChatType
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, ContextTypes, filters
)

TOKEN = os.getenv('BOT_TOKEN')
OWNER_ID = int(os.getenv('OWNER_ID', '0') or 0)
DATA_DIR = os.getenv('DATA_DIR', '.')
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, 'cat_point.db')

MAX_POINTS = 1_000_000_000

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s | %(levelname)s | %(message)s'
)
log = logging.getLogger('CAT-GUARD')

RECENT_MESSAGES = defaultdict(lambda: deque(maxlen=500))
MESSAGE_TIMES = defaultdict(deque)

XP_COOLDOWN = {}
CAPTCHA_PENDING = {}
RAID_MODE = set()
SLOWMODE_CACHE = {}
SLOWMODE_TIMES = {}

GAMES = {}
CHALLENGES = {}

SETTINGS = {
    'antispam': 'ضداسپم',
    'antilink': 'ضدلینک',
    'badwords': 'فیلتر کلمات نامناسب',
    'antiad': 'ضدتبلیغات',
    'welcome': 'خوش‌آمدگویی',
    'antiforward': 'ضدفوروارد',
    'antibot': 'ضدربات',
    'captcha': 'تأیید ورود',
    'raid': 'ضدرید'
}

SHOP = {
    'badge': ('🏷 نشان ویژه', 200, 'نشان کلکسیونی'),
    'vip': ('💎 عضویت VIP', 500, 'عنوان کلکسیونی'),
    'legend': ('👑 نشان لجند', 1000, 'نشان افسانه‌ای'),
    'cat': ('🐱 گربه طلایی', 1500, 'آیتم کلکسیونی'),
    'diamond': ('💠 الماس آبی', 2500, 'آیتم کمیاب'),
    'crown': ('👑 تاج پادشاهی', 5000, 'آیتم فوق‌العاده کمیاب'),
    'gamer': ('🎮 گیمر حرفه‌ای', 750, 'نشان گیمرها'),
    'shield': ('🛡 سپر طلایی', 1200, 'نشان نگهبان'),
    'fire': ('🔥 شعله افسانه‌ای', 1800, 'نشان آتشین'),
    'star': ('🌟 ستاره درخشان', 3000, 'نشان خاص'),
    'robot': ('🤖 ربات طلایی', 4000, 'آیتم ویژه'),
    'king': ('🏆 پادشاه CAT', 8000, 'بالاترین نشان'),
    'dragon': ('🐉 اژدهای افسانه‌ای', 12000, 'کلکسیون فوق کمیاب'),
    'moon': ('🌙 ماه نقره‌ای', 2200, 'نشان شبانه'),
    'phoenix': ('🔥 ققنوس طلایی', 15000, 'آیتم اسطوره‌ای'),
    'ghost': ('👻 روح مرموز', 3500, 'آیتم خاص'),
    'unicorn': ('🦄 تک‌شاخ جادویی', 6500, 'حیوان کلکسیونی'),
    'tiger': ('🐯 ببر سلطنتی', 9000, 'حیوان کلکسیونی'),
    'galaxy': ('🌌 کهکشان', 20000, 'آیتم بسیار کمیاب'),
    'hacker': ('💻 هکر افسانه‌ای', 5500, 'عنوان کلکسیونی'),
    'boss': ('⚡ رئیس نهایی', 25000, 'عنوان ویژه')
}

BAD_WORDS = []

URL_PATTERN = re.compile(
    r'(?:https?://|www\.)[^\s]+|(?:t\.me/)[^\s]+',
    re.I
)


# ==========================================
# DATABASE
# ==========================================

def db():
    return sqlite3.connect(DB_PATH, timeout=20)


def is_owner(uid):
    return OWNER_ID != 0 and uid == OWNER_ID


def init_db():
    con = db()

    con.executescript('''
    CREATE TABLE IF NOT EXISTS players(
        user_id INTEGER PRIMARY KEY,
        username TEXT DEFAULT '',
        first_name TEXT DEFAULT '',
        points INTEGER DEFAULT 0,
        xp INTEGER DEFAULT 0,
        level INTEGER DEFAULT 1,
        last_daily TEXT
    );

    CREATE TABLE IF NOT EXISTS guard_settings(
        chat_id INTEGER,
        setting TEXT,
        value INTEGER,
        PRIMARY KEY(chat_id,setting)
    );

    CREATE TABLE IF NOT EXISTS guard_warnings(
        chat_id INTEGER,
        user_id INTEGER,
        count INTEGER DEFAULT 0,
        PRIMARY KEY(chat_id,user_id)
    );

    CREATE TABLE IF NOT EXISTS guard_logs(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER,
        text TEXT,
        created_at TEXT
    );

    CREATE TABLE IF NOT EXISTS guard_trusted(
        chat_id INTEGER,
        user_id INTEGER,
        PRIMARY KEY(chat_id,user_id)
    );

    CREATE TABLE IF NOT EXISTS allowed_domains(
        chat_id INTEGER,
        domain TEXT,
        PRIMARY KEY(chat_id,domain)
    );

    CREATE TABLE IF NOT EXISTS inventory(
        user_id INTEGER,
        item TEXT,
        PRIMARY KEY(user_id,item)
    );

    CREATE TABLE IF NOT EXISTS missions(
        user_id INTEGER,
        day TEXT,
        messages INTEGER DEFAULT 0,
        claimed INTEGER DEFAULT 0,
        PRIMARY KEY(user_id,day)
    );

    CREATE TABLE IF NOT EXISTS group_config(
        chat_id INTEGER PRIMARY KEY,
        welcome_text TEXT DEFAULT ''
    );

    CREATE TABLE IF NOT EXISTS purchase_history(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        item TEXT,
        price INTEGER,
        created_at TEXT
    );

    CREATE TABLE IF NOT EXISTS consumables(
        user_id INTEGER,
        item TEXT,
        quantity INTEGER DEFAULT 0,
        PRIMARY KEY(user_id,item)
    );

    CREATE TABLE IF NOT EXISTS pets(
        user_id INTEGER PRIMARY KEY,
        name TEXT DEFAULT 'گربه',
        level INTEGER DEFAULT 1,
        xp INTEGER DEFAULT 0,
        hunger INTEGER DEFAULT 80,
        happiness INTEGER DEFAULT 70
    );

    CREATE TABLE IF NOT EXISTS cat_reward_cooldown(
        user_id INTEGER PRIMARY KEY,
        last_reward REAL DEFAULT 0
    );
    ''')

    con.commit()
    con.close()


def ensure_player(user):
    con = db()

    con.execute(
        'INSERT OR IGNORE INTO players(user_id,username,first_name) VALUES(?,?,?)',
        (user.id, user.username or '', user.first_name or '')
    )

    con.execute(
        'UPDATE players SET username=?,first_name=? WHERE user_id=?',
        (user.username or '', user.first_name or '', user.id)
    )

    con.commit()
    con.close()


def ensure_uid(uid):
    con = db()
    con.execute(
        "INSERT OR IGNORE INTO players(user_id,first_name) VALUES(?,'کاربر')",
        (uid,)
    )
    con.commit()
    con.close()


def get_player(uid):
    con = db()
    r = con.execute(
        'SELECT points,xp,level FROM players WHERE user_id=?',
        (uid,)
    ).fetchone()
    con.close()

    return r or (0, 0, 1)


def add_points(uid, amount):
    ensure_uid(uid)

    con = db()
    con.execute(
        'UPDATE players SET points=MIN(?,MAX(0,points+?)) WHERE user_id=?',
        (MAX_POINTS, amount, uid)
    )
    con.commit()
    con.close()


def add_xp(uid, amount):
    ensure_uid(uid)

    con = db()
    con.execute(
        'UPDATE players SET xp=xp+? WHERE user_id=?',
        (amount, uid)
    )

    xp, old = con.execute(
        'SELECT xp,level FROM players WHERE user_id=?',
        (uid,)
    ).fetchone()

    new = xp // 100 + 1

    con.execute(
        'UPDATE players SET level=?,points=MIN(?,points+?) WHERE user_id=?',
        (new, MAX_POINTS, max(0, new-old)*25, uid)
    )

    con.commit()
    con.close()

    return new > old


def setting(cid, key):
    con = db()
    r = con.execute(
        'SELECT value FROM guard_settings WHERE chat_id=? AND setting=?',
        (cid, key)
    ).fetchone()
    con.close()

    return r[0] if r else 1


def set_setting(cid, key, val):
    con = db()
    con.execute(
        'INSERT OR REPLACE INTO guard_settings VALUES(?,?,?)',
        (cid, key, val)
    )
    con.commit()
    con.close()


def log_event(cid, msg):
    con = db()
    con.execute(
        'INSERT INTO guard_logs(chat_id,text,created_at) VALUES(?,?,?)',
        (cid, msg, datetime.now(timezone.utc).isoformat())
    )
    con.commit()
    con.close()


# ==========================================
# PET SYSTEM
# ==========================================

def ensure_pet(uid):
    ensure_uid(uid)

    con = db()
    con.execute(
        "INSERT OR IGNORE INTO pets(user_id) VALUES(?)",
        (uid,)
    )

    row = con.execute(
        'SELECT name,level,xp,hunger,happiness FROM pets WHERE user_id=?',
        (uid,)
    ).fetchone()

    con.commit()
    con.close()

    return row


def pet_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                '🍗 غذا دادن | ۳۰ سکه',
                callback_data='pet:feed'
            ),
            InlineKeyboardButton(
                '🎾 بازی با پت',
                callback_data='pet:play'
            )
        ],
        [
            InlineKeyboardButton(
                '🏠 منوی اصلی',
                callback_data='home'
            )
        ]
    ])


def pet_text(uid):
    name, level, xp, hunger, happiness = ensure_pet(uid)

    hunger_bar = (
        '🟩' * (hunger // 20) +
        '⬜' * (5 - hunger // 20)
    )

    happy_bar = (
        '🟨' * (happiness // 20) +
        '⬜' * (5 - happiness // 20)
    )

    return (
        '🐾 پت اختصاصی شما\n'
        '━━━━━━━━━━━━━━━━━━\n'
        f'🐱 اسم: {name}\n'
        f'⭐ سطح: {level}\n'
        f'✨ تجربه پت: {xp}\n\n'
        f'🍗 گرسنگی: {hunger}/100\n'
        f'{hunger_bar}\n\n'
        f'💖 خوشحالی: {happiness}/100\n'
        f'{happy_bar}\n\n'
        'برای غذا دادن ۳۰ سکه هزینه می‌شود.'
    )


async def pet_cmd(u, c):
    await u.effective_message.reply_text(
        pet_text(u.effective_user.id),
        reply_markup=pet_keyboard()
    )


async def feed_pet(u, c):
    uid = u.effective_user.id
    ensure_pet(uid)

    con = db()
    con.execute('BEGIN IMMEDIATE')

    points = con.execute(
        'SELECT points FROM players WHERE user_id=?',
        (uid,)
    ).fetchone()[0]

    hunger = con.execute(
        'SELECT hunger FROM pets WHERE user_id=?',
        (uid,)
    ).fetchone()[0]

    if points < 30:
        con.rollback()
        con.close()
        await u.effective_message.reply_text(
            '💸 برای غذا دادن به پت، ۳۰ سکه لازم داری.'
        )
        return

    if hunger >= 100:
        con.rollback()
        con.close()
        await u.effective_message.reply_text(
            '🐱 پتت سیرِ سیره! فعلاً غذا نمی‌خواد.'
        )
        return

    con.execute(
        'UPDATE players SET points=points-30 WHERE user_id=?',
        (uid,)
    )

    con.execute(
        '''
        UPDATE pets
        SET hunger=MIN(100,hunger+30),
            happiness=MIN(100,happiness+5)
        WHERE user_id=?
        ''',
        (uid,)
    )

    con.commit()
    con.close()

    await u.effective_message.reply_text(
        '🍗 نوش جان پتت! ۳۰ سکه کم شد.',
        reply_markup=pet_keyboard()
    )


async def play_pet(u, c):
    uid = u.effective_user.id
    ensure_pet(uid)

    con = db()
    con.execute('BEGIN IMMEDIATE')

    xp, happiness, hunger = con.execute(
        'SELECT xp,happiness,hunger FROM pets WHERE user_id=?',
        (uid,)
    ).fetchone()

    if hunger < 10:
        con.rollback()
        con.close()

        await u.effective_message.reply_text(
            '🍗 پتت گرسنه است؛ اول بهش غذا بده.'
        )
        return

    xp += 10
    level = xp // 100 + 1

    con.execute(
        '''
        UPDATE pets
        SET xp=?,
            level=?,
            happiness=MIN(100,happiness+20),
            hunger=MAX(0,hunger-5)
        WHERE user_id=?
        ''',
        (xp, level, uid)
    )

    con.commit()
    con.close()

    await u.effective_message.reply_text(
        f'🎾 با پتت بازی کردی!\n'
        f'✨ +۱۰ تجربه پت\n'
        f'⭐ سطح پت: {level}',
        reply_markup=pet_keyboard()
    )


async def rename_pet(u, c):
    if not c.args:
        await u.effective_message.reply_text(
            'مثال: /renamepet پشمک'
        )
        return

    name = ' '.join(c.args).strip()[:24]

    if not name:
        await u.effective_message.reply_text(
            'اسم معتبر وارد کن.'
        )
        return

    ensure_pet(u.effective_user.id)

    con = db()
    con.execute(
        'UPDATE pets SET name=? WHERE user_id=?',
        (name, u.effective_user.id)
    )
    con.commit()
    con.close()

    await u.effective_message.reply_text(
        f'🐱 اسم پتت شد «{name}».'
    )


def reward_for_cat_word(uid):
    now = time.time()

    con = db()
    con.execute('BEGIN IMMEDIATE')

    row = con.execute(
        'SELECT last_reward FROM cat_reward_cooldown WHERE user_id=?',
        (uid,)
    ).fetchone()

    if row and now - row[0] < 60:
        con.rollback()
        con.close()
        return False

    con.execute(
        '''
        INSERT INTO cat_reward_cooldown(user_id,last_reward)
        VALUES(?,?)
        ON CONFLICT(user_id)
        DO UPDATE SET last_reward=excluded.last_reward
        ''',
        (uid, now)
    )

    con.execute(
        'UPDATE players SET points=MIN(?,points+1000) WHERE user_id=?',
        (MAX_POINTS, uid)
    )

    con.commit()
    con.close()

    return True


# ==========================================
# GROUP PERMISSIONS
# ==========================================

async def is_admin(update, uid=None):
    try:
        m = await update.get_bot().get_chat_member(
            update.effective_chat.id,
            uid or update.effective_user.id
        )

        return m.status in ('administrator', 'creator')

    except Exception:
        return False


async def admin_required(update):
    if update.effective_chat.type == ChatType.PRIVATE:
        await update.effective_message.reply_text(
            'این دستور مخصوص گروه است.'
        )
        return False

    if not await is_admin(update):
        await update.effective_message.reply_text(
            '⛔ فقط مدیران اجازه استفاده دارند.'
        )
        return False

    return True


async def get_target(update):
    msg = update.effective_message

    if msg.reply_to_message:
        return msg.reply_to_message.from_user

    a = (msg.text or '').split()

    if len(a) > 1 and a[1].isdigit():
        try:
            return (
                await update.get_bot().get_chat_member(
                    update.effective_chat.id,
                    int(a[1])
                )
            ).user
        except Exception:
            pass

    return None


async def bot_can(update, perm):
    try:
        m = await update.get_bot().get_chat_member(
            update.effective_chat.id,
            update.get_bot().id
        )

        return (
            m.status == 'creator' or
            (
                m.status == 'administrator' and
                bool(getattr(m, perm, False))
            )
        )

    except Exception:
        return False


# ==========================================
# MENUS
# ==========================================

def home_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton('👤 پروفایل', callback_data='profile'),
            InlineKeyboardButton('🎁 روزانه', callback_data='daily')
        ],
        [
            InlineKeyboardButton('🏆 برترین‌ها', callback_data='top'),
            InlineKeyboardButton('🛒 فروشگاه', callback_data='shop')
        ],
        [
            InlineKeyboardButton('🎯 مأموریت', callback_data='mission'),
            InlineKeyboardButton('🎮 بازی‌ها', callback_data='games')
        ],
        [
            InlineKeyboardButton('🎒 کلکسیون', callback_data='inventory'),
            InlineKeyboardButton('🐾 پت من', callback_data='pet:open')
        ],
        [
            InlineKeyboardButton('🛡 پنل نگهبان', callback_data='panel')
        ]
    ])


def back_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                '🏠 منوی اصلی',
                callback_data='home'
            )
        ]
    ])


def panel_keyboard(cid):
    rows = [
        [
            InlineKeyboardButton(
                f"{v} | {'🟢 روشن' if setting(cid,k) else '🔴 خاموش'}",
                callback_data=f'toggle:{k}'
            )
        ]
        for k, v in SETTINGS.items()
    ]

    rows.append([
        InlineKeyboardButton(
            '🏠 منوی اصلی',
            callback_data='home'
        )
    ])

    return InlineKeyboardMarkup(rows)


def shop_text():
    s = '🛒 فروشگاه CAT POINT\n━━━━━━━━━━━━━━━━━━\n'

    for k, (n, p, d) in SHOP.items():
        s += (
            f'\n{n}\n'
            f'💰 {p:,} سکه\n'
            f'📝 {d}\n'
            '──────────────'
        )

    return s


def shop_keyboard():
    rows = [
        [
            InlineKeyboardButton(
                f'{n} | {p:,}',
                callback_data=f'buy:{k}'
            )
        ]
        for k, (n, p, d) in SHOP.items()
    ]

    rows.append([
        InlineKeyboardButton(
            '🏠 منوی اصلی',
            callback_data='home'
        )
    ])

    return InlineKeyboardMarkup(rows)


def inventory_text(uid):
    con = db()
    rows = con.execute(
        'SELECT item FROM inventory WHERE user_id=?',
        (uid,)
    ).fetchall()
    con.close()

    if not rows:
        return (
            '🎒 کلکسیون شما\n'
            '━━━━━━━━━━━━━━━━━━\n'
            'هنوز آیتمی نداری.'
        )

    total = sum(
        SHOP.get(x[0], ('', 0, ''))[1]
        for x in rows
    )

    return (
        '🎒 کلکسیون شما\n'
        '━━━━━━━━━━━━━━━━━━\n' +
        '\n'.join(
            SHOP.get(x[0], (x[0], 0, ''))[0]
            for x in rows
        ) +
        f'\n\n💎 ارزش کل: {total:,} سکه'
    )


def purchase(uid, item):
    if item not in SHOP:
        return 'missing', 0

    _, price, _ = SHOP[item]

    con = db()
    con.execute('BEGIN IMMEDIATE')

    row = con.execute(
        'SELECT points FROM players WHERE user_id=?',
        (uid,)
    ).fetchone()

    points = row[0] if row else 0

    exists = con.execute(
        'SELECT 1 FROM inventory WHERE user_id=? AND item=?',
        (uid, item)
    ).fetchone()

    if exists:
        con.rollback()
        con.close()
        return 'owned', points

    if points < price:
        con.rollback()
        con.close()
        return 'poor', points

    con.execute(
        'UPDATE players SET points=points-? WHERE user_id=?',
        (price, uid)
    )

    con.execute(
        'INSERT INTO inventory VALUES(?,?)',
        (uid, item)
    )

    con.execute(
        '''
        INSERT INTO purchase_history(user_id,item,price,created_at)
        VALUES(?,?,?,?)
        ''',
        (
            uid,
            item,
            price,
            datetime.now(timezone.utc).isoformat()
        )
    )

    con.commit()
    con.close()

    return 'success', points-price


# ==========================================
# USER COMMANDS
# ==========================================

async def start(u, c):
    ensure_player(u.effective_user)

    await u.effective_message.reply_text(
        f"🐱 سلام {u.effective_user.first_name}!\n"
        "به CAT POINT خوش اومدی!\n"
        "امتیاز جمع کن، بازی کن و آیتم بخر.",
        reply_markup=home_keyboard()
    )


async def help_cmd(u, c):
    await u.effective_message.reply_text(
        '🐱 راهنمای CAT POINT\n'
        '/me پروفایل | /daily جایزه | /top برترین‌ها\n'
        '/shop فروشگاه | /buy ITEM خرید | /inventory کلکسیون\n'
        '/pay انتقال سکه | /mission مأموریت\n'
        '/games بازی‌ها | /challenge دعوت به بازی\n'
        '/pet پت | /feed غذا دادن | /playpet بازی با پت\n'
        '/renamepet تغییر اسم پت\n\n'
        'مدیریت گروه:\n'
        '/panel /warn /unwarn /mute /unmute /ban /unban '
        '/kick /del /purge /pin /admins /id /report '
        '/lock /unlock /raid /trust /untrust /allowdomain '
        '/unallowdomain /setwelcome /backup /slowmode '
        '/guardstatus /guardlog /stats\n\n'
        'مالک:\n'
        '/ownerpanel /rich /addpoints ID AMOUNT '
        '/setpoints ID AMOUNT /removepoints ID AMOUNT '
        '/economy /wealth /history'
    )


async def profile(u, c):
    ensure_player(u.effective_user)

    p, x, l = get_player(u.effective_user.id)

    await u.effective_message.reply_text(
        f'👤 {u.effective_user.first_name}\n'
        f'💰 سکه: {p:,}\n'
        f'⭐ تجربه: {x}\n'
        f'🏅 سطح: {l}\n'
        f'🆔 {u.effective_user.id}'
    )


async def balance(u, c):
    ensure_player(u.effective_user)

    await u.effective_message.reply_text(
        f'💰 موجودی: {get_player(u.effective_user.id)[0]:,} سکه'
    )


def claim_daily(uid):
    today = datetime.now(timezone.utc).date().isoformat()

    con = db()
    con.execute('BEGIN IMMEDIATE')

    r = con.execute(
        'SELECT last_daily FROM players WHERE user_id=?',
        (uid,)
    ).fetchone()

    if r and r[0] == today:
        con.rollback()
        con.close()
        return None

    prize = random.randint(50, 200)

    con.execute(
        '''
        UPDATE players
        SET points=MIN(?,points+?),last_daily=?
        WHERE user_id=?
        ''',
        (MAX_POINTS, prize, today, uid)
    )

    con.commit()
    con.close()

    return prize


async def daily(u, c):
    ensure_player(u.effective_user)

    r = claim_daily(u.effective_user.id)

    await u.effective_message.reply_text(
        '⏳ جایزه امروز رو قبلاً گرفتی.'
        if r is None
        else f'🎉 جایزه روزانه: +{r} سکه'
    )


async def top(u, c):
    con = db()

    rows = con.execute(
        'SELECT first_name,points,level FROM players '
        'ORDER BY points DESC LIMIT 10'
    ).fetchall()

    con.close()

    s = '🏆 برترین کاربران\n━━━━━━━━━━━━━━━━━━\n'

    for i, (n, p, l) in enumerate(rows, 1):
        s += f'\n{i}. {n} | 💰 {p:,} | سطح {l}'

    await u.effective_message.reply_text(s)


async def shop(u, c):
    await u.effective_message.reply_text(
        shop_text(),
        reply_markup=shop_keyboard()
    )


async def buy(u, c):
    if not c.args:
        await u.effective_message.reply_text(
            'مثال: /buy vip'
        )
        return

    ensure_player(u.effective_user)

    item = c.args[0].lower()
    r, p = purchase(u.effective_user.id, item)

    msg = {
        'missing': '❌ محصول وجود ندارد.',
        'owned': 'این آیتم را قبلاً خریدی.',
        'poor': '💸 سکه کافی نیست.'
    }.get(
        r,
        f'🎉 خرید موفق: {SHOP[item][0]}\n💰 موجودی: {p:,}'
    )

    await u.effective_message.reply_text(msg)


async def inventory_cmd(u, c):
    await u.effective_message.reply_text(
        inventory_text(u.effective_user.id)
    )


async def pay(u, c):
    target = await get_target(u)

    amount = (
        c.args[0]
        if u.effective_message.reply_to_message and c.args
        else (c.args[1] if len(c.args) > 1 else '')
    )

    if not target or not amount.isdigit():
        await u.effective_message.reply_text(
            'روی پیام کاربر ریپلای کن و /pay مقدار بزن.'
        )
        return

    amount = int(amount)
    sender = u.effective_user

    if amount <= 0 or sender.id == target.id:
        await u.effective_message.reply_text(
            'مقدار یا مقصد نامعتبر است.'
        )
        return

    ensure_player(sender)
    ensure_player(target)

    con = db()
    con.execute('BEGIN IMMEDIATE')

    p = con.execute(
        'SELECT points FROM players WHERE user_id=?',
        (sender.id,)
    ).fetchone()[0]

    if p < amount:
        con.rollback()
        con.close()

        await u.effective_message.reply_text(
            'موجودی کافی نیست.'
        )
        return

    con.execute(
        'UPDATE players SET points=points-? WHERE user_id=?',
        (amount, sender.id)
    )

    con.execute(
        'UPDATE players SET points=MIN(?,points+?) WHERE user_id=?',
        (MAX_POINTS, amount, target.id)
    )

    con.commit()
    con.close()

    await u.effective_message.reply_text(
        f'✅ {amount:,} سکه به {target.first_name} منتقل شد.'
    )


async def mission(u, c):
    day = datetime.now(timezone.utc).date().isoformat()

    con = db()
    r = con.execute(
        'SELECT messages,claimed FROM missions WHERE user_id=? AND day=?',
        (u.effective_user.id, day)
    ).fetchone()
    con.close()

    n, cl = r or (0, 0)

    await u.effective_message.reply_text(
        f'🎯 مأموریت روزانه\n'
        f'💬 پیام‌ها: {n}/20\n'
        f'🎁 جایزه: ۱۰۰ سکه\n' +
        (
            '✅ جایزه دریافت شده.'
            if cl
            else 'برای تکمیل در گروه فعالیت کن.'
        )
    )


# ==========================================
# OWNER COMMANDS
# ==========================================

async def ownerpanel(u, c):
    if not is_owner(u.effective_user.id):
        await u.effective_message.reply_text(
            '⛔ دسترسی فقط برای مالک است.'
        )
        return

    await u.effective_message.reply_text(
        '👑 پنل مالک CAT POINT\n'
        '━━━━━━━━━━━━━━━━━━\n'
        '/rich شارژ حساب مالک\n'
        '/addpoints ID AMOUNT افزودن سکه\n'
        '/setpoints ID AMOUNT تنظیم موجودی\n'
        '/removepoints ID AMOUNT کسر سکه\n'
        '/economy آمار اقتصاد\n'
        '/wealth ثروتمندان\n'
        '/history تاریخچه خرید\n\n'
        'حداکثر موجودی: یک میلیارد سکه'
    )


async def rich(u, c):
    if not is_owner(u.effective_user.id):
        await u.effective_message.reply_text(
            '⛔ دسترسی ندارید.'
        )
        return

    ensure_player(u.effective_user)

    con = db()
    con.execute(
        'UPDATE players SET points=? WHERE user_id=?',
        (MAX_POINTS, u.effective_user.id)
    )
    con.commit()
    con.close()

    await u.effective_message.reply_text(
        '👑 حساب مالک شارژ شد: 1,000,000,000 سکه'
    )


def owner_args(u, c, mode):
    if not is_owner(u.effective_user.id):
        return None

    if len(c.args) != 2 or not all(x.isdigit() for x in c.args):
        return False

    uid, amt = map(int, c.args)

    if (
        uid <= 0 or
        amt < 0 or
        amt > MAX_POINTS or
        (mode in ('add', 'remove') and amt == 0)
    ):
        return False

    return uid, amt


async def addpoints(u, c):
    a = owner_args(u, c, 'add')

    if a is None:
        await u.effective_message.reply_text('⛔ دسترسی ندارید.')
        return

    if a is False:
        await u.effective_message.reply_text(
            'فرمت: /addpoints USER_ID AMOUNT'
        )
        return

    uid, amt = a
    ensure_uid(uid)
    add_points(uid, amt)

    await u.effective_message.reply_text(
        f'✅ {amt:,} سکه به {uid} اضافه شد.\n'
        f'موجودی: {get_player(uid)[0]:,}'
    )


async def setpoints(u, c):
    a = owner_args(u, c, 'set')

    if a is None:
        await u.effective_message.reply_text('⛔ دسترسی ندارید.')
        return

    if a is False:
        await u.effective_message.reply_text(
            'فرمت: /setpoints USER_ID AMOUNT'
        )
        return

    uid, amt = a
    ensure_uid(uid)

    con = db()
    con.execute(
        'UPDATE players SET points=? WHERE user_id=?',
        (amt, uid)
    )
    con.commit()
    con.close()

    await u.effective_message.reply_text(
        f'✅ موجودی {uid} روی {amt:,} تنظیم شد.'
    )


async def removepoints(u, c):
    a = owner_args(u, c, 'remove')

    if a is None:
        await u.effective_message.reply_text('⛔ دسترسی ندارید.')
        return

    if a is False:
        await u.effective_message.reply_text(
            'فرمت: /removepoints USER_ID AMOUNT'
        )
        return

    uid, amt = a

    con = db()
    row = con.execute(
        'SELECT points FROM players WHERE user_id=?',
        (uid,)
    ).fetchone()

    if not row:
        con.close()
        await u.effective_message.reply_text(
            'کاربر در دیتابیس نیست.'
        )
        return

    con.execute(
        'UPDATE players SET points=MAX(0,points-?) WHERE user_id=?',
        (amt, uid)
    )

    con.commit()

    p = con.execute(
        'SELECT points FROM players WHERE user_id=?',
        (uid,)
    ).fetchone()[0]

    con.close()

    await u.effective_message.reply_text(
        f'✅ موجودی جدید: {p:,}'
    )


async def economy(u, c):
    if not is_owner(u.effective_user.id):
        await u.effective_message.reply_text('⛔ دسترسی ندارید.')
        return

    con = db()

    users, total, avg = con.execute(
        '''
        SELECT COUNT(*),
               COALESCE(SUM(points),0),
               COALESCE(AVG(points),0)
        FROM players
        '''
    ).fetchone()

    items = con.execute(
        'SELECT COUNT(*) FROM inventory'
    ).fetchone()[0]

    buys = con.execute(
        'SELECT COUNT(*) FROM purchase_history'
    ).fetchone()[0]

    con.close()

    await u.effective_message.reply_text(
        f'📊 اقتصاد CAT POINT\n'
        f'👥 کاربران: {users:,}\n'
        f'💰 مجموع سکه: {total:,}\n'
        f'📈 میانگین: {int(avg):,}\n'
        f'🎒 آیتم‌ها: {items:,}\n'
        f'🛍 خریدها: {buys:,}'
    )


async def wealth(u, c):
    await top(u, c)


async def history(u, c):
    con = db()

    rows = con.execute(
        '''
        SELECT item,price,created_at
        FROM purchase_history
        WHERE user_id=?
        ORDER BY id DESC LIMIT 15
        ''',
        (u.effective_user.id,)
    ).fetchall()

    con.close()

    s = '📜 تاریخچه خرید\n━━━━━━━━━━━━━━━━━━\n'

    for item, p, d in rows:
        s += (
            f"\n{SHOP.get(item,(item,))[0]} — {p:,} سکه\n"
            f"{d[:16]}\n"
        )

    await u.effective_message.reply_text(
        s if rows else s + 'هنوز خریدی ثبت نشده.'
    )


# ==========================================
# GROUP MODERATION
# ==========================================

async def warn(u, c):
    if not await admin_required(u):
        return

    t = await get_target(u)

    if not t or await is_admin(u, t.id):
        await u.effective_message.reply_text(
            'کاربر معتبر نیست یا مدیر است.'
        )
        return

    con = db()

    con.execute(
        '''
        INSERT INTO guard_warnings VALUES(?,?,1)
        ON CONFLICT(chat_id,user_id)
        DO UPDATE SET count=count+1
        ''',
        (u.effective_chat.id, t.id)
    )

    n = con.execute(
        '''
        SELECT count FROM guard_warnings
        WHERE chat_id=? AND user_id=?
        ''',
        (u.effective_chat.id, t.id)
    ).fetchone()[0]

    con.commit()
    con.close()

    log_event(u.effective_chat.id, f'اخطار {t.id}: {n}')

    if n >= 3:
        try:
            await u.get_bot().restrict_chat_member(
                u.effective_chat.id,
                t.id,
                ChatPermissions(can_send_messages=False)
            )
            msg = '🔇 سه اخطار؛ کاربر محدود شد.'
        except Exception:
            msg = 'اخطار ثبت شد؛ محدودسازی ناموفق بود.'
    else:
        msg = f'⚠️ اخطار {n}/3 برای {t.first_name} ثبت شد.'

    await u.effective_message.reply_text(msg)


async def unwarn(u, c):
    if not await admin_required(u):
        return

    t = await get_target(u)

    if not t:
        await u.effective_message.reply_text(
            'روی پیام کاربر ریپلای کن.'
        )
        return

    con = db()
    con.execute(
        'DELETE FROM guard_warnings WHERE chat_id=? AND user_id=?',
        (u.effective_chat.id, t.id)
    )
    con.commit()
    con.close()

    await u.effective_message.reply_text(
        '✅ اخطارها پاک شد.'
    )


async def mute(u, c):
    if not await admin_required(u):
        return

    t = await get_target(u)

    if not t or await is_admin(u, t.id):
        await u.effective_message.reply_text(
            'کاربر معتبر نیست یا مدیر است.'
        )
        return

    mins = (
        int(c.args[0])
        if c.args and c.args[0].isdigit()
        else 10
    )

    mins = max(1, min(mins, 10080))

    try:
        await u.get_bot().restrict_chat_member(
            u.effective_chat.id,
            t.id,
            ChatPermissions(can_send_messages=False),
            until_date=int(time.time()) + mins*60
        )

        await u.effective_message.reply_text(
            f'🔇 کاربر {mins} دقیقه محدود شد.'
        )

    except Exception:
        await u.effective_message.reply_text(
            'عملیات ناموفق بود.'
        )


async def unmute(u, c):
    if not await admin_required(u):
        return

    t = await get_target(u)

    if not t:
        await u.effective_message.reply_text(
            'روی پیام کاربر ریپلای کن.'
        )
        return

    try:
        await u.get_bot().restrict_chat_member(
            u.effective_chat.id,
            t.id,
            ChatPermissions.all_permissions()
        )

        await u.effective_message.reply_text(
            '🔊 محدودیت برداشته شد.'
        )

    except Exception:
        await u.effective_message.reply_text(
            'عملیات ناموفق بود.'
        )


async def ban(u, c):
    if not await admin_required(u):
        return

    t = await get_target(u)

    if not t or await is_admin(u, t.id):
        await u.effective_message.reply_text(
            'کاربر معتبر نیست یا مدیر است.'
        )
        return

    try:
        await u.get_bot().ban_chat_member(
            u.effective_chat.id,
            t.id
        )
        await u.effective_message.reply_text(
            '🚫 کاربر مسدود شد.'
        )

    except Exception:
        await u.effective_message.reply_text(
            'عملیات ناموفق بود.'
        )


async def unban(u, c):
    if not await admin_required(u):
        return

    t = await get_target(u)

    if not t:
        await u.effective_message.reply_text(
            'برای رفع مسدودیت، روی پیام کاربر ریپلای کن یا آیدی را وارد کن.'
        )
        return

    try:
        await u.get_bot().unban_chat_member(
            u.effective_chat.id,
            t.id
        )
        await u.effective_message.reply_text(
            '✅ مسدودیت برداشته شد.'
        )

    except Exception:
        await u.effective_message.reply_text(
            'عملیات ناموفق بود.'
        )


async def kick(u, c):
    if not await admin_required(u):
        return

    t = await get_target(u)

    if not t or await is_admin(u, t.id):
        await u.effective_message.reply_text(
            'کاربر معتبر نیست یا مدیر است.'
        )
        return

    try:
        await u.get_bot().ban_chat_member(
            u.effective_chat.id,
            t.id
        )
        await u.get_bot().unban_chat_member(
            u.effective_chat.id,
            t.id
        )

        await u.effective_message.reply_text(
            '👢 کاربر اخراج شد.'
        )

    except Exception:
        await u.effective_message.reply_text(
            'عملیات ناموفق بود.'
        )


async def pin(u, c):
    if not await admin_required(u):
        return

    if not u.effective_message.reply_to_message:
        await u.effective_message.reply_text(
            'روی پیام ریپلای کن.'
        )
        return

    try:
        await u.effective_message.reply_to_message.pin()
        await u.effective_message.reply_text(
            '📌 پیام سنجاق شد.'
        )

    except Exception:
        await u.effective_message.reply_text(
            'نتونستم پیام رو سنجاق کنم.'
        )


async def admins(u, c):
    ms = await u.get_bot().get_chat_administrators(
        u.effective_chat.id
    )

    await u.effective_message.reply_text(
        '👮 مدیران گروه\n' +
        '\n'.join(
            f'• {m.user.first_name} | {m.user.id}'
            for m in ms
        )
    )


async def id_cmd(u, c):
    t = (
        u.effective_message.reply_to_message.from_user
        if u.effective_message.reply_to_message
        else u.effective_user
    )

    await u.effective_message.reply_text(
        f'👤 شناسه: {t.id}\n'
        f'💬 شناسه گروه: {u.effective_chat.id}'
    )


async def report(u, c):
    if not u.effective_message.reply_to_message:
        await u.effective_message.reply_text(
            'برای گزارش روی پیام ریپلای کن.'
        )
        return

    t = u.effective_message.reply_to_message.from_user

    log_event(
        u.effective_chat.id,
        f'گزارش از {u.effective_user.id} درباره {t.id}'
    )

    await u.effective_message.reply_text(
        f'🚨 گزارش ثبت شد: {t.first_name} | {t.id}'
    )


async def del_cmd(u, c):
    if not await admin_required(u):
        return

    if not await bot_can(u, 'can_delete_messages'):
        await u.effective_message.reply_text(
            'ربات اجازه حذف پیام ندارد.'
        )
        return

    msg = u.effective_message

    if msg.reply_to_message:
        ids = [
            msg.reply_to_message.message_id,
            msg.message_id
        ]

    elif c.args and c.args[0].isdigit():
        count = max(1, min(int(c.args[0]), 100))
        ids = (
            list(RECENT_MESSAGES[u.effective_chat.id])[-count:] +
            [msg.message_id]
        )

    else:
        ids = []

    if not ids:
        await msg.reply_text(
            'مثال: /del 10 یا روی پیام ریپلای کن.'
        )
        return

    for mid in reversed(list(dict.fromkeys(ids))):
        try:
            await u.get_bot().delete_message(
                u.effective_chat.id,
                mid
            )
        except Exception:
            pass


async def purge(u, c):
    if not c.args or not c.args[0].isdigit():
        await u.effective_message.reply_text(
            'مثال: /purge 30'
        )
        return

    c.args = [
        str(min(100, max(1, int(c.args[0]))))
    ]

    await del_cmd(u, c)


async def lock(u, c):
    if await admin_required(u):
        try:
            await u.get_bot().set_chat_permissions(
                u.effective_chat.id,
                ChatPermissions(can_send_messages=False)
            )
            await u.effective_message.reply_text(
                '🔒 گروه قفل شد.'
            )

        except Exception:
            await u.effective_message.reply_text(
                'قفل ناموفق بود.'
            )


async def unlock(u, c):
    if await admin_required(u):
        try:
            await u.get_bot().set_chat_permissions(
                u.effective_chat.id,
                ChatPermissions.all_permissions()
            )
            await u.effective_message.reply_text(
                '🔓 گروه باز شد.'
            )

        except Exception:
            await u.effective_message.reply_text(
                'بازکردن ناموفق بود.'
            )


async def raid(u, c):
    if not await admin_required(u):
        return

    if c.args and c.args[0].lower() in ('off', 'خاموش', '0'):
        RAID_MODE.discard(u.effective_chat.id)
        msg = '✅ ضدرید خاموش شد.'

    else:
        RAID_MODE.add(u.effective_chat.id)
        msg = '🚨 ضدرید فعال شد.'

    await u.effective_message.reply_text(msg)


async def trust(u, c):
    if not await admin_required(u):
        return

    t = await get_target(u)

    if not t:
        await u.effective_message.reply_text(
            'روی پیام کاربر ریپلای کن.'
        )
        return

    con = db()
    con.execute(
        'INSERT OR IGNORE INTO guard_trusted VALUES(?,?)',
        (u.effective_chat.id, t.id)
    )
    con.commit()
    con.close()

    await u.effective_message.reply_text(
        '✅ کاربر مطمئن شد.'
    )


async def untrust(u, c):
    if not await admin_required(u):
        return

    t = await get_target(u)

    if not t:
        await u.effective_message.reply_text(
            'روی پیام کاربر ریپلای کن.'
        )
        return

    con = db()
    con.execute(
        'DELETE FROM guard_trusted WHERE chat_id=? AND user_id=?',
        (u.effective_chat.id, t.id)
    )
    con.commit()
    con.close()

    await u.effective_message.reply_text(
        'کاربر از مطمئن‌ها حذف شد.'
    )


def clean_domain(v):
    v = v.lower().strip()
    v = v if '://' in v else 'https://' + v

    try:
        return (urlparse(v).hostname or '').removeprefix('www.')
    except Exception:
        return ''


def domain_allowed(cid, url):
    d = clean_domain(url)

    con = db()
    rows = con.execute(
        'SELECT domain FROM allowed_domains WHERE chat_id=?',
        (cid,)
    ).fetchall()
    con.close()

    return any(
        d == r[0] or d.endswith('.' + r[0])
        for r in rows
    )


async def allowdomain(u, c):
    if not await admin_required(u):
        return

    d = clean_domain(c.args[0]) if c.args else ''

    if not re.fullmatch(r'[a-z0-9.-]+', d):
        await u.effective_message.reply_text(
            'مثال: /allowdomain example.ir'
        )
        return

    con = db()
    con.execute(
        'INSERT OR IGNORE INTO allowed_domains VALUES(?,?)',
        (u.effective_chat.id, d)
    )
    con.commit()
    con.close()

    await u.effective_message.reply_text(
        f'✅ {d} مجاز شد.'
    )


async def unallowdomain(u, c):
    if not await admin_required(u):
        return

    d = clean_domain(c.args[0]) if c.args else ''

    con = db()
    con.execute(
        'DELETE FROM allowed_domains WHERE chat_id=? AND domain=?',
        (u.effective_chat.id, d)
    )
    con.commit()
    con.close()

    await u.effective_message.reply_text(
        'دامنه حذف شد.'
    )


async def panel(u, c):
    if await admin_required(u):
        await u.effective_message.reply_text(
            '🛡 پنل امنیتی CAT GUARD',
            reply_markup=panel_keyboard(u.effective_chat.id)
        )


async def guard_status(u, c):
    s = '🛡 وضعیت امنیت گروه\n'

    s += '\n'.join(
        f"{v}: {'🟢 روشن' if setting(u.effective_chat.id,k) else '🔴 خاموش'}"
        for k, v in SETTINGS.items()
    )

    await u.effective_message.reply_text(s)


async def guard_logs(u, c):
    if not await admin_required(u):
        return

    con = db()
    rows = con.execute(
        'SELECT text FROM guard_logs '
        'WHERE chat_id=? ORDER BY id DESC LIMIT 15',
        (u.effective_chat.id,)
    ).fetchall()
    con.close()

    if rows:
        await u.effective_message.reply_text(
            '📋 گزارش امنیتی\n' +
            '\n'.join('• ' + r[0] for r in rows)
        )
    else:
        await u.effective_message.reply_text(
            'گزارشی وجود ندارد.'
        )


async def stats(u, c):
    con = db()

    n = con.execute(
        'SELECT COUNT(*) FROM players'
    ).fetchone()[0]

    p = con.execute(
        'SELECT COALESCE(SUM(points),0) FROM players'
    ).fetchone()[0]

    con.close()

    await u.effective_message.reply_text(
        f'📊 آمار CAT POINT\n'
        f'👥 کاربران: {n}\n'
        f'💰 مجموع سکه: {p:,}'
    )


async def setwelcome(u, c):
    if not await admin_required(u):
        return

    if not c.args:
        await u.effective_message.reply_text(
            'مثال: /setwelcome سلام {name}'
        )
        return

    con = db()

    con.execute(
        '''
        INSERT INTO group_config VALUES(?,?)
        ON CONFLICT(chat_id)
        DO UPDATE SET welcome_text=excluded.welcome_text
        ''',
        (u.effective_chat.id, ' '.join(c.args))
    )

    con.commit()
    con.close()

    await u.effective_message.reply_text(
        '✅ متن خوش‌آمد ذخیره شد.'
    )


async def new_members(u, c):
    chat = u.effective_chat

    for user in u.effective_message.new_chat_members:
        if user.is_bot:
            if setting(chat.id, 'antibot'):
                try:
                    await c.bot.ban_chat_member(
                        chat.id,
                        user.id
                    )
                except Exception:
                    pass
            continue

        ensure_player(user)

        if setting(chat.id, 'welcome'):
            con = db()

            r = con.execute(
                'SELECT welcome_text FROM group_config WHERE chat_id=?',
                (chat.id,)
            ).fetchone()

            con.close()

            await u.effective_message.reply_text(
                (
                    r[0] if r and r[0]
                    else '🐱 خوش اومدی {name}!'
                ).replace('{name}', user.first_name)
            )

        if setting(chat.id, 'captcha'):
            a = random.randint(1, 9)
            b = random.randint(1, 9)
            ans = a + b

            CAPTCHA_PENDING[(chat.id, user.id)] = ans

            try:
                await c.bot.restrict_chat_member(
                    chat.id,
                    user.id,
                    ChatPermissions(can_send_messages=False)
                )
            except Exception:
                pass

            opts = {ans}

            while len(opts) < 4:
                opts.add(random.randint(2, 18))

            opts = list(opts)
            random.shuffle(opts)

            kb = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        str(opts[0]),
                        callback_data=f'cap:{user.id}:{opts[0]}'
                    ),
                    InlineKeyboardButton(
                        str(opts[1]),
                        callback_data=f'cap:{user.id}:{opts[1]}'
                    )
                ],
                [
                    InlineKeyboardButton(
                        str(opts[2]),
                        callback_data=f'cap:{user.id}:{opts[2]}'
                    ),
                    InlineKeyboardButton(
                        str(opts[3]),
                        callback_data=f'cap:{user.id}:{opts[3]}'
                    )
                ]
            ])

            await c.bot.send_message(
                chat.id,
                f'🔐 {user.first_name}، جواب {a} + {b} چند می‌شود؟',
                reply_markup=kb
            )


# ==========================================
# GAMES
# ==========================================

def games_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                '❌⭕ دوز',
                callback_data='gameinfo:ttt'
            )
        ],
        [
            InlineKeyboardButton(
                '✊ سنگ کاغذ قیچی',
                callback_data='gameinfo:rps'
            )
        ],
        [
            InlineKeyboardButton(
                '🧠 دوئل ریاضی',
                callback_data='gameinfo:math'
            )
        ],
        [
            InlineKeyboardButton(
                '🏠 منوی اصلی',
                callback_data='home'
            )
        ]
    ])


async def games_cmd(u, c):
    await u.effective_message.reply_text(
        '🎮 برای دعوت، روی پیام بازیکن ریپلای کن و /challenge بزن.',
        reply_markup=games_keyboard()
    )


async def challenge(u, c):
    t = await get_target(u)

    if (
        not u.effective_message.reply_to_message or
        not t or
        t.id == u.effective_user.id or
        t.is_bot
    ):
        await u.effective_message.reply_text(
            'روی پیام یک بازیکن ریپلای کن و /challenge بزن.'
        )
        return

    gid = secrets.token_hex(3)

    CHALLENGES[gid] = {
        'chat_id': u.effective_chat.id,
        'challenger': u.effective_user.id,
        'target': t.id,
        'challenger_name': u.effective_user.first_name,
        'target_name': t.first_name
    }

    kb = InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                '❌⭕ دوز',
                callback_data=f'choose:ttt:{gid}'
            )
        ],
        [
            InlineKeyboardButton(
                '✊ سنگ کاغذ قیچی',
                callback_data=f'choose:rps:{gid}'
            )
        ],
        [
            InlineKeyboardButton(
                '🧠 ریاضی',
                callback_data=f'choose:math:{gid}'
            )
        ]
    ])

    await u.effective_message.reply_text(
        f'🎮 دعوت بازی برای {t.first_name}\n'
        'نوع بازی را انتخاب کن:',
        reply_markup=kb
    )


def ttt_keyboard(gid, b):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                b[i] or '▫️',
                callback_data=f'tt:{gid}:{i}'
            )
            for i in range(r*3, r*3+3)
        ]
        for r in range(3)
    ])


def ttt_winner(b):
    for a, x, z in [
        (0,1,2), (3,4,5), (6,7,8),
        (0,3,6), (1,4,7), (2,5,8),
        (0,4,8), (2,4,6)
    ]:
        if b[a] and b[a] == b[x] == b[z]:
            return b[a]

    return None


def rps_keyboard(g):
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                '✊ سنگ',
                callback_data=f'rp:{g}:r'
            ),
            InlineKeyboardButton(
                '📄 کاغذ',
                callback_data=f'rp:{g}:p'
            ),
            InlineKeyboardButton(
                '✂️ قیچی',
                callback_data=f'rp:{g}:s'
            )
        ]
    ])


def math_question():
    a = random.randint(5, 20)
    b = random.randint(2, 15)
    op = random.choice(['+', '-', '×'])

    return (
        f'{a} {op} {b}',
        a+b if op == '+' else a-b if op == '-' else a*b
    )


def math_keyboard(g, ans):
    opts = {ans}

    while len(opts) < 4:
        opts.add(ans + random.randint(-10, 10))

    opts = list(opts)
    random.shuffle(opts)

    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                str(opts[0]),
                callback_data=f'ma:{g}:{opts[0]}'
            ),
            InlineKeyboardButton(
                str(opts[1]),
                callback_data=f'ma:{g}:{opts[1]}'
            )
        ],
        [
            InlineKeyboardButton(
                str(opts[2]),
                callback_data=f'ma:{g}:{opts[2]}'
            ),
            InlineKeyboardButton(
                str(opts[3]),
                callback_data=f'ma:{g}:{opts[3]}'
            )
        ]
    ])


async def finish_game(c, gid, winner, text):
    game = GAMES.pop(gid, None)

    if not game:
        return

    if winner:
        add_points(winner, 50)
        add_xp(winner, 15)

    try:
        await c.bot.edit_message_text(
            chat_id=game['chat_id'],
            message_id=game['message_id'],
            text=text + (
                '\n\n🎁 برنده +۵۰ سکه گرفت.'
                if winner else '\n🤝 مساوی شد.'
            ),
            reply_markup=back_keyboard()
        )
    except Exception:
        pass


# ==========================================
# CALLBACKS
# ==========================================

async def callbacks(u, c):
    q = u.callback_query
    d = q.data
    user = q.from_user
    chat = q.message.chat

    async def show(t, k=None):
        try:
            await q.edit_message_text(
                t,
                reply_markup=k
            )
        except Exception:
            pass

    # PET
    if d == 'pet:open':
        await q.answer()
        await show(
            pet_text(user.id),
            pet_keyboard()
        )
        return

    if d == 'pet:feed':
        ensure_pet(user.id)

        con = db()
        con.execute('BEGIN IMMEDIATE')

        points = con.execute(
            'SELECT points FROM players WHERE user_id=?',
            (user.id,)
        ).fetchone()[0]

        hunger = con.execute(
            'SELECT hunger FROM pets WHERE user_id=?',
            (user.id,)
        ).fetchone()[0]

        if points < 30:
            con.rollback()
            con.close()
            await q.answer(
                '۳۰ سکه لازم داری.',
                show_alert=True
            )
            return

        if hunger >= 100:
            con.rollback()
            con.close()
            await q.answer(
                'پتت سیره!',
                show_alert=True
            )
            return

        con.execute(
            'UPDATE players SET points=points-30 WHERE user_id=?',
            (user.id,)
        )

        con.execute(
            '''
            UPDATE pets
            SET hunger=MIN(100,hunger+30),
                happiness=MIN(100,happiness+5)
            WHERE user_id=?
            ''',
            (user.id,)
        )

        con.commit()
        con.close()

        await q.answer('🍗 پتت غذا خورد!')

        await show(
            pet_text(user.id),
            pet_keyboard()
        )
        return

    if d == 'pet:play':
        ensure_pet(user.id)

        con = db()
        con.execute('BEGIN IMMEDIATE')

        xp, hunger = con.execute(
            'SELECT xp,hunger FROM pets WHERE user_id=?',
            (user.id,)
        ).fetchone()

        if hunger < 10:
            con.rollback()
            con.close()

            await q.answer(
                'پتت گرسنه است؛ اول غذا بده.',
                show_alert=True
            )
            return

        xp += 10
        level = xp // 100 + 1

        con.execute(
            '''
            UPDATE pets
            SET xp=?,
                level=?,
                happiness=MIN(100,happiness+20),
                hunger=MAX(0,hunger-5)
            WHERE user_id=?
            ''',
            (xp, level, user.id)
        )

        con.commit()
        con.close()

        await q.answer('🎾 بازی انجام شد!')

        await show(
            pet_text(user.id),
            pet_keyboard()
        )
        return

    # HOME
    if d == 'home':
        await q.answer()
        await show(
            '🐱 CAT POINT\nیکی از بخش‌ها را انتخاب کن:',
            home_keyboard()
        )
        return

    if d == 'profile':
        ensure_player(user)

        p, x, l = get_player(user.id)

        await q.answer()

        await show(
            f'👤 {user.first_name}\n'
            f'💰 {p:,}\n'
            f'⭐ XP: {x}\n'
            f'🏅 سطح: {l}',
            back_keyboard()
        )
        return

    if d == 'daily':
        ensure_player(user)

        r = claim_daily(user.id)

        await q.answer()

        await show(
            '⏳ قبلاً گرفتی.'
            if r is None
            else f'🎉 +{r} سکه گرفتی!',
            back_keyboard()
        )
        return

    if d == 'top':
        con = db()

        rows = con.execute(
            'SELECT first_name,points,level FROM players '
            'ORDER BY points DESC LIMIT 10'
        ).fetchall()

        con.close()

        await q.answer()

        await show(
            '🏆 برترین‌ها\n' +
            '\n'.join(
                f'{i}. {n} | {p:,} | سطح {l}'
                for i, (n, p, l) in enumerate(rows, 1)
            ),
            back_keyboard()
        )
        return

    if d == 'shop':
        await q.answer()
        await show(
            shop_text(),
            shop_keyboard()
        )
        return

    if d.startswith('buy:'):
        item = d.split(':', 1)[1]

        ensure_player(user)

        r, p = purchase(user.id, item)

        if r != 'success':
            await q.answer(
                {
                    'owned': 'قبلاً خریدی!',
                    'poor': 'سکه کافی نیست!',
                    'missing': 'محصول پیدا نشد.'
                }.get(r, 'خطا'),
                show_alert=True
            )
            return

        await q.answer('خرید موفق!')

        await show(
            f'🎉 خریدی: {SHOP[item][0]}\n'
            f'💰 موجودی: {p:,}',
            InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        '🛒 فروشگاه',
                        callback_data='shop'
                    )
                ],
                [
                    InlineKeyboardButton(
                        '🎒 کلکسیون',
                        callback_data='inventory'
                    )
                ],
                [
                    InlineKeyboardButton(
                        '🏠 منو',
                        callback_data='home'
                    )
                ]
            ])
        )
        return

    if d == 'inventory':
        await q.answer()
        await show(
            inventory_text(user.id),
            back_keyboard()
        )
        return

    if d == 'mission':
        day = datetime.now(timezone.utc).date().isoformat()

        con = db()
        r = con.execute(
            'SELECT messages,claimed FROM missions '
            'WHERE user_id=? AND day=?',
            (user.id, day)
        ).fetchone()
        con.close()

        n, cl = r or (0, 0)

        await q.answer()

        await show(
            f'🎯 مأموریت\n'
            f'💬 {n}/20\n'
            f'🎁 ۱۰۰ سکه\n' +
            (
                '✅ تکمیل شد.'
                if cl else 'در گروه فعالیت کن.'
            ),
            back_keyboard()
        )
        return

    if d == 'games':
        await q.answer()

        await show(
            '🎮 مرکز بازی\n'
            'برای دعوت روی پیام بازیکن ریپلای کن و /challenge بزن.',
            games_keyboard()
        )
        return

    if d.startswith('gameinfo:'):
        await q.answer()

        await show(
            {
                'gameinfo:ttt': '❌⭕ دوز؛ سه علامت پشت سر هم بساز.',
                'gameinfo:rps': '✊ سنگ کاغذ قیچی؛ هر دو بازیکن انتخاب کنند.',
                'gameinfo:math': '🧠 اولین پاسخ درست برنده است.'
            }.get(d, 'بازی'),
            back_keyboard()
        )
        return

    # SECURITY PANEL
    if d == 'panel' or d.startswith('toggle:'):
        if not await is_admin(u, user.id):
            await q.answer(
                'فقط مدیران گروه!',
                show_alert=True
            )
            return

        if d == 'panel':
            await q.answer()

            await show(
                '🛡 پنل امنیتی CAT GUARD',
                panel_keyboard(chat.id)
            )
            return

        key = d.split(':', 1)[1]

        if key not in SETTINGS:
            await q.answer('گزینه نامعتبر')
            return

        set_setting(
            chat.id,
            key,
            0 if setting(chat.id, key) else 1
        )

        await q.answer('تغییر کرد')

        await show(
            '🛡 پنل امنیتی CAT GUARD',
            panel_keyboard(chat.id)
        )
        return

    # CAPTCHA
    if d.startswith('cap:'):
        _, uid, ans = d.split(':')
        uid = int(uid)

        if user.id != uid:
            await q.answer(
                'این کپچا برای شما نیست.',
                show_alert=True
            )
            return

        if CAPTCHA_PENDING.get((chat.id, uid)) == int(ans):
            CAPTCHA_PENDING.pop((chat.id, uid), None)

            try:
                await c.bot.restrict_chat_member(
                    chat.id,
                    uid,
                    ChatPermissions.all_permissions()
                )
            except Exception:
                pass

            await q.answer('تأیید شد!')
            await show('✅ ورود تأیید شد.')

        else:
            await q.answer(
                'پاسخ اشتباه است.',
                show_alert=True
            )

        return

    # CHALLENGE
    if d.startswith('choose:'):
        _, kind, gid = d.split(':')
        it = CHALLENGES.get(gid)

        if not it or user.id != it['challenger']:
            await q.answer(
                'دعوت نامعتبر است.',
                show_alert=True
            )
            return

        it['kind'] = kind

        await q.answer('دعوت ارسال شد')

        await show(
            f"🎮 {it['challenger_name']} در برابر {it['target_name']}\n"
            'بازیکن دوم قبول کند:',
            InlineKeyboardMarkup([
                [
                    InlineKeyboardButton(
                        '✅ قبول',
                        callback_data=f'accept:{gid}'
                    ),
                    InlineKeyboardButton(
                        '❌ رد',
                        callback_data=f'reject:{gid}'
                    )
                ]
            ])
        )
        return

    if d.startswith('accept:'):
        gid = d.split(':')[1]
        it = CHALLENGES.get(gid)

        if not it or user.id != it['target']:
            await q.answer(
                'این دعوت برای شما نیست.',
                show_alert=True
            )
            return

        g = {
            'chat_id': chat.id,
            'message_id': q.message.message_id,
            'p1': it['challenger'],
            'p2': it['target'],
            'n1': it['challenger_name'],
            'n2': it['target_name'],
            'kind': it['kind']
        }

        GAMES[gid] = g
        CHALLENGES.pop(gid, None)

        await q.answer('شروع شد!')

        if g['kind'] == 'ttt':
            g.update(
                board=[None]*9,
                turn=g['p1']
            )

            await show(
                f"❌ {g['n1']} | ⭕ {g['n2']}\n"
                f"نوبت {g['n1']}",
                ttt_keyboard(gid, g['board'])
            )

        elif g['kind'] == 'rps':
            g['choices'] = {}

            await show(
                'هر دو بازیکن انتخاب خود را ثبت کنند.',
                rps_keyboard(gid)
            )

        else:
            question, ans = math_question()
            g['answer'] = ans

            await show(
                f'🧠 {question} = ؟',
                math_keyboard(gid, ans)
            )

        return

    if d.startswith('reject:'):
        gid = d.split(':')[1]
        it = CHALLENGES.get(gid)

        if not it or user.id != it['target']:
            await q.answer(
                'دعوت برای شما نیست.',
                show_alert=True
            )
            return

        CHALLENGES.pop(gid, None)

        await q.answer('رد شد')
        await show('❌ دعوت رد شد.')
        return

    if d.startswith('tt:'):
        _, gid, pos = d.split(':')
        pos = int(pos)

        g = GAMES.get(gid)

        if (
            not g or
            g['kind'] != 'ttt' or
            user.id not in (g['p1'], g['p2'])
        ):
            await q.answer('بازی یا بازیکن نامعتبر است.')
            return

        if user.id != g['turn']:
            await q.answer(
                'نوبت شما نیست.',
                show_alert=True
            )
            return

        if g['board'][pos]:
            await q.answer(
                'خانه پر است.',
                show_alert=True
            )
            return

        mark = '❌' if user.id == g['p1'] else '⭕'
        g['board'][pos] = mark

        w = ttt_winner(g['board'])

        if w:
            await q.answer()

            await finish_game(
                c,
                gid,
                g['p1'] if w == '❌' else g['p2'],
                f'🏆 {g["n1"] if w=="❌" else g["n2"]} برنده دوز شد!'
            )
            return

        if all(g['board']):
            await q.answer()
            await finish_game(
                c,
                gid,
                None,
                '🤝 دوز مساوی شد.'
            )
            return

        g['turn'] = (
            g['p2']
            if user.id == g['p1']
            else g['p1']
        )

        await q.answer()

        await show(
            f'نوبت: {g["n1"] if g["turn"]==g["p1"] else g["n2"]}',
            ttt_keyboard(gid, g['board'])
        )
        return

    if d.startswith('rp:'):
        _, gid, ch = d.split(':')
        g = GAMES.get(gid)

        if (
            not g or
            g['kind'] != 'rps' or
            user.id not in (g['p1'], g['p2'])
        ):
            await q.answer('بازی نامعتبر است.')
            return

        if user.id in g['choices']:
            await q.answer(
                'انتخاب ثبت شده.',
                show_alert=True
            )
            return

        g['choices'][user.id] = ch

        await q.answer('ثبت شد')

        if len(g['choices']) < 2:
            await show(
                'انتخاب ثبت شد؛ منتظر نفر دوم...',
                rps_keyboard(gid)
            )
            return

        a = g['choices'][g['p1']]
        b = g['choices'][g['p2']]

        names = {
            'r': 'سنگ',
            'p': 'کاغذ',
            's': 'قیچی'
        }

        res = (
            0 if a == b
            else (
                1 if {'r': 's', 's': 'p', 'p': 'r'}[a] == b
                else 2
            )
        )

        await finish_game(
            c,
            gid,
            None if res == 0 else (
                g['p1'] if res == 1 else g['p2']
            ),
            f"{g['n1']}: {names[a]}\n"
            f"{g['n2']}: {names[b]}\n" +
            (
                'مساوی!'
                if res == 0
                else f"🏆 {g['n1'] if res==1 else g['n2']} برنده شد!"
            )
        )
        return

    if d.startswith('ma:'):
        _, gid, ans = d.split(':')
        g = GAMES.get(gid)

        if (
            not g or
            g['kind'] != 'math' or
            user.id not in (g['p1'], g['p2'])
        ):
            await q.answer('بازی نامعتبر است.')
            return

        if int(ans) == g['answer']:
            await q.answer('درست!')

            await finish_game(
                c,
                gid,
                user.id,
                f"🏆 {g['n1'] if user.id==g['p1'] else g['n2']} برنده دوئل شد!"
            )

        else:
            await q.answer(
                'اشتباهه؛ دوباره تلاش کن.',
                show_alert=True
            )

        return

    await q.answer()


# ==========================================
# MESSAGE GUARD
# ==========================================

def normalize_text(t):
    trans = {
        'ي': 'ی',
        'ك': 'ک',
        '۰': '0',
        '۱': '1',
        '۲': '2',
        '۳': '3',
        '۴': '4',
        '۵': '5',
        '۶': '6',
        '۷': '7',
        '۸': '8',
        '۹': '9',
        '‌': ' ',
        'ـ': ''
    }

    for a, b in trans.items():
        t = t.replace(a, b)

    return re.sub(r'\s+', ' ', t.lower()).strip()


async def guard_message(u, c):
    m = u.effective_message
    chat = u.effective_chat
    user = u.effective_user

    if not m or not user or chat.type == ChatType.PRIVATE:
        return

    RECENT_MESSAGES[chat.id].append(m.message_id)

    if user.is_bot:
        return

    ensure_player(user)

    text = m.text or m.caption or ''
    norm = normalize_text(text)

    # جایزه گفتن کلمه مستقل «کت»
    # برای هر کاربر فقط یک‌بار در هر ۶۰ ثانیه
    if re.search(r'(?<!\w)کت(?!\w)', norm, flags=re.UNICODE):
        if reward_for_cat_word(user.id):
            try:
                await m.reply_text(
                    '🐱 کلمهٔ «کت» رو گفتی!\n'
                    '💰 +۱۰۰۰ سکه گرفتی!'
                )
            except Exception:
                pass

    if await is_admin(u, user.id):
        return

    con = db()

    trusted = con.execute(
        'SELECT 1 FROM guard_trusted WHERE chat_id=? AND user_id=?',
        (chat.id, user.id)
    ).fetchone()

    con.close()

    if trusted:
        return

    now = time.time()
    key = (chat.id, user.id)

    delay = SLOWMODE_CACHE.get(chat.id, 0)
    prev = SLOWMODE_TIMES.get(key, 0)

    if delay and now-prev < delay:
        try:
            await m.delete()
        except Exception:
            pass
        return

    if delay:
        SLOWMODE_TIMES[key] = now

    if now-XP_COOLDOWN.get(key, 0) > 60:
        XP_COOLDOWN[key] = now

        if add_xp(user.id, random.randint(3, 8)):
            try:
                await m.reply_text(
                    '🎉 سطح جدید گرفتی! پاداش سطح هم دریافت شد.'
                )
            except Exception:
                pass

    today = datetime.now(timezone.utc).date().isoformat()

    con = db()

    con.execute(
        '''
        INSERT INTO missions(user_id,day,messages)
        VALUES(?,?,1)
        ON CONFLICT(user_id,day)
        DO UPDATE SET messages=messages+1
        ''',
        (user.id, today)
    )

    r = con.execute(
        'SELECT messages,claimed FROM missions WHERE user_id=? AND day=?',
        (user.id, today)
    ).fetchone()

    if r and r[0] >= 20 and not r[1]:
        con.execute(
            'UPDATE missions SET claimed=1 WHERE user_id=? AND day=?',
            (user.id, today)
        )

        con.execute(
            'UPDATE players SET points=MIN(?,points+100) WHERE user_id=?',
            (MAX_POINTS, user.id)
        )

        notify = True

    else:
        notify = False

    con.commit()
    con.close()

    if notify:
        try:
            await m.reply_text(
                '🎯 مأموریت کامل شد! +۱۰۰ سکه گرفتی.'
            )
        except Exception:
            pass

    if chat.id in RAID_MODE and setting(chat.id, 'raid'):
        try:
            await m.delete()
        except Exception:
            pass
        return

    if setting(chat.id, 'antispam'):
        q = MESSAGE_TIMES[key]
        q.append(now)

        while q and now-q[0] > 8:
            q.popleft()

        if len(q) >= 6:
            try:
                await m.delete()

                await c.bot.restrict_chat_member(
                    chat.id,
                    user.id,
                    ChatPermissions(can_send_messages=False),
                    until_date=int(time.time())+60
                )

                log_event(
                    chat.id,
                    f'ضداسپم: {user.id}'
                )

            except Exception:
                pass

            return

    if (
        setting(chat.id, 'antilink') and
        any(
            not domain_allowed(chat.id, x)
            for x in URL_PATTERN.findall(text)
        )
    ):
        try:
            await m.delete()
            log_event(
                chat.id,
                f'حذف لینک از {user.id}'
            )
        except Exception:
            pass
        return

    if (
        setting(chat.id, 'badwords') and
        any(normalize_text(w) in norm for w in BAD_WORDS)
    ):
        try:
            await m.delete()
            log_event(
                chat.id,
                f'فیلتر کلمات: {user.id}'
            )
        except Exception:
            pass
        return

    if setting(chat.id, 'antiad') and len(URL_PATTERN.findall(text)) >= 3:
        try:
            await m.delete()
            log_event(
                chat.id,
                f'ضدتبلیغات: {user.id}'
            )
        except Exception:
            pass
        return

    if setting(chat.id, 'antiforward') and m.forward_origin:
        try:
            await m.delete()
        except Exception:
            pass


# ==========================================
# EXTRA COMMANDS
# ==========================================

async def slowmode(u, c):
    if not await admin_required(u):
        return

    if not c.args or not c.args[0].isdigit():
        await u.effective_message.reply_text(
            'مثال: /slowmode 10 | خاموش: /slowmode 0'
        )
        return

    n = max(0, min(int(c.args[0]), 3600))
    SLOWMODE_CACHE[u.effective_chat.id] = n

    await u.effective_message.reply_text(
        f'🐢 اسلومود: {n} ثانیه'
    )


async def backup(u, c):
    if not await admin_required(u):
        return

    try:
        with open(DB_PATH, 'rb') as f:
            await c.bot.send_document(
                u.effective_chat.id,
                document=f,
                filename='cat_point_backup.db',
                caption='💾 پشتیبان CAT POINT'
            )

    except Exception:
        await u.effective_message.reply_text(
            'پشتیبان‌گیری ناموفق بود.'
        )


# ==========================================
# PERSIAN COMMANDS
# ==========================================

PERSIAN_COMMANDS = {
    'شروع': start,
    'راهنما': help_cmd,
    'پروفایل': profile,
    'موجودی': balance,
    'روزانه': daily,
    'برترین': top,
    'انتقال': pay,
    'فروشگاه': shop,
    'خرید': buy,
    'کلکسیون': inventory_cmd,
    'ماموریت': mission,
    'بازی': games_cmd,
    'چالش': challenge,
    'پنل': panel,
    'آمار': stats,
    'وضعیت': guard_status,
    'گزارشات': guard_logs,
    'اخطار': warn,
    'حذف_اخطار': unwarn,
    'سکوت': mute,
    'آزاد': unmute,
    'مسدود': ban,
    'رفع_مسدود': unban,
    'اخراج': kick,
    'حذف': del_cmd,
    'پاکسازی': purge,
    'سنجاق': pin,
    'مدیران': admins,
    'آیدی': id_cmd,
    'گزارش': report,
    'قفل': lock,
    'بازکردن': unlock,
    'ضدرید': raid,
    'اعتماد': trust,
    'بی_اعتماد': untrust,
    'دامنه_مجاز': allowdomain,
    'حذف_دامنه': unallowdomain,
    'خوشامد': setwelcome,
    'پشتیبان': backup,
    'اسلومود': slowmode,
    'پنل_مالک': ownerpanel,
    'شارژ': rich,
    'افزودن_سکه': addpoints,
    'تنظیم_سکه': setpoints,
    'کسر_سکه': removepoints,
    'اقتصاد': economy,
    'ثروتمندترین': wealth,
    'تاریخچه': history,

    # دستورات پت
    'پت': pet_cmd,
    'غذا': feed_pet,
    'بازی_با_پت': play_pet,
    'اسم_پت': rename_pet
}


async def persian_command_router(u, c):
    m = u.effective_message

    if not m or not m.text:
        return

    parts = m.text.strip().split()
    cmd = parts[0].split('@')[0].lstrip('/')

    if cmd not in PERSIAN_COMMANDS:
        return

    await PERSIAN_COMMANDS[cmd](
        u,
        SimpleNamespace(
            bot=c.bot,
            args=parts[1:]
        )
    )


async def error_handler(u, c):
    log.exception(
        'Bot error: %s',
        c.error
    )


# ==========================================
# MAIN
# ==========================================

def main():
    if not TOKEN:
        raise RuntimeError(
            'متغیر BOT_TOKEN تنظیم نشده است.'
        )

    init_db()

    app = Application.builder().token(TOKEN).build()

    commands = {
        'start': start,
        'help': help_cmd,
        'me': profile,
        'balance': balance,
        'daily': daily,
        'top': top,
        'pay': pay,
        'shop': shop,
        'buy': buy,
        'inventory': inventory_cmd,
        'mission': mission,
        'games': games_cmd,
        'challenge': challenge,

        'panel': panel,
        'stats': stats,
        'guardstatus': guard_status,
        'guardlog': guard_logs,

        'warn': warn,
        'unwarn': unwarn,
        'mute': mute,
        'unmute': unmute,
        'ban': ban,
        'unban': unban,
        'kick': kick,
        'del': del_cmd,
        'purge': purge,
        'pin': pin,
        'admins': admins,
        'id': id_cmd,
        'report': report,
        'lock': lock,
        'unlock': unlock,
        'raid': raid,
        'trust': trust,
        'untrust': untrust,
        'allowdomain': allowdomain,
        'unallowdomain': unallowdomain,
        'setwelcome': setwelcome,
        'backup': backup,
        'slowmode': slowmode,

        'ownerpanel': ownerpanel,
        'rich': rich,
        'addpoints': addpoints,
        'setpoints': setpoints,
        'removepoints': removepoints,
        'economy': economy,
        'wealth': wealth,
        'history': history,

        # Pet commands
        'pet': pet_cmd,
        'feed': feed_pet,
        'playpet': play_pet,
        'renamepet': rename_pet
    }

    for name, handler in commands.items():
        app.add_handler(
            CommandHandler(name, handler),
            group=0
        )

    app.add_handler(
        MessageHandler(
            filters.TEXT & filters.Regex(r'^/'),
            persian_command_router
        ),
        group=0
    )

    app.add_handler(
        CallbackQueryHandler(callbacks),
        group=0
    )

    app.add_handler(
        MessageHandler(
            filters.StatusUpdate.NEW_CHAT_MEMBERS,
            new_members
        ),
        group=1
    )

    app.add_handler(
        MessageHandler(
            filters.ChatType.GROUPS &
            ~filters.StatusUpdate.ALL,
            guard_message
        ),
        group=1
    )

    app.add_error_handler(error_handler)

    log.info('CAT POINT + CAT GUARD started')

    app.run_polling(
        drop_pending_updates=True
    )


if __name__ == '__main__':
    main()
