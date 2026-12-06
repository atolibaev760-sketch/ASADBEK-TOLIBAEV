# Faqat 1 marta, o'z kompyuteringizda ishga tushiring: python session_login.py
from telethon.sync import TelegramClient
from telethon.sessions import StringSession

api_id = int(input("API_ID: ").strip())
api_hash = input("API_HASH: ").strip()

with TelegramClient(StringSession(), api_id, api_hash) as client:
    print("\nSESSION_STRING (Railway'ga qo'ying, hech kimga bermang):\n")
    print(client.session.save())
