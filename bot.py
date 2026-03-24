import asyncio
import logging
import os
import sqlite3
from typing import List

from flask import Flask, request
from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaVideo,
    KeyboardButton,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
    Update,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

logging.basicConfig(
    format="%(asctime)s | %(name)s | %(levelname)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

BOT_TOKEN = os.getenv("BOT_TOKEN", "8584521453:AAEfu6JevuPwYRIxrjo3RgzLyI8siZivyvI")
ADMIN_IDS = {
    int(x.strip()) for x in os.getenv("ADMIN_IDS", "1373770668").split(",") if x.strip().isdigit()
}
DB_PATH = os.getenv("DB_PATH", "videos.db")
WEBHOOK_BASE_URL = os.getenv("WEBHOOK_BASE_URL", "").rstrip("/")

CATEGORIES = [
    ("🎵 Երգեր", "music"),
    ("😂 Հումոր", "funny"),
    ("❤️ Սեր", "love"),
    ("👶 Baby", "baby"),
    ("🏎️ Cars", "cars"),
    ("⚽ Sport", "sport"),
    ("🎮 Gaming", "gaming"),
    ("🎬 Cinema", "cinema"),
]

WEBHOOK_PATH = f"/{BOT_TOKEN}" if BOT_TOKEN else "/webhook"

flask_app = Flask(__name__)
application = Application.builder().token(BOT_TOKEN).build()


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    conn = db()
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS videos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            description TEXT,
            file_id TEXT NOT NULL,
            unique_file_id TEXT,
            caption TEXT,
            tags TEXT NOT NULL,
            category TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    try:
        cur.execute("ALTER TABLE videos ADD COLUMN category TEXT")
    except sqlite3.OperationalError:
        pass
    conn.commit()
    conn.close()


def normalize_tags(tags_text: str) -> str:
    parts = []
    raw_text = tags_text.replace("#", " ").replace(",", " ").replace("|", " ")
    for raw in raw_text.split():
        tag = raw.strip().lower()
        if tag and tag not in parts:
            parts.append(tag)
    return " ".join(parts)


def add_video_record(
    title: str,
    description: str,
    file_id: str,
    unique_file_id: str,
    caption: str,
    tags: str,
    category: str,
) -> int:
    conn = db()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO videos (title, description, file_id, unique_file_id, caption, tags, category)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (title, description, file_id, unique_file_id, caption, tags, category),
    )
    conn.commit()
    row_id = cur.lastrowid
    conn.close()
    return row_id


def list_last_videos(limit: int = 6) -> List[sqlite3.Row]:
    conn = db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM videos ORDER BY id DESC LIMIT ?", (limit,))
    rows = cur.fetchall()
    conn.close()
    return rows


def list_random_videos(limit: int = 6) -> List[sqlite3.Row]:
    conn = db()
    cur = conn.cursor()
    cur.execute("SELECT * FROM videos ORDER BY RANDOM() LIMIT ?", (limit,))
    rows = cur.fetchall()
    conn.close()
    return rows


