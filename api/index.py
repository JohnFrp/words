import os
import re
import time
import threading
import requests
from bs4 import BeautifulSoup
from flask import Flask, render_template, request, jsonify
from init_data_py import validate_by_hash, errors

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE_DIR = os.path.join(BASE_DIR, "templates")

app = Flask(__name__, template_folder=TEMPLATE_DIR)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()
TELEGRAM_API = f"https://api.telegram.org/bot{BOT_TOKEN}"

LENGTH_BUTTONS = [3, 4, 5, 6, 7, 8]

PROXY_SERVICES = [
    "https://api.allorigins.win/raw?url=",
    "https://corsproxy.io/?",
]

TARGET_URLS = [
    "https://shoptips24.com/binance-word-of-the-day-answer-today/",
    "https://miningcombo.com/binance-word-of-the-day/",
    "https://incomopedia.com/binance-word-of-the-day-answers-today/",
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    )
}

_cache_lock = threading.Lock()
_cache = {"data": None, "error": None, "ts": 0}
CACHE_TTL = 60


# ============================================================
# Scraping (unchanged)
# ============================================================

def fetch_url(url):
    try:
        r = requests.get(url, headers=HEADERS, timeout=4)
        if r.status_code == 200 and r.text:
            return r.text
        print(f"Direct fetch {url} -> {r.status_code}")
    except Exception as e:
        print(f"Direct fetch {url} failed: {e}")

    for proxy in PROXY_SERVICES:
        try:
            proxy_url = proxy + requests.utils.quote(url, safe="")
            r = requests.get(proxy_url, headers=HEADERS, timeout=4)
            if r.status_code == 200 and r.text:
                return r.text
            print(f"Proxy {proxy} -> {r.status_code}")
        except Exception as e:
            print(f"Proxy {proxy} failed: {e}")
    return None


def validate_word(text, min_length, max_length):
    return (
        min_length <= len(text) <= max_length
        and text.isupper()
        and bool(re.match(r"^[A-Z]+$", text))
    )


def extract_words(html, min_length=3, max_length=8):
    soup = BeautifulSoup(html, "html.parser")
    words = set()
    for tag in soup.find_all(["li", "p", "b", "strong", "td", "code"]):
        for chunk in tag.get_text().split():
            cleaned = chunk.strip(".,:;!?\"'()[]{}<>")
            if validate_word(cleaned, min_length, max_length):
                words.add(cleaned)
    return list(words)


def group_words_by_length(words):
    grouped = {}
    for word in words:
        grouped.setdefault(len(word), []).append(word)
    for length in grouped:
        grouped[length] = sorted(set(grouped[length]))
    return dict(sorted(grouped.items()))


def get_grouped_words(min_length=3, max_length=8, use_cache=True):
    now = time.time()
    with _cache_lock:
        if use_cache and _cache["data"] is not None and (now - _cache["ts"]) < CACHE_TTL:
            return _cache["data"], _cache["error"]

    errors_list, all_words = [], []
    for url in TARGET_URLS:
        try:
            html = fetch_url(url)
            if html:
                all_words.extend(extract_words(html, min_length, max_length))
            else:
                errors_list.append(f"fetch failed: {url}")
        except Exception as e:
            errors_list.append(f"error {url}: {e}")

    grouped = group_words_by_length(list(set(all_words)))
    error_msg = " | ".join(errors_list) if (errors_list and not grouped) else None

    with _cache_lock:
        _cache["data"] = grouped
        _cache["error"] = error_msg
        _cache["ts"] = now
    return grouped, error_msg


# ============================================================
# HTML formatting (unchanged)
# ============================================================

def esc(text):
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _render_word_grid(words, per_line=3):
    if not words:
        return "<i>—</i>"
    lines = []
    for i in range(0, len(words), per_line):
        row = words[i:i + per_line]
        padded = [f"<code>{esc(w):<8}</code>" for w in row]
        lines.append("  ".join(padded).rstrip())
    return "\n".join(lines)


