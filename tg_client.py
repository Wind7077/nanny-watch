import os
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.errors import FloodWaitError
from telethon.tl.types import InputPeerChannel, InputPeerChat

async def run(cfg, state):
    c = cfg["sources"].get("tg") or {}
    api_id, api_hash, sess = (os.environ.get("TG_API_ID"),
                              os.environ.get("TG_API_HASH"),
                              os.environ.get("TG_SESSION"))
    if not (c.get("enabled") and api_id and api_hash and sess and c.get("chats")):
        return []
    last, out = state.setdefault("tg_last", {}), []

    async with TelegramClient(StringSession(sess), int(api_id), api_hash) as client:
        if not await client.is_user_authorized():
            raise RuntimeError("TG_SESSION недействительна — перегенерируй make_session.py")

        for chat in c["chats"]:
            label = chat if isinstance(chat, str) else chat.get("title", str(chat.get("id")))
            try:
                if isinstance(chat, dict):          # приватный чат: id + access_hash
                    ent = (InputPeerChannel(int(chat["id"]), int(chat["access_hash"]))
                           if chat.get("kind") == "channel" else InputPeerChat(int(chat["id"])))
                    cid, uname, name = int(chat["id"]), None, label
                else:                               # публичный: резолвится по username
                    ent = await client.get_entity(chat)
                    cid = getattr(ent, "id", 0)
                    uname = getattr(ent, "username", None)
                    name = getattr(ent, "title", str(chat))

                cursor, mx, n = int(last.get(str(label), 0)), 0, 0
                async for m in client.iter_messages(ent, limit=c.get("limit", 40), min_id=cursor):
                    txt = (m.message or "").strip()
                    mx = max(mx, m.id)
                    if len(txt) < 25: continue
                    url = (f"https://t.me/{uname}/{m.id}" if uname
                           else f'https://t.me/c/{str(cid).removeprefix("-100")}/{m.id}')
                    out.append(dict(source="tg", id=f"{cid}_{m.id}",
                                    title=txt.split("\n")[0][:150], url=url, text=txt[:600],
                                    salary="", company=name, place="",
                                    ts=int(m.date.timestamp()) if m.date else 0))
                    n += 1
                last[str(label)] = max(mx, cursor)
                print(f"[tg:{label}] +{n}")
            except FloodWaitError as e:
                print(f"[tg:{label}] FloodWait {e.seconds}s")
                if e.seconds > 120: break
            except Exception as e:
                print(f"[tg:{label}] {type(e).__name__}: {e}")
    return out
