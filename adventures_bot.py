"""Telegram-бот The Adventures. Запуск: python3 adventures_bot.py
Требуется Python 3.9+. При первом запуске введите токен от @BotFather
и @имя канала либо числовой ID. Дайте боту право публикации.
Для фонового запуска задайте BOT_TOKEN и CHANNEL_ID в окружении.
POST_TIME задаёт время по Москве (по умолчанию 10:00 по средам).
Оставьте процесс запущенным. --preview показывает пример без отправки.
"""
import argparse
import getpass
import json
import os
import random
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

BASE = "https://nirvannathebandthe.show/extras/webseries/the-adventures/"
SLUGS = ("01-Peanuts", "02-Hobbies", "03-Update-Day", "04-Autumn-Leaves",
         "05-Turner-Classic-Movies-1", "06-Turner-Classic-Movies-2",
         "Just-Jay", "Just-Matt", "Just-Moustache")


def payload(channel, slug):
    title = slug.lstrip("0123456789-").replace("-", " ")
    return {"chat_id": channel, "text": f"Nirvanna the Band the Show\nThe Adventures · {title}",
            "reply_markup": {"inline_keyboard": [[{"text": "▶ Смотреть серию",
                                                   "url": BASE + slug + "/"}]]}}


def reserve(db, channel, day):
    with db:
        db.execute("BEGIN IMMEDIATE")
        recent = db.execute("SELECT slug FROM posts WHERE channel=? ORDER BY day DESC",
                            (channel,)).fetchall()
        if db.execute("SELECT 1 FROM posts WHERE channel=? AND day=?", (channel, day)).fetchone():
            return None
        used = {row[0] for row in recent[:len(recent) % len(SLUGS)]}
        if recent:
            used.add(recent[0][0])
        slug = random.choice([s for s in SLUGS if s not in used])
        db.execute("INSERT INTO posts VALUES (?,?,?)", (channel, day, slug))
        return slug


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    if args.preview:
        print(json.dumps(payload("@channel", random.choice(SLUGS)), ensure_ascii=False, indent=2))
        return
    token = os.getenv("BOT_TOKEN") or getpass.getpass("Токен от @BotFather: ")
    channel = os.getenv("CHANNEL_ID") or input("@имя или ID канала: ").strip()
    target = datetime.strptime(os.getenv("POST_TIME", "10:00"), "%H:%M").time()
    db = sqlite3.connect(Path(__file__).with_suffix(".sqlite3"))
    db.execute("CREATE TABLE IF NOT EXISTS posts(channel TEXT, day TEXT, slug TEXT, PRIMARY KEY(channel,day))")
    print(f"Канал {channel}, по средам в {target:%H:%M} МСК. После этого времени первый пост выйдет сразу.", flush=True)
    while True:
        now = datetime.now(ZoneInfo("Europe/Moscow"))
        day = now.date().isoformat()
        slug = reserve(db, channel, day) if now.weekday() == 2 and now.time() >= target else None
        if slug:
            req = Request(f"https://api.telegram.org/bot{token}/sendMessage",
                          data=json.dumps(payload(channel, slug)).encode(),
                          headers={"Content-Type": "application/json"})
            try:
                with urlopen(req, timeout=30) as response:
                    print("Опубликовано:", slug, json.load(response)["result"]["message_id"], flush=True)
            except HTTPError as exc:
                if 400 <= exc.code < 500:
                    with db:
                        db.execute("DELETE FROM posts WHERE channel=? AND day=?", (channel, day))
                    if exc.code == 429:
                        delay = json.load(exc).get("parameters", {}).get("retry_after", 60)
                        time.sleep(delay)
                        continue
                    raise SystemExit(f"Telegram отклонил запрос ({exc.code}). Проверьте токен, канал и права.")
                print("Доставка не подтверждена. Проверьте канал. Следующая отправка в следующую среду.", flush=True)
            except (URLError, OSError, ValueError):
                print("Ответ не получен. Проверьте канал. Следующая отправка в следующую среду.", flush=True)
        if args.once:
            return
        time.sleep(15)


if __name__ == "__main__":
    main()
