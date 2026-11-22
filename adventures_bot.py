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
import subprocess
import tempfile
import time
from html.parser import HTMLParser
from urllib.parse import urljoin
from uuid import uuid4
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

BASE = "https://nirvannathebandthe.show/extras/webseries/the-adventures/"
SLUGS = ("01-Peanuts", "02-Hobbies", "03-Update-Day", "04-Autumn-Leaves",
         "05-Turner-Classic-Movies-1", "06-Turner-Classic-Movies-2",
         "Just-Jay", "Just-Matt", "Just-Moustache")


class VideoSources(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_video = False
        self.urls = []

    def handle_starttag(self, tag, attrs):
        if tag == "video":
            self.in_video = True
        src = dict(attrs).get("src")
        if self.in_video and tag in ("video", "source") and src:
            self.urls.append(src)

    def handle_endtag(self, tag):
        if tag == "video":
            self.in_video = False


def prepare_video(slug, directory):
    page = BASE + slug + "/"
    with urlopen(page, timeout=60) as response:
        parser = VideoSources()
        parser.feed(response.read().decode("utf-8"))
    source = directory / "source"
    for src in parser.urls:
        result = subprocess.run(["curl", "--fail", "--silent", "--show-error",
                                 "--location", "--retry", "3", "--max-time", "600",
                                 "--referer", page, "--output", str(source), urljoin(page, src)])
        if result.returncode == 0:
            break
    else:
        raise ValueError("Не удалось скачать видео: " + slug)
    probe = subprocess.check_output(["ffprobe", "-v", "error", "-show_format",
                                     "-show_streams", "-of", "json", str(source)])
    media = json.loads(probe)
    size_limit = 49_000_000
    codecs = {s.get("codec_name") for s in media["streams"]}
    if ("mp4" in media["format"]["format_name"] and "h264" in codecs
            and source.stat().st_size <= size_limit):
        return source
    duration = float(media["format"]["duration"])
    rate = min(2400000, int(size_limit * 7 / duration) - 96000)
    output = directory / "episode.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(source), "-map", "0:v:0",
                    "-map", "0:a:0?", "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-b:v", str(rate),
                    "-maxrate", str(rate), "-bufsize", str(2 * rate), "-c:a", "aac",
                    "-b:a", "96k", "-movflags", "+faststart", str(output)], check=True)
    if output.stat().st_size > size_limit:
        raise ValueError("Видео превышает лимит загрузки")
    return output


def video_request(token, channel, video):
    boundary = uuid4().hex
    fields = []
    for key, value in (("chat_id", channel), ("supports_streaming", "true")):
        fields.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
    fields.append(f'--{boundary}\r\nContent-Disposition: form-data; name="video"; filename="episode.mp4"\r\nContent-Type: video/mp4\r\n\r\n'.encode())
    fields.extend([video.read_bytes(), f"\r\n--{boundary}--\r\n".encode()])
    return Request(f"https://api.telegram.org/bot{token}/sendVideo", data=b"".join(fields),
                   headers={"Content-Type": "multipart/form-data; boundary=" + boundary})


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


def notify(token, message):
    recipient = os.getenv("NOTIFY_CHAT_ID", "").strip()
    if not recipient.isascii() or not recipient.isdecimal() or int(recipient) <= 0:
        print("Для личных уведомлений задайте NOTIFY_CHAT_ID.", flush=True)
        return
    request = Request(f"https://api.telegram.org/bot{token}/sendMessage",
                      data=json.dumps({"chat_id": recipient, "text": message}).encode(),
                      headers={"Content-Type": "application/json"})
    try:
        with urlopen(request, timeout=30) as response:
            if not json.load(response).get("ok"):
                raise ValueError()
    except (OSError, ValueError):
        print("::warning::Не удалось доставить личное уведомление. Проверьте NOTIFY_CHAT_ID и /start.", flush=True)


def record(db, channel, day, slug, outcome):
    with db:
        db.execute("INSERT INTO deliveries VALUES (?, ?, ?, ?)", (channel, day, slug, outcome))


def statistics(db, channel):
    rows = db.execute("SELECT day, slug, outcome FROM deliveries WHERE channel=? ORDER BY rowid DESC",
                      (channel,)).fetchall()
    sent = [row for row in rows if row[2] == "sent"]
    failed = sum(row[2] == "failed" for row in rows)
    unknown = sum(row[2] == "unknown" for row in rows)
    lines = ["📊 Статистика отправлений", f"✅ Опубликовано: {len(sent)}",
             f"❌ Не удалось: {failed}", f"⚠️ Без подтверждения: {unknown}"]
    if sent:
        day, slug, _ = sent[0]
        title = slug.lstrip("0123456789-").replace("-", " ")
        lines.append(f"Последний выпуск: {title} ({day})")
    return "\n".join(lines)