def list_videos_by_category(category: str, limit: int = 6) -> List[sqlite3.Row]:
    conn = db()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT * FROM videos
        WHERE LOWER(COALESCE(category, '')) = ?
           OR LOWER(tags) LIKE ?
        ORDER BY id DESC
        LIMIT ?
        """,
        (category.lower(), f"%{category.lower()}%", limit),
    )
    rows = cur.fetchall()
    conn.close()
    return rows


def search_videos_by_tags(query: str, limit: int = 6) -> List[sqlite3.Row]:
    tokens = [x.strip().lower() for x in query.replace("#", " ").replace(",", " ").split() if x.strip()]
    conn = db()
    cur = conn.cursor()

    if not tokens:
        conn.close()
        return []

    where_parts = []
    params: List[str] = []
    for token in tokens:
        where_parts.append("LOWER(tags) LIKE ?")
        params.append(f"%{token}%")

    sql = f"""
        SELECT *
        FROM videos
        WHERE {" AND ".join(where_parts)}
        ORDER BY id DESC
        LIMIT ?
    """
    params.append(limit)
    cur.execute(sql, params)
    rows = cur.fetchall()
    conn.close()
    return rows


def is_admin(user_id: int | None) -> bool:
    return bool(user_id is not None and user_id in ADMIN_IDS)


def get_main_menu(user_id: int | None) -> ReplyKeyboardMarkup:
    if is_admin(user_id):
        keyboard = [
            [KeyboardButton("🔍 Որոնել"), KeyboardButton("📂 Կատեգորիաներ")],
            [KeyboardButton("🎲 Ռանդոմ վիդեոներ"), KeyboardButton("🎬 Վերջին վիդեոները")],
            [KeyboardButton("➕ Ավելացնել վիդեո"), KeyboardButton("🛠 Ադմին օգնություն")],
            [KeyboardButton("ℹ️ Օգնություն"), KeyboardButton("❌ Փակել մենյուն")],
        ]
    else:
        keyboard = [
            [KeyboardButton("🔍 Որոնել"), KeyboardButton("📂 Կատեգորիաներ")],
            [KeyboardButton("🎲 Ռանդոմ վիդեոներ"), KeyboardButton("🎬 Վերջին վիդեոները")],
            [KeyboardButton("ℹ️ Օգնություն"), KeyboardButton("❌ Փակել մենյուն")],
        ]
    return ReplyKeyboardMarkup(keyboard, resize_keyboard=True)


def get_categories_keyboard() -> InlineKeyboardMarkup:
    rows = []
    row = []
    for i, (label, value) in enumerate(CATEGORIES, start=1):
        row.append(InlineKeyboardButton(label, callback_data=f"cat:{value}"))
        if i % 2 == 0:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([InlineKeyboardButton("❌ Փակել կատեգորիաները", callback_data="cat_close")])
    return InlineKeyboardMarkup(rows)


async def send_video_rows_message(message, rows: List[sqlite3.Row]) -> None:
    if not rows:
        await message.reply_text("Ներեցեք, ցավոք չունենք դեռ նման բաժնում կամ թեգով վիդեո։")
        return
    media = [InputMediaVideo(media=row["file_id"]) for row in rows[:6]]
    await message.reply_media_group(media)


async def send_video_rows_callback(query, rows: List[sqlite3.Row]) -> None:
    if not rows:
        await query.message.reply_text("Ներեցեք, ցավոք չունենք դեռ նման բաժնում կամ թեգով վիդեո։")
        return
    media = [InputMediaVideo(media=row["file_id"]) for row in rows[:6]]
    await query.message.reply_media_group(media)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    name = user.first_name if user else "օգտվող"
    user_id = user.id if user else None

    if is_admin(user_id):
        text = (
            f"Բարև {name} 👋\n\n"
            "Կարող ես որոնել, ընտրել կատեգորիա, ստանալ ռանդոմ վիդեոներ կամ ավելացնել նոր վիդեո։\n\n"
            "Սլեշ հրամաններ՝\n"
            "/start\n/help\n/categories\n/random\n/latest\n/search baby\n/addvideo\n/admin\n/myid"
        )
    else:
        text = (
            f"Բարև {name} 👋\n\n"
            "Ընտրիր մենյուից կամ գրիր թեգը, օրինակ՝ բեյբի\n\n"
            "Սլեշ հրամաններ՝\n"
            "/start\n/help\n/categories\n/random\n/latest\n/search baby"
        )

    await update.message.reply_text(text, reply_markup=get_main_menu(user_id))


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id if update.effective_user else None
    text = (
        "Օգնություն\n\n"
        "Սլեշ հրամաններ՝\n"
        "/start - բացել մենյուն\n"
        "/help - օգնություն\n"
        "/categories - բացել կատեգորիաները\n"
        "/random - մինչև 6 ռանդոմ վիդեո\n"
        "/latest - վերջին 6 վիդեոները\n"
        "/search բառ - թեգով որոնում\n"
    )
    if is_admin(user_id):
        text += "/addvideo - ավելացնել վիդեո\n/admin - ադմին օգնություն\n/myid - իմ ID-ն\n"
    await update.message.reply_text(text, reply_markup=get_main_menu(user_id))


async def admin_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id if update.effective_user else None
    if not is_admin(user_id):
        await update.message.reply_text("Այս բաժինը հասանելի է միայն ադմինին։")
        return

    category_list = "\n".join([f"- {label} => {value}" for label, value in CATEGORIES])

    await update.message.reply_text(
        "Ադմին օգնություն\n\n"
        "Վիդեո ավելացնելու ձևաչափը՝\n"
        "Վերնագիր | Նկարագրություն | category | թեգ1 թեգ2 թեգ3\n\n"
        "Օրինակ՝\n"
        "Baby clip | Baby երգ | baby | բեյբի baby music song\n\n"
        "Հասանելի category-ներ՝\n"
        f"{category_list}",
        reply_markup=get_main_menu(user_id),
    )


async def myid(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    await update.message.reply_text(f"Քո Telegram ID-ն է՝ {user.id}")


async def addvideo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id if update.effective_user else None
    if not is_admin(user_id):
        await update.message.reply_text("Այս հրամանը միայն ադմինի համար է։")
        return

    context.user_data["awaiting_video"] = True
    context.user_data["awaiting_metadata"] = False
    context.user_data.pop("pending_video", None)

    await update.message.reply_text(
        "Ուղարկիր վիդեոն, հետո հաջորդ հաղորդագրությամբ գրիր այս ձևաչափով՝\n\n"
        "Վերնագիր | Նկարագրություն | category | թեգ1 թեգ2 թեգ3",
        reply_markup=get_main_menu(user_id),
    )


async def save_incoming_video(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user_id = update.effective_user.id if update.effective_user else None
    if not is_admin(user_id):
        return

    if not context.user_data.get("awaiting_video"):
        return

    msg = update.message
    if not msg or not msg.video:
        return

    context.user_data["pending_video"] = {
        "file_id": msg.video.file_id,
        "unique_file_id": msg.video.file_unique_id,
        "caption": msg.caption or "",
    }
    context.user_data["awaiting_video"] = False
    context.user_data["awaiting_metadata"] = True

    await update.message.reply_text(
        "Վիդեոն ստացվեց ✅\nՀիմա ուղարկիր՝\nՎերնագիր | Նկարագրություն | category | թեգ1 թեգ2 թեգ3",
        reply_markup=get_main_menu(user_id),
    )


async def save_metadata(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    pending = context.user_data.get("pending_video")
    if not context.user_data.get("awaiting_metadata") or not pending:
        return

    user_id = update.effective_user.id if update.effective_user else None
    if not is_admin(user_id):
        return

    text = (update.message.text or "").strip()
    parts = [x.strip() for x in text.split("|")]
    if len(parts) < 4:
        await update.message.reply_text(
            "Սխալ ձևաչափ։ Օրինակ՝\nBaby clip | Baby երգ | baby | բեյբի baby music song",
            reply_markup=get_main_menu(user_id),
        )
        return

    title, description, category, tags_text = parts[0], parts[1], parts[2].lower(), parts[3]
    tags = normalize_tags(tags_text)

    allowed_categories = [c[1] for c in CATEGORIES]
    if category and category not in allowed_categories:
        await update.message.reply_text(
            "Սխալ category։ Օգտագործիր՝ music, funny, love, baby, cars, sport, gaming, cinema",
            reply_markup=get_main_menu(user_id),
        )
        return

    if not tags:
        await update.message.reply_text("Գրիր առնվազն 1 թեգ։", reply_markup=get_main_menu(user_id))
        return

    if category and category not in tags.split():
        tags = f"{tags} {category}".strip()

    row_id = add_video_record(
        title=title,
        description=description,
        file_id=pending["file_id"],
        unique_file_id=pending["unique_file_id"],
        caption=pending["caption"],
        tags=tags,
        category=category,
    )

    context.user_data.pop("pending_video", None)
    context.user_data["awaiting_metadata"] = False

    await update.message.reply_text(
        f"Պահպանվեց ✅\nID: {row_id}\nCategory: {category}\nԹեգեր: {tags}",
        reply_markup=get_main_menu(user_id),
    )


async def latest_videos(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    rows = list_last_videos(limit=6)
    await send_video_rows_message(update.message, rows)


async def random_videos(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    rows = list_random_videos(limit=6)
    await send_video_rows_message(update.message, rows)


async def show_categories(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text("Ընտրիր category-ն 👇", reply_markup=get_categories_keyboard())


async def category_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    data = query.data or ""

    if data == "cat_close":
        await query.message.edit_text("Կատեգորիաները փակվեցին։")
        return

    if data.startswith("cat:"):
        category = data.split(":", 1)[1]
        rows = list_videos_by_category(category, limit=6)
        await send_video_rows_callback(query, rows)


async def search_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query_text = " ".join(context.args).strip()
    user_id = update.effective_user.id if update.effective_user else None
    if not query_text:
        await update.message.reply_text("Օգտագործում՝ /search բեյբի", reply_markup=get_main_menu(user_id))
        return
    rows = search_videos_by_tags(query_text, limit=6)
    await send_video_rows_message(update.message, rows)


async def user_text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg = update.message
    if not msg or not msg.text:
        return

    text = msg.text.strip()
    user_id = update.effective_user.id if update.effective_user else None

    if context.user_data.get("awaiting_metadata"):
        await save_metadata(update, context)
        return

    if text.startswith("/"):
        return

    if text == "🔍 Որոնել":
        await msg.reply_text("Գրիր որոնման թեգը կամ օգտագործիր /search բեյբի", reply_markup=get_main_menu(user_id))
        return

    if text == "📂 Կատեգորիաներ":
        await show_categories(update, context)
        return

    if text == "🎲 Ռանդոմ վիդեոներ":
        await random_videos(update, context)
        return

    if text == "🎬 Վերջին վիդեոները":
        await latest_videos(update, context)
        return

    if text == "➕ Ավելացնել վիդեո":
        await addvideo(update, context)
        return

    if text == "🛠 Ադմին օգնություն":
        await admin_help(update, context)
        return

    if text == "ℹ️ Օգնություն":
        await help_command(update, context)
        return

    if text == "❌ Փակել մենյուն":
        await msg.reply_text("Մենյուն փակվեց։ Կրկին բացելու համար գրիր /start", reply_markup=ReplyKeyboardRemove())
        return

    rows = search_videos_by_tags(text, limit=6)
    await send_video_rows_message(msg, rows)


def register_handlers() -> None:
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("categories", show_categories))
    application.add_handler(CommandHandler("random", random_videos))
    application.add_handler(CommandHandler("latest", latest_videos))
    application.add_handler(CommandHandler("search", search_command))
    application.add_handler(CommandHandler("admin", admin_help))
    application.add_handler(CommandHandler("myid", myid))
    application.add_handler(CommandHandler("addvideo", addvideo))
    application.add_handler(CallbackQueryHandler(category_callback, pattern=r"^cat:|^cat_close$"))
    application.add_handler(MessageHandler(filters.VIDEO, save_incoming_video))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, user_text_handler))


@flask_app.route("/", methods=["GET"])
def health() -> str:
    return "Bot is running"


@flask_app.route(WEBHOOK_PATH, methods=["POST"])
def webhook():
    update = Update.de_json(request.get_json(force=True), application.bot)
    application.update_queue.put_nowait(update)
    return "OK", 200


async def on_startup() -> None:
    await application.initialize()
    await application.start()
    if WEBHOOK_BASE_URL and BOT_TOKEN:
        webhook_url = f"{WEBHOOK_BASE_URL}{WEBHOOK_PATH}"
        await application.bot.set_webhook(url=webhook_url)
        logger.info("Webhook set to %s", webhook_url)


async def on_shutdown() -> None:
    await application.stop()
    await application.shutdown()


register_handlers()
init_db()

if __name__ == "__main__":
    if not BOT_TOKEN:
        raise RuntimeError("BOT_TOKEN միջավայրի փոփոխականը լրացված չէ։")

    asyncio.run(on_startup())
    try:
        port = int(os.environ.get("PORT", "10000"))
        flask_app.run(host="0.0.0.0", port=port)
    finally:
        asyncio.run(on_shutdown())
