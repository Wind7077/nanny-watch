"""Запустить ОДИН раз локально: python make_session.py"""
import asyncio
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.tl.types import Channel, Chat


async def main():
    api_id = int(input("API_ID: ").strip())
    api_hash = input("API_HASH: ").strip()
    async with TelegramClient(StringSession(), api_id, api_hash) as client:
        print()
        print("=== TG_SESSION -> в секреты GitHub, никому не показывать ===")
        print(client.session.save())
        print()
        print("=== ЧАТЫ -> нужные строки в config.yaml (sources.tg.chats) ===")
        async for d in client.iter_dialogs(limit=300):
            e = d.entity
            if isinstance(e, Channel):
                print(f'- {{id: {e.id}, access_hash: {e.access_hash}, kind: channel, title: "{e.title}"}}')
            elif isinstance(e, Chat):
                print(f'- {{id: {e.id}, kind: chat, title: "{e.title}"}}')
            elif getattr(e, "username", None):
                print(f'- "{e.username}"   # {d.name}')


asyncio.run(main())