def format_words_for_telegram(grouped_words, filter_len=None):
    if not grouped_words:
        return (
            "╭──────────────────────────╮\n"
            "│  ⚠️  <b>NO WORDS FOUND</b>        │\n"
            "╰──────────────────────────╯\n\n"
            "<i>Sources are temporarily unavailable.</i>"
        )
    if filter_len is not None and filter_len not in grouped_words:
        return (
            "╭──────────────────────────╮\n"
            f"│  🔍  <b>NO {filter_len}-LETTER WORDS</b>    │\n"
            "╰──────────────────────────╯\n\n"
            "<i>Try another length or tap</i> <b>All</b>."
        )
    lengths = (
        [filter_len]
        if (filter_len is not None and filter_len in grouped_words)
        else sorted(grouped_words.keys())
    )
    total = sum(len(grouped_words[l]) for l in lengths)
    lines = [
        "╭──────────────────────────╮",
        "│  ✨  <b>WORD OF THE DAY</b>       │",
        "│  <i>Binance · Today</i>          │",
        "╰──────────────────────────╯",
        "",
    ]
    for length in lengths:
        words = grouped_words[length]
        lines.append(f"<b>🔤  {length} LETTERS</b>  <code>·  {len(words)}</code>")
        lines.append("┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄")
        per_line = 2 if length >= 7 else 3
        lines.append(_render_word_grid(words, per_line=per_line))
        lines.append("")
    lines.append("┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄")
    lines.append(f"💡 <i>{total} word(s) shown · tap a button below</i>")
    return "\n".join(lines)


def format_welcome():
    return (
        "╭──────────────────────────╮\n"
        "│  👋  <b>WELCOME</b>               │\n"
        "│  <i>Binance Word of the Day</i>  │\n"
        "╰──────────────────────────╯\n\n"
        "<b>How to use</b>\n"
        "┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄\n"
        "• Tap a <b>Length</b> button below\n"
        "• Or send a number <code>3</code>–<code>8</code>\n"
        "• Send <code>/words</code> for all lengths\n"
        "• Tap <b>🚀 Mini App</b> to open the full view\n\n"
        "<i>Words refresh every 60 seconds.</i>"
    )


def format_status():
    data = _cache["data"] or {}
    keys = ", ".join(str(k) for k in sorted(data.keys())) or "—"
    age = int(time.time() - _cache["ts"]) if _cache["ts"] else 0
    return (
        "╭──────────────────────────╮\n"
        "│  ⚙️  <b>STATUS</b>                │\n"
        "╰──────────────────────────╯\n\n"
        f"• Token: <b>{'set' if BOT_TOKEN else 'missing'}</b>\n"
        f"• Cache keys: <code>{esc(keys)}</code>\n"
        f"• Cache age: <b>{age}s</b> / {CACHE_TTL}s\n"
        f"• Total words: <b>{sum(len(v) for v in data.values())}</b>"
    )


# ============================================================
# Keyboards
# ============================================================

def build_length_keyboard(selected=None):
    def label(n):
        mark = "◉" if selected == n else "○"
        return f"{mark} Length {n}"

    all_label = "◉ All (3–8)" if selected == "all" else "▸ All (3–8)"

    return {
        "inline_keyboard": [
            [{"text": label(3), "callback_data": "len:3"},
             {"text": label(4), "callback_data": "len:4"},
             {"text": label(5), "callback_data": "len:5"}],
            [{"text": label(6), "callback_data": "len:6"},
             {"text": label(7), "callback_data": "len:7"},
             {"text": label(8), "callback_data": "len:8"}],
            [{"text": all_label, "callback_data": "len:all"}],
            [{"text": "📤 Share",
              "url": "https://t.me/share/url?url=https://t.me/BinanceWordsbot&text=Binance+Word+of+the+Day"}],
        ]
    }


