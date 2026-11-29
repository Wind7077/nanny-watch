import os, re, json, time, hashlib, imaplib, email
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlparse, parse_qs, unquote
import requests
from bs4 import BeautifulSoup

UA = {"User-Agent": "nanny-watch/1.0 (personal job alerts)"}
strip = lambda s: re.sub(r"<[^>]+>", "", s or "").strip()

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

# ── hh.ru ───────────────────────────────────────────────────────────────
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
            print(f"[hh] {r.status_code}: {r.text[:120]}"); continue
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

# ── Почта: сохранённые поиски Авито / Помогателя / Юлы ──────────────────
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
                if not re.search(r"(avito|pomogatel|youla)\.", href): continue
                m = re.search(r"(\d{7,})", href)
                sid = m.group(1) if m else hashlib.sha1(href.encode()).hexdigest()[:12]
                out.append(_item("mail:" + sender.split(".")[0], sid, title, href, title))
            M.store(num, "+FLAGS", r"\Seen")
    M.logout()
    return out

# ── Универсальный RSS / HTML ────────────────────────────────────────────
def web(cfg, state):
    out = []
    for f in cfg["sources"].get("feeds", []):
        try:
            r = requests.get(f["url"], headers=UA, timeout=30); r.raise_for_status()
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

# ── Telegram-чаты (Telethon) ────────────────────────────────────────────
def tg(cfg, state):
    import asyncio, tg_client
    return asyncio.run(tg_client.run(cfg, state))

# ── Приём извне: VPS / iOS Shortcut / ручной репост ─────────────────────
def inbox(cfg, state):
    if not os.path.exists("inbox.json"): return []
    data = json.load(open("inbox.json", encoding="utf-8"))
    return [_item(d.get("source", "inbox"),
                  d.get("id") or hashlib.sha1((d.get("url", "") + d.get("title", "")).encode()).hexdigest()[:12],
                  d.get("title", ""), d.get("url", ""), d.get("text", ""),
                  d.get("salary", ""), d.get("company", ""), d.get("place", ""), d.get("ts", 0))
            for d in data]
