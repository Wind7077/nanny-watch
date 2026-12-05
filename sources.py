import os, re, io, json, time, socket, zipfile, hashlib, imaplib, email, subprocess
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlparse, parse_qs, unquote
import requests
from bs4 import BeautifulSoup

UA = {"User-Agent": "nanny-watch/1.0 (personal job alerts)"}
# hh.ru требует User-Agent формата "AppName/1.0 (contact@email)"
HH_UA = {"User-Agent": "nanny-watch/1.0 (%s)" % os.environ.get("HH_CONTACT", "nanny-watch@users.noreply.github.com"),
         "HH-User-Agent": "nanny-watch/1.0 (%s)" % os.environ.get("HH_CONTACT", "nanny-watch@users.noreply.github.com")}
BROWSER = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
}
AVITO_IMP = "safari180_ios"
XRAY_URL = "https://github.com/XTLS/Xray-core/releases/latest/download/Xray-linux-64.zip"
CITIES = {"krasnodar": "Краснодар", "moskva": "Москва", "spb": "Санкт-Петербург",
          "sochi": "Сочи", "ekaterinburg": "Екатеринбург", "novosibirsk": "Новосибирск",
          "rostov-na-donu": "Ростов-на-Дону", "kazan": "Казань"}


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


# ── xray бинарник ───────────────────────────────────────────────────────
def _xray_ready():
    if os.path.exists("xr/xray"): return True
    try:
        z = requests.get(XRAY_URL, timeout=90)
        if z.status_code != 200:
            print(f"[vless] xray не скачался: HTTP {z.status_code}")
            return False
        zipfile.ZipFile(io.BytesIO(z.content)).extractall("xr")
        os.chmod("xr/xray", 0o755)
        print("[vless] xray скачан")
        return True
    except Exception as e:
        print("[vless] xray не скачался:", type(e).__name__)
        return False


# ── Парсер VLESS URL (безопасный, без падений) ──────────────────────────
def _unbracket(line):
    if "@[" not in line: return line
    head, tail = line.split("@[", 1)
    if "]:" not in tail: return line
    ip, rest = tail.split("]:", 1)
    if ip and all(ch.isdigit() or ch == "." for ch in ip):
        return head + "@" + ip + ":" + rest
    return line


def _vless_nodes(src):
    if not src: return []
    try:
        r = requests.get(src, timeout=30)
        if r.status_code != 200:
            print(f"[vless] список недоступен: HTTP {r.status_code}")
            return []
        txt = r.text
    except Exception as e:
        print("[vless] список недоступен:", type(e).__name__)
        return []

    pref, rest, bad, total = [], [], 0, 0
    CAP = 1500
    for line in txt.splitlines():
        line = line.strip()
        if not line.startswith("vless://"): continue
        total += 1
        if len(pref) >= CAP and len(rest) >= CAP: break
        try:
            u = urlparse(_unbracket(line))
            host = u.hostname
            if not host: continue
            port = u.port or 443
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            label = unquote(u.fragment)
            sec, net = q.get("security", "none"), q.get("type", "tcp")
            if net == "raw": net = "tcp"
            if sec == "reality" and net == "tcp":
                stream = {"network": "tcp", "security": "reality", "realitySettings": {
                    "serverName": q.get("sni", ""), "fingerprint": q.get("fp", "chrome"),
                    "publicKey": q.get("pbk", ""), "shortId": q.get("sid", ""),
                    "spiderX": q.get("spx", "/")}}
            elif sec == "tls" and net == "ws":
                stream = {"network": "ws", "security": "tls",
                          "tlsSettings": {"serverName": q.get("sni", q.get("host", "")),
                                          "fingerprint": q.get("fp", "chrome")},
                          "wsSettings": {"path": q.get("path", "/"),
                                         "host": q.get("host", q.get("sni", ""))}}
            else:
                continue
            conf = {"log": {"loglevel": "warning"},
                    "inbounds": [{"listen": "127.0.0.1", "port": 10808,
                                  "protocol": "socks", "settings": {"udp": False}}],
                    "outbounds": [{"protocol": "vless",
                        "settings": {"vnext": [{"address": host, "port": port,
                            "users": [{"id": unquote(u.username or ""), "encryption": "none",
                                       "flow": q.get("flow", "")}]}]},
                        "streamSettings": stream}]}
            node = {"key": str(host) + ":" + str(port), "label": label[:36], "conf": conf}
            low = label.lower()
            hint = (".ru" in (q.get("sni", "") + q.get("host", ""))) or ("обход" in low) \
                   or ("россия" in low) or ("бел" in low)
            if hint and len(pref) < CAP: pref.append(node)
            elif not hint and len(rest) < CAP: rest.append(node)
        except Exception:
            bad += 1
            continue
    nodes = pref + rest
    print(f"[vless] vless-строк {total}, кривых {bad}, пригодных {len(nodes)} (приоритетных {len(pref)})")
    return nodes


