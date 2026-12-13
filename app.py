import os
import re
import time
import requests
from bs4 import BeautifulSoup
from flask import Flask, render_template, request, jsonify

app = Flask(__name__)

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
TELEGRAM_API = f"https://api.telegram.org/bot{BOT_TOKEN}"

LENGTH_BUTTONS = [3, 4, 5, 6, 7, 8]

PROXY_SERVICES = [
    "https://api.allorigins.win/raw?url=",
    "https://corsproxy.io/?",
    "https://cors-anywhere.herokuapp.com/",
    "https://proxy.cors.sh/",
    "https://yacdn.org/proxy/",
]

TARGET_URLS = [
    "https://shoptips24.com/binance-word-of-the-day-answer-today/",
    "https://miningcombo.com/binance-word-of-the-day/",
    "https://incomopedia.com/binance-word-of-the-day-answers-today/",
]


def fetch_url(url):
    """Fetch URL using direct request first, then fallback proxies."""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/125.0.0.0 Safari/537.36"
        )
    }

    try:
        response = requests.get(url, headers=headers, timeout=8)
        if response.status_code == 200:
            return response.text
    except Exception:
        pass

    for proxy in PROXY_SERVICES:
        try:
            proxy_url = proxy + requests.utils.quote(url, safe="")
            response = requests.get(proxy_url, headers=headers, timeout=8)
            if response.status_code == 200:
                return response.text
        except Exception as e:
            print(f"Proxy {proxy} failed: {str(e)}")
            time.sleep(0.5)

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

    for tag in soup.find_all(["li", "p", "b", "strong"]):
        text = tag.get_text().strip()
        if validate_word(text, min_length, max_length):
            words.add(text)

    return list(words)


def group_words_by_length(words):
    grouped = {}
    for word in words:
        length = len(word)
        grouped.setdefault(length, []).append(word)

    for length in grouped:
        grouped[length].sort()

    return dict(sorted(grouped.items()))


def get_grouped_words(min_length=3, max_length=8):
    errors = []
    all_words = []

    for url in TARGET_URLS:
        try:
            html = fetch_url(url)
            if html:
                all_words.extend(extract_words(html, min_length, max_length))
            else:
                errors.append(f"Failed to fetch {url}")
        except Exception as e:
            errors.append(f"Error for {url}: {str(e)}")

    unique_words = list(set(all_words))
    grouped_words = group_words_by_length(unique_words)
    error_msg = " | ".join(errors) if (errors and not grouped_words) else None
    return grouped_words, error_msg


def format_words_for_telegram(grouped_words, filter_len=None):
    if not grouped_words:
        return "⚠️ စကားလုံးများ မတွေ့ရှိပါ သို့မဟုတ် ယာယီ ရယူ၍ မရနိုင်ပါ။"

    if filter_len is not None and filter_len not in grouped_words:
        return f"🔍 *{filter_len} Letters* အတွက် စကားလုံး မတွေ့ရှိသေးပါ။"

    lengths = (
        [filter_len]
        if (filter_len is not None and filter_len in grouped_words)
        else sorted(grouped_words.keys())
    )

    lines = [
        "✨ *BINANCE WORD OF THE DAY*",
        "━━━━━━━━━━━━━━━━━━━━",
    ]

    for length in lengths:
        words = grouped_words[length]
        words_formatted = "  •  ".join(f"`{w}`" for w in words)
        lines.append(f"🔤 *{length} Letters* ({len(words)} words)")
        lines.append(f"└ {words_formatted}\n")

    lines.append("💡 _အောက်ပါ Button များ သို့မဟုတ် `3`–`8` ဂဏန်းနှိပ်ရွေးပါ_")
    return "\n".join(lines).strip()


def build_length_keyboard():
    """Create inline buttons for lengths 3 to 8 plus All (3-8)."""
    return {
        "inline_keyboard": [
            [
                {"text": f"{n} Letters", "callback_data": f"len:{n}"}
                for n in LENGTH_BUTTONS[:3]
            ],
            [
                {"text": f"{n} Letters", "callback_data": f"len:{n}"}
                for n in LENGTH_BUTTONS[3:]
            ],
            [
                {"text": "All (3-8)", "callback_data": "len:all"},
            ],
        ]
    }


def answer_callback_query(callback_query_id, text=None):
    """Acknowledge inline button press."""
    if not BOT_TOKEN or not callback_query_id:
        return
    payload = {"callback_query_id": callback_query_id}
    if text:
        payload["text"] = text
    try:
        requests.post(
            f"{TELEGRAM_API}/answerCallbackQuery",
            json=payload,
            timeout=10,
        )
    except Exception as e:
        print(f"answerCallbackQuery error: {str(e)}")


def send_telegram_message(chat_id, text, reply_markup=None):
    if not BOT_TOKEN:
        return
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "Markdown",
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup

    try:
        requests.post(
            f"{TELEGRAM_API}/sendMessage",
            json=payload,
            timeout=10,
        )
    except Exception as e:
        print(f"sendMessage error: {str(e)}")


@app.route("/")
def index():
    grouped_words, error = get_grouped_words(3, 8)
    return render_template("index.html", grouped_words=grouped_words, error=error)


@app.route("/webhook", methods=["GET","POST"])
def telegram_webhook():
    update = request.get_json(silent=True) or {}

    # 1. Handle inline keyboard button taps
    callback_query = update.get("callback_query")
    if callback_query:
        query_id = callback_query.get("id")
        data = callback_query.get("data", "")
        msg = callback_query.get("message") or {}
        chat = msg.get("chat") or {}
        chat_id = chat.get("id")

        answer_callback_query(query_id)

        if chat_id and data.startswith("len:"):
            choice = data.split(":", 1)[1]
            grouped_words, error = get_grouped_words(3, 8)

            if error:
                reply = error
            elif choice == "all":
                reply = format_words_for_telegram(grouped_words)
            elif choice.isdigit():
                reply = format_words_for_telegram(grouped_words, int(choice))
            else:
                reply = "ရွေးချယ်မှု မမှန်ကန်ပါ။"

            send_telegram_message(chat_id, reply, reply_markup=build_length_keyboard())

        return jsonify({"ok": True})

    # 2. Handle incoming text messages
    message = update.get("message") or update.get("edited_message")
    if not message:
        return jsonify({"ok": True})

    chat_id = message["chat"]["id"]
    text = (message.get("text") or "").strip()
    keyboard = build_length_keyboard()

    if text in ("/start", "/help"):
        send_telegram_message(
            chat_id,
            "မင်္ဂလာပါ! အောက်ပါ Button မှ အရှည်ရွေးပါ၊ `/words` ပို့ပါ၊ သို့မဟုတ် `3`–`8` ဂဏန်းပို့ပါ။",
            reply_markup=keyboard,
        )
    elif text == "/words":
        grouped_words, error = get_grouped_words(3, 8)
        reply = error if error else format_words_for_telegram(grouped_words)
        send_telegram_message(chat_id, reply, reply_markup=keyboard)
    elif text.isdigit():
        target_len = int(text)
        grouped_words, error = get_grouped_words(3, 8)
        reply = error if error else format_words_for_telegram(grouped_words, target_len)
        send_telegram_message(chat_id, reply, reply_markup=keyboard)
    else:
        send_telegram_message(
            chat_id,
            "Button နှိပ်ပါ၊ `/words` ပို့ပါ၊ သို့မဟုတ် `3` မှ `8` အတွင်း ဂဏန်းတစ်ခု ပို့ပါ။",
            reply_markup=keyboard,
        )

    return jsonify({"ok": True})


if __name__ == "__main__":
    app.run(debug=True)
