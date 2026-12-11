#!/usr/bin/env bash
# Find the Telegram chat id from the bot's updates and save it to data/secrets.env.
# Prints only the chat id, never the token. Send /start to the bot first.
cd "$(dirname "$0")/.." || exit 1
set -a; . data/secrets.env; set +a
if [ -n "$TELEGRAM_CHAT_ID" ]; then
  echo "TELEGRAM_CHAT_ID is already set: $TELEGRAM_CHAT_ID"
  exit 0
fi
chat_id=$(curl -s "https://api.telegram.org/bot${TELEGRAM_BOT_TOKEN}/getUpdates" | python3 -I -c '
import json, sys
reply = json.load(sys.stdin)
if not reply.get("ok"):
    print("Telegram error:", reply.get("error_code"), reply.get("description"), file=sys.stderr)
updates = reply.get("result", [])
print("updates:", len(updates), file=sys.stderr)
ids = {chat["id"] for update in updates for key in ("message", "my_chat_member") if (chat := update.get(key, {}).get("chat"))}
print(*ids)')
if [ -z "$chat_id" ] || [ "$(echo "$chat_id" | wc -w)" -ne 1 ]; then
  echo "Expected one chat, found: '${chat_id}'. Send /start to the bot and run again."
  exit 1
fi
echo "TELEGRAM_CHAT_ID=${chat_id}" >> data/secrets.env
echo "Saved TELEGRAM_CHAT_ID=${chat_id}"
