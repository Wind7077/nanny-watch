import os, re, json, time, random, hashlib, imaplib, email
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlparse, parse_qs, unquote
import requests
from bs4 import BeautifulSoup

UA = {"User-Agent": "nanny-watch/1.0 (personal job alerts)"}
BROWSER = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
}
AVITO_IMP = "safari180_ios"
CITIES = {"krasnodar": "Краснодар", "moskva": "Москва", "spb": "Санкт-Петербург",
          "sochi": "Сочи", "ekaterinburg": "Екатеринбург", "novosibirsk": "Новосибирск",
          "rostov-na-donu": "Ростов-на-Дону", "kazan": "Казань"}
PROXY_TXT = [
    "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/countries/RU/data.txt",
    "https://cdn.jsdelivr.net/gh/proxifly/free-proxy-list@main/proxies/countries/RU/data.txt",
]
PROXY_JSON = "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies.json"


def strip(s):
    return re.sub("<[^>]+>", "", s or "").strip()


def _ts(x):
    if not x: return 0
    if isinstance(x, (int, float)): return int(x)
    try: return int(datetime.fromisoformat(str(x).replace("Z", "+00:00")).timestamp())
    except Exception:
        try: return int(parsedate_to_datetime(x).timestamp())
        except Exception: return 0


def _item(source, id, title, url, text="", salary="", company="", place="", ts=0):
    return dict(source=source, id=str(id), title=strip(title)[:200], url=url,
                text=strip(text)[:600], salary=salary, company=strip(company),
                place=place, ts=ts or 0)


def _salary(s):
    if not s: return ""
    cur = {"RUR": "₽", "RUB": "₽", "USD": "$", "EUR": "€", "KZT": "₸"}.get(s.get("currency"), "")
    f = lambda x: f"{x:,}".replace(",", " ")
    a, b = s.get("from"), s.get("to")
    if a and b: return f"{f(a)}–{f(b)} {cur}"
    if a: return f"от {f(a)} {cur}"
    if b: return f"до {f(b)} {cur}"
    return ""


# ── Помогатель.ру ───────────────────────────────────────────────────────
def pomogatel(cfg, state):
    c = cfg["sources"].get("pomogatel") or {}
    if not c.get("enabled"): return []
    s = requests.Session(); s.headers.update(BROWSER)
    out = []
    for url in c.get("urls", []):
        try:
            r = s.get(url, timeout=30)
            if r.status_code != 200:
                print(f"[pomogatel] {r.status_code} {url}"); continue
            cards = BeautifulSoup(r.text, "html.parser").select("div.vacancy-card")
            print(f"[pomogatel] {len(cards)} карточек {url}")
            for card in cards:
                a = card.select_one("a.vacancy-card__title")
                if not a: continue
                href = urljoin(url, a.get("href", ""))
                tail = href.rstrip("/").split("vakansija-")[-1]
                if not tail.isdigit():
                    tail = "".join(ch for ch in href.rstrip("/").split("/")[-1] if ch.isdigit())
                if not tail: continue
                title = a.get_text(" ", strip=True)
                loc = card.select_one(".vacancy-card__location")
                place = loc.get_text(" ", strip=True) if loc else ""
                pay = []
                for it in card.select(".vacancy-card__row .item"):
                    span = it.find("span")
                    if span and it.get_text(" ", strip=True).startswith("Оплата"):
                        pay.append(span.get_text(" ", strip=True))
                low = card.get_text(" ", strip=True).lower()
                company = "Агентство" if ("от рекрутера" in low or "агентств" in low) else "Частное лицо"
                for el in card.select("h2, .vacancy-card__location, .vacancy-card__row"):
                    el.decompose()
                text = " ".join(card.get_text(" ", strip=True).replace("раскрыть...", " ").split())
                out.append(_item("pomogatel", tail, title, href, text=text[:600],
                                 salary=" · ".join(pay), company=company, place=place, ts=0))
            time.sleep(1.0)
        except Exception as e:
            print(f"[pomogatel] {type(e).__name__}: {e}")
    return out