# ── Парсер HTML Авито ───────────────────────────────────────────────────
def _avito_parse(html, slug, city):
    marker = "window.__initialData__ = "
    p = html.find(marker)
    if p < 0: return None
    try:
        raw, _ = json.JSONDecoder().raw_decode(html, p + len(marker))
        data = json.loads(raw)
    except Exception:
        return None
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


# ── Авито: cookies → платный прокси → напрямую → VLESS-туннель ─────────
def avito(cfg, state):
    c = cfg["sources"].get("avito") or {}
    if not c.get("enabled"):
        print("[avito] выключен в конфиге")
        return []
    urls = c.get("urls") or []
    if not urls:
        print("[avito] нет URL в конфиге")
        return []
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

    def finish(out, how):
        state["avito_rot"] = (n + 1) % len(urls)
        state["avito_ok_ts"] = now
        state["avito_fail"] = 0
        print(f"[avito:{city}] {len(out)} объявлений (запрос {n + 1}/{len(urls)}, {how})")
        return out

    cookies = os.environ.get("AVITO_COOKIES")
    if cookies:
        try:
            s = cq.Session(impersonate=AVITO_IMP)
            s.headers.update({"Cookie": cookies})
            r = s.get(url, timeout=25)
            if r.status_code == 200:
                out = _avito_parse(r.text, slug, city)
                if out is not None: return finish(out, "cookies из браузера")
            print(f"[avito:{city}] cookies {r.status_code}")
        except Exception as e:
            print(f"[avito:{city}] cookies {type(e).__name__}")

    paid = os.environ.get("AVITO_PROXY")
    if paid:
        try:
            r = cq.Session(impersonate=AVITO_IMP).get(
                url, timeout=30, proxies={"http": paid, "https": paid})
            if r.status_code == 200:
                out = _avito_parse(r.text, slug, city)
                if out is not None: return finish(out, "платный прокси")
            print(f"[avito:{city}] платный прокси {r.status_code}")
        except Exception as e:
            print(f"[avito:{city}] платный прокси {type(e).__name__}")

    try:
        r = cq.Session(impersonate=AVITO_IMP).get(url, timeout=25)
        if r.status_code == 200:
            out = _avito_parse(r.text, slug, city)
            if out is not None: return finish(out, "напрямую")
        print(f"[avito:{city}] напрямую {r.status_code}")
    except Exception as e:
        print(f"[avito:{city}] напрямую {type(e).__name__}")

    if not c.get("vless_enabled"):
        print("[avito] vless выключен, завершаю")
        state["avito_fail"] = int(state.get("avito_fail", 0)) + 1
        return []

    nodes = _vless_nodes(c.get("vless_source", ""))
    if not nodes:
        print("[avito] vless-узлы не получены, завершаю")
        state["avito_fail"] = int(state.get("avito_fail", 0)) + 1
        return []

    if not _xray_ready():
        print("[avito] xray недоступен, завершаю")
        state["avito_fail"] = int(state.get("avito_fail", 0)) + 1
        return []

    remembered = state.get("avito_node")
    if remembered:
        nodes.sort(key=lambda x: 0 if x["key"] == remembered else 1)

    px = "socks5://127.0.0.1:10808"
    proxies = {"http": px, "https": px}
    tries = int(c.get("vless_tries", 8))
    for node in nodes[:tries]:
        try:
            with open("xr/c.json", "w") as f: json.dump(node["conf"], f)
        except Exception as e:
            print("[vless]", node["key"], "запись конфига:", type(e).__name__)
            continue
        proc = subprocess.Popen(["xr/xray", "run", "-c", "xr/c.json"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(3)
        exit_ip = None
        try:
            try:
                ip_r = cq.get("https://api.ipify.org?format=json", timeout=8, proxies=proxies)
                if ip_r.status_code == 200:
                    exit_ip = ip_r.json().get("ip")
                    print(f"[vless] {node['key']} exit {exit_ip}")
                else:
                    print(f"[vless] {node['key']} ipify {ip_r.status_code} — пропускаю")
                    continue
            except Exception as e:
                print(f"[vless] {node['key']} узел не отвечает ({type(e).__name__}) — пропускаю")
                continue

            r = cq.Session(impersonate=AVITO_IMP).get(url, timeout=25, proxies=proxies)
            if r.status_code == 200:
                out = _avito_parse(r.text, slug, city)
                if out is not None:
                    state["avito_node"] = node["key"]
                    return finish(out, f"туннель {node['key']} exit {exit_ip}")
                print(f"[vless] {node['key']} 200, но данные не разобрались")
            else:
                print(f"[vless] {node['key']} -> Авито {r.status_code}")
        except Exception as e:
            print(f"[vless] {node['key']} {type(e).__name__}")
        finally:
            proc.terminate()
            try: proc.wait(timeout=5)
            except Exception: proc.kill()
        time.sleep(1)

    state["avito_fail"] = int(state.get("avito_fail", 0)) + 1
    print(f"[avito] заход {n + 1}/{len(urls)} не удался, повторим на следующем интервале")
    return []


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


# ── hh.ru через VLESS-туннель ──────────────────────────────────────────
def _hh_items(data):
    res = []
    for v in data.get("items", []):
        sn = v.get("snippet") or {}
        res.append(_item("hh", v["id"], v["name"], v["alternate_url"],
                         f'{sn.get("requirement","")} {sn.get("responsibility","")}',
                         _salary(v.get("salary")),
                         (v.get("employer") or {}).get("name", ""),
                         (v.get("area") or {}).get("name", ""),
                         _ts(v.get("published_at"))))
    return res


def _wait_port(port, timeout=6.0):
    end = time.time() + timeout
    while time.time() < end:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.2)
    return False


def hh(cfg, state):
    c = cfg["sources"].get("hh") or {}
    if not c.get("enabled"):
        print("[hh] выключен в конфиге")
        return []

    queries = c.get("queries") or []
    if not queries:
        print("[hh] нет запросов в конфиге")
        return []

    now = int(time.time())
    gap = int(c.get("min_gap_min", 60)) * 60
    prev = int(state.get("hh_try_ts", 0))
    if now - prev < gap:
        print(f"[hh] интервал: следующий заход через {(gap - (now - prev)) // 60} мин")
        return []
    state["hh_try_ts"] = now

    area = state.get("hh_area")
    if not area:
        try:
            j = requests.get("https://api.hh.ru/suggests/areas", headers=HH_UA,
                             params={"text": c.get("area", "Краснодар")}, timeout=20).json()
            area = j["items"][0]["id"]
            state["hh_area"] = area
            print(f"[hh] area id: {area}")
        except Exception as e:
            print(f"[hh] не получил area: {type(e).__name__}: {str(e)[:120]}")
            return []

    def url_for(q):
        return (f"https://api.hh.ru/vacancies?text={q}&area={area}&search_field=name"
                f"&period={c.get('days', 3)}&per_page=50&order_by=publication_time")

    out, pending = [], []

    # 1. напрямую
    for q in queries:
        try:
            r = requests.get(url_for(q), timeout=30, headers=HH_UA)
        except Exception as e:
            print(f"[hh] {q}: {type(e).__name__}: {str(e)[:120]}")
            pending.append(q)
            continue
        if r.status_code == 200:
            items = _hh_items(r.json())
            print(f"[hh] {q}: {len(items)} вакансий напрямую")
            out += items
        else:
            print(f"[hh] {q}: {r.status_code} напрямую")
            pending.append(q)
        time.sleep(0.5)

    if not pending or not c.get("vless_enabled"):
        return out

    # 2. через VLESS-туннель: список узлов и xray — один раз на все запросы
    nodes = _vless_nodes(c.get("vless_source", ""))
    if not nodes or not _xray_ready():
        return out
    remembered = state.get("hh_node")
    if remembered:
        nodes.sort(key=lambda x: 0 if x["key"] == remembered else 1)
    px = "socks5h://127.0.0.1:10808"
    proxies = {"http": px, "https": px}
    tries = int(c.get("vless_tries", 5))

    for node in nodes[:tries]:
        proc = None
        try:
            with open("xr/c.json", "w") as f:
                json.dump(node["conf"], f)
            proc = subprocess.Popen(["xr/xray", "run", "-c", "xr/c.json"],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if not _wait_port(10808):
                print(f"[hh] прокси {node['key']}: xray не поднялся")
                continue
            ok = False
            for q in list(pending):
                try:
                    r2 = requests.get(url_for(q), timeout=25, headers=HH_UA, proxies=proxies)
                except Exception as e:
                    print(f"[hh] прокси {node['key']}: {type(e).__name__}: {str(e)[:120]}")
                    break
                if r2.status_code != 200:
                    print(f"[hh] {q}: {r2.status_code} через прокси {node['key']}")
                    break
                items = _hh_items(r2.json())
                print(f"[hh] {q}: {len(items)} вакансий через прокси {node['key']}")
                out += items
                pending.remove(q)
                state["hh_node"] = node["key"]
                ok = True
                time.sleep(0.5)
            if ok and not pending:
                break
            if ok:  # узел рабочий, но часть запросов не прошла — не перебираем дальше
                break
        except Exception as e:
            print(f"[hh] прокси {node['key']}: {type(e).__name__}: {str(e)[:120]}")
        finally:
            if proc:
                proc.terminate()
                try: proc.wait(timeout=5)
                except Exception: proc.kill()

    if pending:
        print(f"[hh] не удалось получить: {', '.join(pending)}")
    return out