def build_refresh_keyboard(selected=None, miniapp_url=None):
    kb = build_length_keyboard(selected=selected)
    # Insert Mini App button at top if URL available
    if miniapp_url:
        kb["inline_keyboard"].insert(0, [
            {"text": "🚀 Open Mini App", "web_app": {"url": miniapp_url}}
        ])
    kb["inline_keyboard"].insert(0, [{"text": "🔄 Refresh", "callback_data": "refresh"}])
    return kb


# ============================================================
# Telegram transport
# ============================================================

def _log_response(label, r):
    try:
        body = r.text
    except Exception:
        body = "<no body>"
    print(f"{label} -> {r.status_code}: {body[:500]}")


def answer_callback_query(callback_query_id, text=None):
    if not BOT_TOKEN or not callback_query_id:
        return
    payload = {"callback_query_id": callback_query_id}
    if text:
        payload["text"] = text
    try:
        r = requests.post(f"{TELEGRAM_API}/answerCallbackQuery", json=payload, timeout=10)
        _log_response("answerCallbackQuery", r)
    except Exception as e:
        print(f"answerCallbackQuery exception: {e}")


def send_telegram_message(chat_id, text, reply_markup=None):
    if not BOT_TOKEN:
        print("sendMessage skipped: BOT_TOKEN missing")
        return
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        r = requests.post(f"{TELEGRAM_API}/sendMessage", json=payload, timeout=10)
        _log_response("sendMessage", r)
        if r.status_code != 200:
            fallback = {
                "chat_id": chat_id,
                "text": re.sub(r"<[^>]+>", "", text),
                "disable_web_page_preview": True,
            }
            if reply_markup:
                fallback["reply_markup"] = reply_markup
            r2 = requests.post(f"{TELEGRAM_API}/sendMessage", json=fallback, timeout=10)
            _log_response("sendMessage(fallback)", r2)
    except Exception as e:
        print(f"sendMessage exception: {e}")


def edit_telegram_message(chat_id, message_id, text, reply_markup=None):
    if not BOT_TOKEN:
        return
    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        r = requests.post(f"{TELEGRAM_API}/editMessageText", json=payload, timeout=10)
        _log_response("editMessageText", r)
        if r.status_code == 400 and "message is not modified" in r.text:
            return
        if r.status_code != 200:
            send_telegram_message(chat_id, text, reply_markup=reply_markup)
    except Exception as e:
        print(f"editMessageText exception: {e}")


# ============================================================
# Mini App Routes
# ============================================================

@app.route("/miniapp")
def miniapp_page():
    """Serve the Mini App HTML page."""
    return render_template("miniapp.html")


@app.route("/miniapp/data", methods=["POST"])
def miniapp_data():
    """Validate initData and return word data for the Mini App."""
    payload = request.get_json(silent=True) or {}
    init_data = payload.get("initData", "")

    if not init_data:
        return jsonify({"error": "Missing initData"}), 400

    try:
        # Validate with bot token; expires after 1 hour
        parsed = validate_by_hash(init_data, BOT_TOKEN, expires_in=3600)
        user_id = parsed.user.id if parsed.user else None
        print(f"Mini App validated for user: {user_id}")
    except errors.ExpiredError:
        return jsonify({"error": "Session expired. Please reopen the app."}), 401
    except errors.InvalidInitDataError:
        return jsonify({"error": "Invalid authentication."}), 401
    except Exception as e:
        print(f"Mini App validation error: {e}")
        return jsonify({"error": "Validation failed."}), 401

    grouped_words, _ = get_grouped_words(3, 8)
    return jsonify({"words": grouped_words, "user_id": user_id})


# ============================================================
# Flask routes (webhook, health, index)
# ============================================================

@app.route("/")
def index():
    grouped_words, error = get_grouped_words(3, 8)
    return render_template("index.html", grouped_words=grouped_words, error=error)


@app.route("/health")
def health():
    return jsonify({
        "ok": True,
        "bot_token_set": bool(BOT_TOKEN),
        "webhook_secret_set": bool(WEBHOOK_SECRET),
        "cached_groups": list((_cache["data"] or {}).keys()),
        "cache_age": int(time.time() - _cache["ts"]) if _cache["ts"] else None,
    })