# ── Свежие российские прокси из публичных списков ───────────────────────
def _ru_proxies(state):
    now = int(time.time())
    cache = state.get("proxy_cache") or {}
    if now - int(cache.get("ts", 0)) < 1800 and cache.get("list"):
        return cache["list"]
    found = []
    for u in PROXY_TXT:
        try:
            r = requests.get(u, timeout=15)
            if r.status_code != 200: continue
            for line in r.text.splitlines():
                m = re.match("(socks5|socks4|https|http)://([0-9.]+:[0-9]+)", line.strip())
                if m: found.append(m.group(1) + "://" + m.group(2))
        except Exception as e:
            print("[proxy] список недоступен:", type(e).__name__)
    try:
        r = requests.get(PROXY_JSON, timeout=20)
        if r.status_code == 200:
            for p in r.json():
                geo = ((p.get("geolocation") or {}).get("country") or {}).get("iso_code")
                if geo != "RU" or p.get("protocol") != "http": continue
                hp = str(p.get("host")) + ":" + str(p.get("port"))
                if p.get("username"):
                    hp = str(p["username"]) + ":" + str(p.get("password") or "") + "@" + hp
                found.append("http://" + hp)
    except Exception as e:
        print("[proxy] json недоступен:", type(e).__name__)
    found = list(dict.fromkeys(found))
    random.shuffle(found)
    state["proxy_cache"] = {"ts": now, "list": found[:120]}
    print(f"[proxy] свежих RU-прокси в списке: {len(found)}")
    return state["proxy_cache"]["list"]


def _avito_parse(html, slug, city):
    marker = "window.__initialData__ = "
    p = html.find(marker)
    if p < 0: return None
    raw, _ = json.JSONDecoder().raw_decode(html, p + len(marker))
    data = json.loads(raw)
    items = (data.get("search") or {}).get("allItems") or {}
    out = []
    for obj in items.values():
        v = obj.get("value") or {}
        path = v.get("uri_mweb") or ""
        if not path.startswith("/" + slug + "/"): continue
        loc = v.get("location") or " · ".join(
            g.get("content", "") for g in (v.get("geoReferences") or []))
        place = city + (", " + loc if loc else "")
        seller = (v.get("sellerInfo") or {}).get("displayName") or ""
        company = seller + (" (агентство)" if v.get("userType") == "company" else "")
        text = " ".join(x for x in (v.get("schedule", ""),
                                    (v.get("keyAttributes") or {}).get("text", ""),
                                    v.get("description") or "") if x)
        out.append(_item("avito", v.get("id"), v.get("title", ""),
                         "https://www.avito.ru" + path.split("?")[0],
                         text=text[:600], salary=v.get("price") or "",
                         company=company, place=place, ts=int(v.get("time") or 0)))
    return out


# ── Авито: напрямую, потом через свежие RU-прокси ───────────────────────
def avito(cfg, state):
    c = cfg["sources"].get("avito") or {}
    if not c.get("enabled"): return []
    urls = c.get("urls") or []
    if not urls: return []
    from curl_cffi import requests as cq
    now = int(time.time())

    gap = int(c.get("min_gap_min", 30)) * 60
    prev = int(state.get("avito_try_ts", 0))
    if now - prev < gap:
        print(f"[avito] интервал: следующий заход через {(gap - (now - prev)) // 60} мин")
        return []
    state["avito_try_ts"] = now

    n = int(state.get("avito_rot", 0)) % len(urls)
    url = urls[n]
    slug = url.split("avito.ru/")[-1].split("/")[0].split("?")[0]
    city = CITIES.get(slug, slug)

    paid = os.environ.get("AVITO_PROXY")
    good = state.get("avito_good_proxy") or {}
    candidates = []
    if paid:
        candidates.append(("платный", paid))
    if good.get("url") and now - int(good.get("ts", 0)) < 21600:
        candidates.append(("прошлый рабочий", good["url"]))
    candidates.append(("напрямую", None))
    if c.get("try_free_proxy"):
        for px in _ru_proxies(state)[:int(c.get("proxy_tries", 6))]:
            candidates.append(("free", px))

    for label, px in candidates:
        proxies = {"http": px, "https": px} if px else None
        try:
            s = cq.Session(impersonate=AVITO_IMP)
            r = s.get(url, timeout=(8 if px else 40), proxies=proxies)
            if r.status_code != 200:
                print(f"[avito:{city}] {label}: {r.status_code}")
                continue
            out = _avito_parse(r.text, slug, city)
            if out is None:
                print(f"[avito:{city}] {label}: 200, но данные не разобрались")
                continue
            state["avito_rot"] = (n + 1) % len(urls)
            state["avito_ok_ts"] = now
            state["avito_fail"] = 0
            if px and px != paid:
                state["avito_good_proxy"] = {"url": px, "ts": now}
            print(f"[avito:{city}] {len(out)} объявлений (запрос {n + 1}/{len(urls)}, {label})")
            return out
        except Exception as e:
            print(f"[avito:{city}] {label}: {type(e).__name__}")
        time.sleep(1)

    state["avito_fail"] = int(state.get("avito_fail", 0)) + 1
    print(f"[avito] заход {n + 1}/{len(urls)} не удался, повторим на следующем интервале")
    return out if False else []


