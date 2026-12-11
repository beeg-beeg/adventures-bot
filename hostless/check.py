"""Read-only deployment validation; never log tokens or exception URLs."""
import os
import shutil
import sqlite3
from pathlib import Path

from adventures_bot import telegram

def main():
    if not all(shutil.which(x) for x in ('curl','ffmpeg','ffprobe','flock')):
        return 'Missing required binaries'
    token = os.environ['BOT_TOKEN']
    channel = os.environ['CHANNEL_ID']
    path = Path(os.getenv('BOT_DB_PATH') or 'adventures_bot.sqlite3').resolve()
    with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True) as db:
        if db.execute('PRAGMA quick_check').fetchone() != ('ok',):
            return 'Unable to verify history integrity'
        if not db.execute('SELECT 1 FROM posts WHERE channel=? LIMIT 1', (channel,)).fetchone():
            return 'CHANNEL_ID does not match the saved history'
    me = telegram(token,'getMe',{})
    if me['username'].lower() != 'ntbtsadventuresbot':
        return 'Wrong Telegram bot'
    chat = telegram(token,'getChat',{'chat_id':channel})
    member = telegram(token,'getChatMember',{'chat_id':chat['id'],'user_id':me['id']})
    if member['status'] != 'administrator' or not member.get('can_post_messages'):
        return 'Bot cannot post to this channel'
    if telegram(token,'getWebhookInfo',{}).get('url'):
        return 'An active webhook conflicts with /start polling'
    if not os.environ['NOTIFY_CHAT_ID'].isascii() or not os.environ['NOTIFY_CHAT_ID'].isdecimal():
        return 'NOTIFY_CHAT_ID must be numeric'
    print('Bot, channel permission, existing history and polling configuration verified.')
    return None

if __name__ == '__main__':
    try:
        error = main()
    except Exception:
        error = 'Deployment check failed. Verify the environment and Telegram credentials.'
    if error:
        raise SystemExit(error)