@app.route("/webhook", methods=["GET", "POST"])
def telegram_webhook():
    if WEBHOOK_SECRET:
        if request.headers.get("X-Telegram-Bot-Api-Secret-Token") != WEBHOOK_SECRET:
            print("Webhook rejected: bad secret")
            return jsonify({"ok": False}), 403

    update = request.get_json(silent=True) or {}
    print("Update received:", str(update)[:300])

    # Build Mini App URL dynamically from request host
    miniapp_url = f"https://{request.host}/miniapp"

    # 1. Inline keyboard taps
    callback_query = update.get("callback_query")
    if callback_query:
        query_id = callback_query.get("id")
        data = callback_query.get("data", "")
        msg = callback_query.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        message_id = msg.get("message_id")

        answer_callback_query(query_id)

        if not (chat_id and message_id):
            return jsonify({"ok": True})

        if data == "refresh":
            with _cache_lock:
                _cache["ts"] = 0
            grouped_words, _ = get_grouped_words(3, 8)
            reply = format_words_for_telegram(grouped_words)
            edit_telegram_message(
                chat_id, message_id, reply,
                reply_markup=build_refresh_keyboard(selected="all", miniapp_url=miniapp_url),
            )
            return jsonify({"ok": True})

        if data.startswith("len:"):
            choice = data.split(":", 1)[1]
            grouped_words, error = get_grouped_words(3, 8)

            if choice == "all":
                reply = error if (error and not grouped_words) else format_words_for_telegram(grouped_words)
                selected = "all"
            elif choice.isdigit():
                reply = error if (error and not grouped_words) else format_words_for_telegram(grouped_words, int(choice))
                selected = int(choice)
            else:
                reply = "⚠️ <i>Invalid selection.</i>"
                selected = None

            edit_telegram_message(
                chat_id, message_id, reply,
                reply_markup=build_refresh_keyboard(selected=selected, miniapp_url=miniapp_url),
            )
            return jsonify({"ok": True})

        return jsonify({"ok": True})

    # 2. Text messages
    message = update.get("message") or update.get("edited_message")
    if not message:
        return jsonify({"ok": True})

    chat_id = message["chat"]["id"]
    text = (message.get("text") or "").strip()

    if text in ("/start", "/help"):
        send_telegram_message(
            chat_id, format_welcome(),
            reply_markup=build_refresh_keyboard(miniapp_url=miniapp_url),
        )
    elif text == "/words":
        grouped_words, error = get_grouped_words(3, 8)
        reply = error if (error and not grouped_words) else format_words_for_telegram(grouped_words)
        send_telegram_message(
            chat_id, reply,
            reply_markup=build_refresh_keyboard(selected="all", miniapp_url=miniapp_url),
        )
    elif text == "/status":
        send_telegram_message(
            chat_id, format_status(),
            reply_markup=build_refresh_keyboard(miniapp_url=miniapp_url),
        )
    elif text.isdigit() and 3 <= int(text) <= 8:
        target_len = int(text)
        grouped_words, error = get_grouped_words(3, 8)
        reply = error if (error and not grouped_words) else format_words_for_telegram(grouped_words, target_len)
        send_telegram_message(
            chat_id, reply,
            reply_markup=build_refresh_keyboard(selected=target_len, miniapp_url=miniapp_url),
        )
    else:
        send_telegram_message(
            chat_id,
            "╭──────────────────────────╮\n"
            "│  ❓  <b>UNKNOWN COMMAND</b>       │\n"
            "╰──────────────────────────╯\n\n"
            "Tap a <b>Length</b> button below, send a number "
            "<code>3</code>–<code>8</code>, or use <code>/words</code>.",
            reply_markup=build_refresh_keyboard(miniapp_url=miniapp_url),
        )
    return jsonify({"ok": True})


if __name__ == "__main__":
    app.run(debug=True, port=5000)