def telegram(token, method, fields):
    req = Request(f"https://api.telegram.org/bot{token}/{method}",
                  data=json.dumps(fields).encode(), headers={"Content-Type": "application/json"})
    with urlopen(req, timeout=30) as response:
        return json.load(response)["result"]


def check_commands(db, channel, token):
    owner = os.environ["NOTIFY_CHAT_ID"].strip()
    if not owner.isdecimal() or int(owner) <= 0:
        raise SystemExit("Укажите числовой NOTIFY_CHAT_ID")
    print("Telegram bot:", telegram(token, "getMe", {})["username"])
    print("Проверка входящих команд")
    params = {"allowed_updates": ["message"], "timeout": 0}
    while True:
        updates = telegram(token, "getUpdates", params)
        if not updates:
            return
        for update in updates:
            msg = update.get("message", {})
            chat = msg.get("chat", {})
            if msg.get("text") == "/start":
                print("Получен /start. Личный чат владельца:", str(chat.get("id")) == owner)
            words = msg.get("text", "").split()
            if (chat.get("type") == "private" and str(chat.get("id")) == owner
                    and words and words[0].split("@")[0] == "/start"):
                telegram(token, "sendMessage", {"chat_id": owner, "text": statistics(db, channel)})
            params["offset"] = update["update_id"] + 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--commands", action="store_true")
    args = parser.parse_args()
    if args.preview:
        print("Видео без подписи:", random.choice(SLUGS))
        return
    token = os.getenv("BOT_TOKEN") or getpass.getpass("Токен от @BotFather: ")
    channel = os.getenv("CHANNEL_ID") or input("@имя или ID канала: ").strip()
    target = datetime.strptime(os.getenv("POST_TIME", "10:00"), "%H:%M").time()
    db = sqlite3.connect(Path(__file__).with_suffix(".sqlite3"))
    db.execute("CREATE TABLE IF NOT EXISTS posts(channel TEXT, day TEXT, slug TEXT, PRIMARY KEY(channel,day))")
    db.execute("CREATE TABLE IF NOT EXISTS deliveries(channel TEXT, day TEXT, slug TEXT, outcome TEXT)")
    if args.commands:
        check_commands(db, channel, token)
        return
    print(f"Канал {channel}, по средам в {target:%H:%M} МСК. После этого времени первый пост выйдет сразу.", flush=True)
    while True:
        now = datetime.now(ZoneInfo("Europe/Moscow"))
        day = now.date().isoformat()
        slug = reserve(db, channel, day) if now.weekday() == 2 and now.time() >= target else None
        if slug:
            title = slug.lstrip("0123456789-").replace("-", " ")
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    req = video_request(token, channel, prepare_video(slug, Path(tmp)))
            except Exception:
                record(db, channel, day, slug, "failed")
                notify(token, f"❌ {title}: видео не загружено. Не удалось подготовить файл.")
                with db:
                    db.execute("DELETE FROM posts WHERE channel=? AND day=?", (channel, day))
                raise
            try:
                with urlopen(req, timeout=300) as response:
                    print("Опубликовано:", slug, json.load(response)["result"]["message_id"], flush=True)
            except HTTPError as exc:
                if 400 <= exc.code < 500:
                    with db:
                        db.execute("DELETE FROM posts WHERE channel=? AND day=?", (channel, day))
                    if exc.code == 429:
                        delay = json.load(exc).get("parameters", {}).get("retry_after", 60)
                        time.sleep(delay)
                        continue
                    record(db, channel, day, slug, "failed")
                    notify(token, f"❌ {title}: видео не загружено. Telegram отклонил отправку (код {exc.code}).")
                    raise SystemExit(f"Telegram отклонил запрос ({exc.code}). Проверьте токен, канал и права.")
                record(db, channel, day, slug, "unknown")
                notify(token, f"⚠️ {title}: Telegram не подтвердил загрузку. Проверь канал.")
                raise SystemExit("Доставка видео не подтверждена") from None
            except (URLError, OSError, ValueError, KeyError, TypeError):
                record(db, channel, day, slug, "unknown")
                notify(token, f"⚠️ {title}: ответ Telegram не получен. Проверь канал.")
                raise SystemExit("Ответ Telegram не получен") from None
            else:
                record(db, channel, day, slug, "sent")
                notify(token, f"✅ {title}: видео загружено в канал.")
        if args.once:
            return
        time.sleep(15)


if __name__ == "__main__":
    main()