# ── Telegram-чаты через Telethon ────────────────────────────────────────
async def _tg_run(cfg, state):
    from telethon import TelegramClient
    from telethon.sessions import StringSession
    from telethon.errors import FloodWaitError
    from telethon.tl.types import InputPeerChannel, InputPeerChat

    c = cfg["sources"].get("tg") or {}
    api_id = os.environ.get("TG_API_ID")
    api_hash = os.environ.get("TG_API_HASH")
    sess = os.environ.get("TG_SESSION")
    if not (c.get("enabled") and api_id and api_hash and sess and c.get("chats")): return []
    last, out = state.setdefault("tg_last", {}), []

    async with TelegramClient(StringSession(sess), int(api_id), api_hash) as client:
        if not await client.is_user_authorized():
            raise RuntimeError("TG_SESSION недействительна — перегенерируй make_session.py")
        for chat in c["chats"]:
            label = chat if isinstance(chat, str) else chat.get("title", str(chat.get("id")))
            try:
                if isinstance(chat, dict):
                    ent = (InputPeerChannel(int(chat["id"]), int(chat["access_hash"]))
                           if chat.get("kind") == "channel" else InputPeerChat(int(chat["id"])))
                    uname, ent_id, name = None, int(chat["id"]), label
                else:
                    ent = await client.get_entity(chat)
                    uname, ent_id = getattr(ent, "username", None), getattr(ent, "id", 0)
                    name = getattr(ent, "title", str(chat))
                cursor = int(last.get(str(label), 0))
                mx, n = cursor, 0
                async for m in client.iter_messages(ent, limit=c.get("limit", 40), min_id=cursor):
                    txt = (m.message or "").strip()
                    mx = max(mx, m.id)
                    if len(txt) < 25: continue
                    url = (f"https://t.me/{uname}/{m.id}" if uname
                           else f'https://t.me/c/{str(ent_id).removeprefix("-100")}/{m.id}')
                    out.append(_item("tg", f"{ent_id}_{m.id}", txt.splitlines()[0][:150], url,
                                     text=txt[:600], company=name,
                                     ts=int(m.date.timestamp()) if m.date else 0))
                    n += 1
                last[str(label)] = mx
                print(f"[tg:{label}] +{n}")
            except FloodWaitError as e:
                print(f"[tg:{label}] FloodWait {e.seconds}s")
                if e.seconds > 120: break
            except Exception as e:
                print(f"[tg:{label}] {type(e).__name__}: {e}")
    return out


def tg(cfg, state):
    import asyncio
    return asyncio.run(_tg_run(cfg, state))


# ── VK ──────────────────────────────────────────────────────────────────
def vk(cfg, state):
    c = cfg["sources"].get("vk") or {}
    tok = os.environ.get("VK_TOKEN")
    if not (c.get("enabled") and tok and c.get("groups")): return []
    out = []
    for g in c["groups"]:
        owner = g
        if isinstance(g, str) and not g.lstrip("-").isdigit():
            j = requests.get("https://api.vk.com/method/utils.resolveScreenName",
                             params={"screen_name": g, "access_token": tok, "v": "5.199"},
                             timeout=20).json().get("response") or {}
            owner = -j["object_id"] if j.get("type") == "group" else j.get("object_id")
        j = requests.get("https://api.vk.com/method/wall.get",
                         params={"owner_id": owner, "count": 50, "access_token": tok, "v": "5.199"},
                         timeout=20).json()
        for p in (j.get("response") or {}).get("items", []):
            t = p.get("text", "")
            out.append(_item("vk", f'{owner}_{p["id"]}', t[:90],
                             f'https://vk.com/wall{owner}_{p["id"]}', t, ts=p.get("date", 0)))
    return out


