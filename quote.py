import google.generativeai as genai
import os
import json
import re
import time
import random
import unicodedata
from datetime import date
from pathlib import Path

BASE_DIR = Path(__file__).parent
HISTORY_FILE = BASE_DIR / "quote_history.json"
AUTHORS_FILE = BASE_DIR / "authors.json"

MAX_HISTORY = 60        # 履歴として保持する件数
EXCLUDE_DAYS = 30       # 直近この件数の著者は選ばない
MAX_ATTEMPTS = 3        # Gemini呼び出しのリトライ回数
MAX_LENGTH = 300        # Blueskyの文字数上限


def load_history():
    if HISTORY_FILE.exists():
        with open(HISTORY_FILE, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    return []


def save_history(history):
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=2)


def load_authors():
    with open(AUTHORS_FILE, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def pick_author(authors, history):
    """直近の著者を除き、曜日ローテーションで女性・東洋人を確保しつつ1人選ぶ"""
    recent = {h["author"] for h in history[-EXCLUDE_DAYS:] if "author" in h}
    pool = [a for a in authors if a["name_en"] not in recent]
    if not pool:
        pool = authors

    # 5日に1回は女性、5日に1回は東洋人（日付で決まるので履歴件数に依存しない）
    slot = date.today().toordinal() % 5
    if slot == 0:
        sub = [a for a in pool if a["gender"] == "f"]
    elif slot == 2:
        sub = [a for a in pool if a["region"] == "east"]
    else:
        sub = pool
    return random.choice(sub or pool)


def make_hashtag(name_en):
    ascii_name = unicodedata.normalize("NFKD", name_en).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Za-z0-9]", "", ascii_name)


def format_post(author, en, ja):
    return (
        f'"{en}"\n\n'
        f'- {author["name_en"]}\n\n'
        f'「{ja}」\n\n'
        f'- {author["name_ja"]}\n\n'
        f'#quoteoftheday #{make_hashtag(author["name_en"])}'
    )


def ask_gemini(model, author, avoid_quotes):
    avoid = ""
    if avoid_quotes:
        avoid = "\n・次の名言は使用済みなので避ける:\n" + "\n".join(f"  - {q}" for q in avoid_quotes)

    prompt = f"""
{author["name_en"]}（{author["name_ja"]}）の名言を1つ選び、次のJSON形式のみで出力してください。

{{"en": "英語の名言", "ja": "日本語訳"}}

条件：
・必ず{author["name_en"]}本人の言葉として広く知られているものを選ぶ（出典に確信が持てないものは選ばない）
・英語は有名な原文のまま、短め（25語以内）で印象的なもの
・人生、仕事、習慣、挑戦、継続、リーダーシップに関わる、直感的に伝わる言葉を優先
・日本語訳は自然で読みやすく、60文字以内
・引用符や著者名はJSONの値に含めない
・解説は不要{avoid}
"""
    response = model.generate_content(
        prompt,
        generation_config={"response_mime_type": "application/json"},
    )
    data = json.loads(response.text)
    en = data["en"].strip().strip('"')
    ja = data["ja"].strip().strip("「」")
    if not en or not ja:
        raise ValueError("empty quote")
    return en, ja


def generate_quote():
    genai.configure(api_key=os.getenv("GEMINI_API_KEY"))
    model = genai.GenerativeModel("gemini-2.5-flash-lite")

    authors = load_authors()
    history = load_history()
    author = pick_author(authors, history)
    print(f"🎯 今日の偉人: {author['name_en']}")

    # この著者の過去の名言（同じ人が再登場した場合に別の言葉を選ばせる）
    avoid_quotes = [h["text"] for h in history if h.get("author") == author["name_en"] and h.get("text")]

    post = None
    en = ja = ""
    for attempt in range(MAX_ATTEMPTS):
        try:
            en, ja = ask_gemini(model, author, avoid_quotes)
            candidate = format_post(author, en, ja)
            if len(candidate) > MAX_LENGTH:
                print(f"⚠️ {len(candidate)}文字で長すぎるため再生成します（{attempt + 1}/{MAX_ATTEMPTS}）")
            else:
                post = candidate
                break
        except Exception as e:
            print(f"⚠️ 生成に失敗しました（{attempt + 1}/{MAX_ATTEMPTS}）: {e}")
        if attempt < MAX_ATTEMPTS - 1:
            time.sleep(10)

    if post is None:
        raise RuntimeError("名言の生成に失敗しました")

    history.append({"author": author["name_en"], "text": en})
    save_history(history[-MAX_HISTORY:])

    print(f"✅ 名言を生成しました（著者: {author['name_en']}）")
    print(f"---\n{post}\n---")
    return post
