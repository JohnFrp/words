import os
import re
import time
import threading
import requests
from bs4 import BeautifulSoup
from flask import Flask, render_template, request, jsonify

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATE_DIR = os.path.join(BASE_DIR, "templates")

app = Flask(__name__, template_folder=TEMPLATE_DIR)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()
TELEGRAM_API = f"https://api.telegram.org/bot{BOT_TOKEN}"

LENGTH_BUTTONS = [3, 4, 5, 6, 7, 8]

# Only proxies that actually work as of 2025-2026.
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

# --- Simple in-process cache (60s TTL) so Vercel invocations are fast ---
_cache_lock = threading.Lock()
_cache = {"data": None, "error": None, "ts": 0}
CACHE_TTL = 60


def fetch_url(url):
    """Fetch URL directly, then fall back to proxies. Fail fast."""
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

    # Look at list items, paragraphs, bold/strong, table cells, code blocks.
    for tag in soup.find_all(["li", "p", "b", "strong", "td", "code"]):
        # Split on whitespace so "ANSWER: HELLO" yields "HELLO".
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

    errors = []
    all_words = []
    for url in TARGET_URLS:
        try:
            html = fetch_url(url)
            if html:
                all_words.extend(extract_words(html, min_length, max_length))
            else:
                errors.append(f"fetch failed: {url}")
        except Exception as e:
            errors.append(f"error {url}: {e}")

    unique_words = list(set(all_words))
    grouped = group_words_by_length(unique_words)
    error_msg = " | ".join(errors) if (errors and not grouped) else None

    with _cache_lock:
        _cache["data"] = grouped
        _cache["error"] = error_msg
        _cache["ts"] = now

    return grouped, error_msg


def esc(text):
    """Escape HTML for Telegram parse_mode=HTML."""
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def format_words_for_telegram(grouped_words, filter_len=None):
    if not grouped_words:
        return "⚠️ စကားလုံးများ မတွေ့ရှိပါ သို့မဟုတ် ယာယီ ရယူ၍ မရနိုင်ပါ။"

    if filter_len is not None and filter_len not in grouped_words:
        return f"🔍 <b>{filter_len} Letters</b> အတွက် စကားလုံး မတွေ့ရှိသေးပါ။"

    lengths = (
        [filter_len]
        if (filter_len is not None and filter_len in grouped_words)
        else sorted(grouped_words.keys())
    )

    lines = ["✨ <b>BINANCE WORD OF THE DAY</b>", "━━━━━━━━━━━━━━━━━━━━"]

    for length in lengths:
        words = grouped_words[length]
        words_formatted = "  •  ".join(f"<code>{esc(w)}</code>" for w in words)
        lines.append(f"🔤 <b>{length} Letters</b> ({len(words)} words)")
        lines.append(f"└ {words_formatted}\n")

    lines.append("💡 <i>အောက်ပါ Button များ သို့မဟုတ် 3–8 ဂဏန်းနှိပ်ရွေးပါ</i>")
    return "\n".join(lines).strip()


def build_length_keyboard():
    return {
        "inline_keyboard": [
            [{"text": f"{n} Letters", "callback_data": f"len:{n}"} for n in LENGTH_BUTTONS[:3]],
            [{"text": f"{n} Letters", "callback_data": f"len:{n}"} for n in LENGTH_BUTTONS[3:]],
            [{"text": "All (3-8)", "callback_data": "len:all"}],
        ]
    }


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
            # Fallback: try plain text so the user at least sees something.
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
    })


@app.route("/webhook", methods=["GET", "POST"])
def telegram_webhook():
    # Optional secret header check (set WEBHOOK_SECRET + pass via setWebhook secret_token)
    if WEBHOOK_SECRET:
        if request.headers.get("X-Telegram-Bot-Api-Secret-Token") != WEBHOOK_SECRET:
            print("Webhook rejected: bad secret")
            return jsonify({"ok": False}), 403

    update = request.get_json(silent=True) or {}
    print("Update received:", str(update)[:300])

    # 1. Inline keyboard taps
    callback_query = update.get("callback_query")
    if callback_query:
        query_id = callback_query.get("id")
        data = callback_query.get("data", "")
        msg = callback_query.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")

        answer_callback_query(query_id)

        if chat_id and data.startswith("len:"):
            choice = data.split(":", 1)[1]
            grouped_words, error = get_grouped_words(3, 8)

            if choice == "all":
                reply = error if error and not grouped_words else format_words_for_telegram(grouped_words)
            elif choice.isdigit():
                reply = error if error and not grouped_words else format_words_for_telegram(grouped_words, int(choice))
            else:
                reply = "ရွေးချယ်မှု မမှန်ကန်ပါ။"

            send_telegram_message(chat_id, reply, reply_markup=build_length_keyboard())

        return jsonify({"ok": True})

    # 2. Text messages
    message = update.get("message") or update.get("edited_message")
    if not message:
        return jsonify({"ok": True})

    chat_id = message["chat"]["id"]
    text = (message.get("text") or "").strip()
    keyboard = build_length_keyboard()

    if text in ("/start", "/help"):
        send_telegram_message(
            chat_id,
            "မင်္ဂလာပါ! အောက်ပါ Button မှ အရှည်ရွေးပါ၊ /words ပို့ပါ၊ သို့မဟုတ် 3–8 ဂဏန်းပို့ပါ။",
            reply_markup=keyboard,
        )
    elif text == "/words":
        grouped_words, error = get_grouped_words(3, 8)
        reply = error if (error and not grouped_words) else format_words_for_telegram(grouped_words)
        send_telegram_message(chat_id, reply, reply_markup=keyboard)
    elif text == "/status":
        send_telegram_message(
            chat_id,
            f"<b>Status</b>\nToken set: {bool(BOT_TOKEN)}\nCache keys: {list((_cache['data'] or {}).keys())}",
            reply_markup=keyboard,
        )
    elif text.isdigit():
        target_len = int(text)
        grouped_words, error = get_grouped_words(3, 8)
        reply = error if (error and not grouped_words) else format_words_for_telegram(grouped_words, target_len)
        send_telegram_message(chat_id, reply, reply_markup=keyboard)
    else:
        send_telegram_message(
            chat_id,
            "Button နှိပ်ပါ၊ /words ပို့ပါ၊ သို့မဟုတ် 3 မှ 8 အတွင်း ဂဏန်းတစ်ခု ပို့ပါ။",
            reply_markup=keyboard,
        )

    return jsonify({"ok": True})


if __name__ == "__main__":
    app.run(debug=True, port=5000)