# ── Почта: сохранённые поиски ───────────────────────────────────────────
def mail(cfg, state):
    c = cfg["sources"].get("imap") or {}
    user, pwd = os.environ.get("IMAP_USER"), os.environ.get("IMAP_PASS")
    if not (c.get("enabled") and user and pwd): return []
    M = imaplib.IMAP4_SSL(c["host"], c.get("port", 993))
    M.login(user, pwd); M.select(c.get("mailbox", "INBOX"))
    out = []
    for sender in c["senders"]:
        _, data = M.search(None, f'(UNSEEN FROM "{sender}")')
        for num in (data[0].split() or [])[-30:]:
            typ, md = M.fetch(num, "(BODY.PEEK[])")
            if typ != "OK": continue
            msg = email.message_from_bytes(md[0][1])
            body = ""
            for p in msg.walk():
                if p.get_content_type() in ("text/html", "text/plain"):
                    body += (p.get_payload(decode=True) or b"").decode(
                        p.get_content_charset() or "utf-8", "ignore")
            soup = BeautifulSoup(body, "html.parser")
            for a in soup.find_all("a", href=True):
                href, title = a["href"], a.get_text(" ", strip=True)
                if len(title) < 12: continue
                qs = parse_qs(urlparse(href).query)
                for k in ("url", "u", "target", "redirect"):
                    if k in qs: href = unquote(qs[k][0]); break
                if not re.search("(avito|pomogatel|youla|hh)[.]", href): continue
                m = re.search("([0-9]{7,})", href)
                sid = m.group(1) if m else hashlib.sha1(href.encode()).hexdigest()[:12]
                out.append(_item("mail:" + sender.split(".")[0], sid, title, href, title))
            M.store(num, "+FLAGS", chr(92) + "Seen")
    M.logout()
    return out


# ── Универсальный RSS / HTML ────────────────────────────────────────────
def web(cfg, state):
    out = []
    for f in cfg["sources"].get("feeds", []):
        try:
            r = requests.get(f["url"], headers=BROWSER, timeout=30); r.raise_for_status()
            if f["type"] == "rss":
                for it in ET.fromstring(r.content).iter("item"):
                    link = (it.findtext("link") or "").strip()
                    out.append(_item(f["name"], hashlib.sha1(link.encode()).hexdigest()[:12],
                                     it.findtext("title"), link, it.findtext("description") or "",
                                     ts=_ts(it.findtext("pubDate"))))
            else:
                soup = BeautifulSoup(r.text, "html.parser")
                for card in soup.select(f["item"])[:60]:
                    def pick(sel):
                        if not sel: return ""
                        attr = None
                        if "@" in sel: sel, attr = sel.split("@", 1)
                        el = card.select_one(sel)
                        return "" if not el else (el.get(attr, "") if attr else el.get_text(" ", strip=True))
                    link = urljoin(f["url"], pick(f["link"]))
                    out.append(_item(f["name"], hashlib.sha1(link.encode()).hexdigest()[:12],
                                     pick(f["title"]), link, pick(f.get("text")),
                                     pick(f.get("salary")), pick(f.get("company")), pick(f.get("place"))))
        except Exception as e:
            print(f"[web:{f['name']}] {e}")
    return out


# ── Приём извне ─────────────────────────────────────────────────────────
def inbox(cfg, state):
    if not os.path.exists("inbox.json"): return []
    data = json.load(open("inbox.json", encoding="utf-8"))
    return [_item(d.get("source", "inbox"),
                  d.get("id") or hashlib.sha1((d.get("url", "") + d.get("title", "")).encode()).hexdigest()[:12],
                  d.get("title", ""), d.get("url", ""), d.get("text", ""),
                  d.get("salary", ""), d.get("company", ""), d.get("place", ""), d.get("ts", 0))
            for d in data]


# ── hh.ru (с GitHub отдаёт 403, выключен) ───────────────────────────────
def hh(cfg, state):
    c = cfg["sources"].get("hh") or {}
    if not c.get("enabled"): return []
    s = requests.Session(); s.headers.update(UA)
    aid = state.get("hh_area")
    if not aid:
        j = s.get("https://api.hh.ru/suggests/areas",
                  params={"text": c.get("area", "Краснодар")}, timeout=20).json()
        aid = j["items"][0]["id"]; state["hh_area"] = aid
    out = []
    for q in c["queries"]:
        r = s.get("https://api.hh.ru/vacancies", timeout=30, params={
            "text": q, "area": aid, "search_field": "name",
            "period": c.get("days", 3), "per_page": 50, "order_by": "publication_time"})
        if r.status_code != 200:
            print(f"[hh] {r.status_code}"); continue
        for v in r.json().get("items", []):
            sn = v.get("snippet") or {}
            out.append(_item("hh", v["id"], v["name"], v["alternate_url"],
                             f'{sn.get("requirement","")} {sn.get("responsibility","")}',
                             _salary(v.get("salary")),
                             (v.get("employer") or {}).get("name", ""),
                             (v.get("area") or {}).get("name", ""),
                             _ts(v.get("published_at"))))
        time.sleep(0.5)
    return out
