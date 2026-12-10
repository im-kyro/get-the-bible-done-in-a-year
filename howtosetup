# daily verses bot

DMs one person a Bible reading every day.
Short verses (under 10 words) count as 0.2, everything else counts as 1,
and each day's reading ends once it hits the daily target.

## env vars

DISCORD_TOKEN      bot token
TARGET_USER_ID     discord user id to DM
DAILY_TARGET       weighted verses per day, default 70
SHORT_WORDS        word cutoff for a short verse, default 10
SEND_HOUR          hour to send, default 8
SEND_MINUTE        minute to send, default 0
TZ_NAME            timezone, default America/Chicago
TRANSLATION        default web (also kjv, bbe, etc)
SEND_NOW           set to 1 to send one right on startup for testing

## run

pip install -r requirements.txt
python bot.py
