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
import shutil
import os
import random
import sqlite3
import subprocess
import tempfile
import time
from urllib.parse import quote
from uuid import uuid4
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

MOSCOW = ZoneInfo("Europe/Moscow")
PREPARE_WINDOW = timedelta(minutes=30)

BASE = "https://nirvannathebandthe.show/extras/webseries/the-adventures/"
SLUGS = ("01-Peanuts", "02-Hobbies", "03-Update-Day", "04-Autumn-Leaves",
         "05-Turner-Classic-Movies-1", "06-Turner-Classic-Movies-2",
         "Just-Jay", "Just-Matt", "Just-Moustache")


ARCHIVE = "https://archive.org/download/NTBTS_Webseries_Extras/The%20Adventures/"
VIDEO_FILES = dict(zip(SLUGS, (
    "01 Peanuts (Complete).mp4", "02 Hobbies.mp4", "03 Update Day.mp4",
    "04 Autumn Leaves.mp4", "FLVs/tcm.mp4", "06 Turner Classic Movies 2.mp4",
    "07 Just Jay.mp4", "08 Just Matt.mp4", "09 Just Moustache.mp4",
)))


WEB_FILES = {
    "The Beginning": "NTBTS E01 the beginning.mp4",
    "The Buzz": "NTBTS E02 the buzz.mp4",
    "The Break In": "NTBTS E03 the break in.mp4",
    "The Basement": "NTBTS E04 the basement.mp4",
    "The Banned": "NTBTS E05 the banned.mp4",
    "The B-Day": "NTBTS E06 the bday.mp4",
    "The Battle of the Bands": "NTBTS E07 the battle of the bands.mp4",
    "The Burn": "NTBTS E08 the burn.mp4",
    "The Band": "NTBTS E09 the band.mp4",
    "The Rivoli": "NTBTS E10 the rivoli.mp4",
    "The Buena Vista Social Club": "NTBTS E11 the buena vista social club (bonus episode).mp4",
}
WEB_ARCHIVE = "https://archive.org/download/FFTGTG_Web_DVD/"


def draw_pool():
    return tuple(WEB_FILES) if random.randrange(100) < 5 else SLUGS


def prepare_video(slug, directory):
    url = (WEB_ARCHIVE + quote(WEB_FILES[slug]) if slug in WEB_FILES
           else ARCHIVE + quote(VIDEO_FILES[slug]))
    source = directory / "source"
    subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location",
                    "--retry", "3", "--max-time", "600", "--output", str(source),
                    url], check=True)
    probe = subprocess.check_output(["ffprobe", "-v", "error", "-show_format",
                                     "-show_streams", "-of", "json", str(source)])
    media = json.loads(probe)
    size_limit = 49_000_000
    video_codecs = [s.get("codec_name") for s in media["streams"] if s.get("codec_type") == "video"]
    if ("mp4" in media["format"]["format_name"] and video_codecs[:1] == ["h264"]
            and source.stat().st_size <= size_limit):
        return source
    duration = float(media["format"]["duration"])
    rate = min(2400000, int(size_limit * 7 / duration) - 96000)
    output = directory / "episode.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-threads", "1", "-filter_threads", "1",
                    "-i", str(source), "-map", "0:v:0",
                    "-map", "0:a:0?", "-vf", "scale='min(iw,1280)':'min(ih,720)':force_original_aspect_ratio=decrease:force_divisible_by=2",
                    "-c:v", "libx264", "-threads", "1", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-b:v", str(rate),
                    "-maxrate", str(rate), "-bufsize", str(2 * rate), "-c:a", "aac",
                    "-b:a", "96k", "-movflags", "+faststart", str(output)], check=True)
    if output.stat().st_size > size_limit:
        raise ValueError("Видео превышает лимит загрузки")
    return output


def prepare_video_with_retries(slug, directory, attempts=3, base_delay=15):
    """Prepare video with retries for transient download or encoding errors."""
    for attempt in range(1, attempts + 1):
        attempt_dir = directory / f"attempt-{attempt}"
        attempt_dir.mkdir(parents=True, exist_ok=True)
        try:
            return prepare_video(slug, attempt_dir)
        except Exception as exc:
            if attempt == attempts:
                raise
            shutil.rmtree(attempt_dir)
            delay = base_delay * attempt
            print(f"Попытка {attempt}/{attempts} подготовки {slug} не удалась ({exc}); повтор через {delay} с.", flush=True)
            time.sleep(delay)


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
        pool = draw_pool()
        history = [slug for (slug,) in recent if slug in pool]
        used = set(history[:len(history) % len(pool)])
        if history:
            used.add(history[0])
        slug = random.choice([s for s in pool if s not in used])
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
    try:
        telegram(token, "getChat", {"chat_id": channel})
    except HTTPError as exc:
        reason = json.load(exc).get("description", "Telegram error")
        print("::warning::Канал недоступен:", reason)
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
        print("Видео без подписи:", random.choice(draw_pool()))
        return
    token = os.getenv("BOT_TOKEN") or getpass.getpass("Токен от @BotFather: ")
    channel = os.getenv("CHANNEL_ID") or input("@имя или ID канала: ").strip()
    target = datetime.strptime(os.getenv("POST_TIME", "10:00"), "%H:%M").time()
    db = sqlite3.connect(os.getenv("BOT_DB_PATH") or Path(__file__).with_suffix(".sqlite3"), timeout=15)
    db.execute("CREATE TABLE IF NOT EXISTS posts(channel TEXT, day TEXT, slug TEXT, PRIMARY KEY(channel,day))")
    db.execute("CREATE TABLE IF NOT EXISTS deliveries(channel TEXT, day TEXT, slug TEXT, outcome TEXT)")
    if args.commands:
        check_commands(db, channel, token)
        return
    print(f"Канал {channel}, по средам в {target:%H:%M} МСК. После этого времени первый пост выйдет сразу.", flush=True)
    while True:
        now = datetime.now(MOSCOW)
        day = now.date().isoformat()
        target_dt = datetime.combine(now.date(), target, tzinfo=MOSCOW)
        due_to_prepare = now.weekday() == 2 and now >= target_dt - PREPARE_WINDOW
        slug = reserve(db, channel, day) if due_to_prepare else None
        if slug:
            title = slug.lstrip("0123456789-").replace("-", " ")
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    video_path = prepare_video_with_retries(slug, Path(tmp))
                    wait_seconds = (target_dt - datetime.now(MOSCOW)).total_seconds()
                    if wait_seconds > 0:
                        print(f"Видео {slug} готово, жду {wait_seconds:.0f} с до {target:%H:%M} МСК.", flush=True)
                        time.sleep(wait_seconds)
                    req = video_request(token, channel, video_path)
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
                    reason = json.load(exc).get("description", str(exc.code))
                    print("Telegram:", reason)
                    notify(token, f"❌ {title}: видео не загружено. {reason}")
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

