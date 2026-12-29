import os, re, io, json, time, socket, zipfile, hashlib, imaplib, email, subprocess, tempfile
import html as _html
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlparse, parse_qs, unquote
import requests
from bs4 import BeautifulSoup

UA = {"User-Agent": "nanny-watch/1.0 (personal job alerts)"}
BROWSER = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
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

# ── НашаНяня.ру ─────────────────────────────────────────────────────────
NN_MON = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
          "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12}
NN_NOISE = ["script", "style", "noscript", "svg", "iframe", "template"]
NN_HIDE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.I)

def _flex(word):
    """'км от вас' -> регэксп, терпимый к разрядке: 'к м о т в а с'."""
    return r"\s*".join(re.escape(c) for c in word if not c.isspace())

def _glue(s):
    """Склеивает разрядку: 'К р а с н о д а р' -> 'Краснодар'."""
    return re.sub(r"(?:[^\s•·]\s){3,}[^\s•·](?!\S)",
                  lambda m: m.group(0).replace(" ", ""), s)

def _spaced(s):
    t = s.split()
    return len(t) >= 12 and sum(1 for x in t if len(x) == 1) / len(t) > 0.6

def _nn_raw(el):
    return re.sub(r"\s+", " ", el.get_text("", strip=False)).strip()

def _nn_clean(card):
    for t in card.find_all(NN_NOISE): t.decompose()
    for t in card.find_all(attrs={"aria-hidden": "true"}): t.decompose()
    for t in card.find_all(attrs={"hidden": True}): t.decompose()
    for t in card.find_all(style=NN_HIDE): t.decompose()
    return card

def _nn_ts(frag, now):
    t = _glue(frag or "").lower()
    if "сейчас" in t or "сегодня" in t: return now
    if "вчера" in t: return now - 86400
    m = re.search(r"(\d{1,2})\s*([a-zа-я]{3})", t)
    if not m: return 0
    day, mon = int(m.group(1)), NN_MON.get(m.group(2)[:3])
    if not mon: return 0
    d = datetime.fromtimestamp(now)
    year = d.year if (mon, day) <= (d.month, d.day) else d.year - 1
    try:
        return int(datetime(year, mon, day, 12, 0).timestamp())
    except ValueError:
        return 0

def _nn_card(a, rx):
    node, best = a, a
    for _ in range(8):
        p = node.parent
        if p is None or p.name in ("body", "html"): break
        ids = {m.group(1) for x in p.find_all("a", href=True)
               for m in [rx.search(x["href"])] if m}
        if len(ids) > 1: break
        best, node = p, p
        t = _nn_raw(p)
        if "вакансия от" in t.lower() and len(t) > 200: break
    return best

def _nn_parse(page, city, now):
    rx = re.compile(r"/rabota-nyanya/" + re.escape(city) + r"/(\d{4,})(?=[/?#;]|$)")
    soup = BeautifulSoup(page, "html.parser")
    anchors = [a for a in soup.find_all("a", href=True) if rx.search(a["href"])]
    if not anchors: return None

    out, done, warned = [], set(), 0
    for a in anchors:
        vid = rx.search(a["href"]).group(1)
        if vid in done: continue
        card = _nn_clean(_nn_card(a, rx))
        txt = _nn_raw(card)
        if len(txt) < 60: continue
        done.add(vid)

        title = ""
        h = card.find(["h2", "h3", "h4"])
        if h and len(h.get_text(strip=True)) > 8:
            title = _nn_raw(h)
        if not title:
            cands = [_nn_raw(x) for x in card.find_all("a", href=True)
                     if rx.search(x["href"]) and rx.search(x["href"]).group(1) == vid]
            title = max(cands, key=len) if cands else txt[:80]
        title = _glue(title)

        glued = _glue(txt)
        hay = txt + " " + glued

        m = re.search(r"(?:от|до)?\s*\d[\d\s]*₽(?:\s*/\s*[а-яё]+)?", hay, re.I)
        salary = " ".join(m.group(0).split()) if m else ""

        place = ""
        for src in (txt, glued):
            m = re.search(_flex("км от вас"), src, re.I)
            if not m: continue
            head = src[:m.start()]
            if title and title in head:
                head = head.rsplit(title, 1)[-1]
            head = re.sub(r"[\d\s•·]+$", "", head)
            place = _glue(head).strip(" ,•·")
            if place: break
        if not place or len(place) > 70:
            m = re.search(_flex("Краснодар") + r"[\s,]*" +
                          r"(?:[А-Яа-яЁё\s]{0,25}?" + _flex("округ") + r")?", hay, re.I)
            place = _glue(m.group(0)).strip(" ,") if m else "Краснодар"

        m = re.search(r"Вакансия от:\s*([^\n]{2,80})", hay)
        company = ""
        if m:
            company = re.split(r"\s*(?:•|·|Подробнее|На сайте)\s*", m.group(1))[0]
            company = _glue(company).strip(" ,")[:50]
        if not company:
            company = "Частное лицо"

        m = re.search(r"На сайте:\s*(.{0,16})", hay)
        ts = _nn_ts(m.group(1) if m else "", now)

        work = " ".join(x for x in (
            "Полная" if re.search(_flex("Полная"), hay, re.I) else "",
            "Частичная" if re.search(_flex("Частичная"), hay, re.I) else "",
            "С проживанием" if re.search(_flex("С проживанием"), hay, re.I) else
            ("Без проживания" if re.search(_flex("Без проживания"), hay, re.I) else "")) if x)

        body = txt
        for junk in (title, place, salary, company, "На карте", "Карта",
                     "Подробнее", "Вакансия от:", "Расписание"):
            if junk: body = body.replace(junk, " ")
        body = re.sub(_flex("На карте") + r"\s*" + _flex("Карта"), " ", body, flags=re.I)
        body = re.sub(r"На сайте:.*?(?=\s|$)", " ", body)
        body = re.sub(r"\d+\s*" + _flex("км от вас"), " ", body, flags=re.I)
        body = re.sub(r"\s+", " ", body).strip()

        if _spaced(body):
            body = _glue(body)
            if warned < 3:
                print(f"[nashanyanya] разрядка в описании {vid}, склеил")
                warned += 1

        out.append(_item("nashanyanya", vid, title,
                         f"https://nashanyanya.ru/rabota-nyanya/{city}/{vid}",
                         text=(work + " " + body).strip()[:600],
                         salary=salary, company=company, place=place, ts=ts))
    return out

def nashanyanya(cfg, state):
    c = cfg["sources"].get("nashanyanya") or {}
    if not c.get("enabled"):
        print("[nashanyanya] выключен в конфиге"); return []
    urls = c.get("urls") or []
    if not urls:
        print("[nashanyanya] нет URL в конфиге"); return []

    now = int(time.time())
    gap = int(c.get("min_gap_min", 5)) * 60
    prev = int(state.get("nn_try_ts", 0))
    if now - prev < gap:
        print(f"[nashanyanya] интервал: следующий заход через {(gap - (now - prev)) // 60} мин")
        return []
    state["nn_try_ts"] = now

    pages = max(1, int(c.get("pages", 1)))
    s = requests.Session(); s.headers.update(BROWSER)
    out, ok = [], 0
    for base in urls:
        base = base.split(";")[0].rstrip("/")
        city = base.split("/rabota-nyanya/")[-1].split("/")[0]
        for p in range(1, pages + 1):
            u = base if p == 1 else f"{base};page={p}"
            try:
                r = s.get(u, timeout=30)
                if r.status_code != 200:
                    print(f"[nashanyanya] {r.status_code} {u}"); break
                got = _nn_parse(r.text, city, now)
                if got is None:
                    if p > 1:
                        print(f"[nashanyanya] страница {p} пустая, конец списка {base}")
                    else:
                        t = re.search(r"<title>(.*?)</title>", r.text, re.S)
                        print(f"[nashanyanya] 200, карточки не найдены ({len(r.text)} б, "
                              f"title={(t.group(1).strip()[:60] if t else None)!r}) {u}")
                    break
                print(f"[nashanyanya] {len(got)} карточек {u}")
                out += got; ok += 1
                if not got: break
            except Exception as e:
                print(f"[nashanyanya] {type(e).__name__}: {str(e)[:100]}"); break
            time.sleep(1.2)
    print(f"[nashanyanya] итого {len(out)}, страниц отработало {ok}")
    return out

# ── Ваша Няня: публичный Telegram-канал через t.me/s/ (без авторизации) ──
WA_SKIP = ("вакансия для няни", "ищем няню", "новая вакансия", "срочная вакансия",
           "агентство", "официальная вакансия")
WA_DECOR = re.compile(r"[^\w\s«»\"'(),.:;!?/+\-–—%№₽$€]", re.U)

def _wa_clean(s):
    return " ".join(WA_DECOR.sub(" ", s or "").split())

def _wa_node_text(node):
    # Telegram кладёт переносы в <br>: без замены get_text склеит всё в одну строку
    for br in node.find_all("br"):
        br.replace_with("\n")
    for blk in node.find_all(["div", "p", "li", "blockquote"]):
        blk.append("\n")
    return node.get_text("", strip=False)

def _wa_lines(raw):
    raw = re.sub(r"[ \t\u00a0]+", " ", raw)
    return [l.strip() for l in raw.splitlines() if l.strip()]

def _wa_field(txt, label):
    m = re.search(label + r":\s*([^\n]{1,90})", txt, re.I)
    return _wa_clean(m.group(1)) if m else ""

def _wa_title(lines):
    for i, l in enumerate(lines):
        low = l.lower()
        if "официальная вакансия" in low or "агентство" in low:
            for nxt in lines[i + 1:i + 5]:
                if not any(k in nxt.lower() for k in WA_SKIP):
                    return _wa_clean(nxt)[:180]
    for l in lines:
        if len(l) > 8 and not any(k in l.lower() for k in WA_SKIP):
            return _wa_clean(l)[:180]
    return _wa_clean(lines[0] if lines else "")[:180]

def _wa_geo(lines, txt):
    """Гео-зона: шапка поста + хештеги. Тело не берём, чтобы не поймать
    упоминание Москвы в требованиях к вакансии из другого города."""
    head = " ".join(lines[:8])
    tags = " ".join(re.findall(r"#([A-Za-zА-Яа-яЁё0-9_]+)", txt))
    return (head + " " + tags).lower().replace("ё", "е")

def _wa_place(lines):
    for l in lines[:8]:
        m = re.match(r"^[^\w]{0,6}\s*([А-ЯЁ][А-Яа-яЁё\- ]{2,30},\s*[^\n]{2,60})$", l)
        if m: return _wa_clean(m.group(1))
    return ""

def _wa_parse(page, allow):
    soup = BeautifulSoup(page, "html.parser")
    nodes = soup.select("div.tgme_widget_message[data-post]") or soup.select("[data-post]")
    if not nodes: return None

    out, skipped, ids = [], 0, []
    for nd in nodes:
        post = nd.get("data-post") or ""
        if "/" not in post: continue
        chan, mid = post.rsplit("/", 1)
        if not mid.isdigit(): continue
        ids.append(int(mid))

        body = nd.select_one(".tgme_widget_message_text") or nd
        lines = _wa_lines(_wa_node_text(body))
        if not lines: continue
        txt = "\n".join(lines)

        geo = _wa_geo(lines, txt)
        if allow and not any(p in geo for p in allow):
            skipped += 1
            continue

        m = re.search(r"ID заявки:\s*(\d+)", txt, re.I)
        zid = m.group(1) if m else ""

        title = _wa_title(lines)
        pay = _wa_field(txt, "Оплата")
        income = _wa_field(txt, "Доход в месяц")
        comm = _wa_field(txt, "Комиссия агентству")
        if not comm and "без комиссии" in txt.lower(): comm = "без комиссии"
        sched = _wa_field(txt, "График")
        mgr = _wa_field(txt, "Менеджер")
        ph = re.search(r"\+7\d{10}", txt)
        phone = ph.group(0) if ph else ""
        place = _wa_place(lines) or chan
        salary = " · ".join(x for x in (pay, income) if x)

        t = nd.select_one("time[datetime]")
        ts = _ts(t.get("datetime")) if t else 0

        desc = ""
        for l in sorted(lines, key=len, reverse=True):
            if len(l) < 60: break
            low = l.lower()
            if any(k in low for k in ("обязанности", "требования", "менеджер",
                                      "http", "#", "оплата", "график", "id заявки")):
                continue
            desc = _wa_clean(l)
            break

        # контакты и номер заявки — в начало, иначе обрежутся лимитом 600 символов
        parts = [f"График: {sched}" if sched else "",
                 f"Комиссия: {comm}" if comm else "",
                 f"Менеджер: {mgr}" if mgr else "",
                 phone,
                 f"ID заявки: {zid}" if zid else "",
                 desc[:220]]

        out.append(_item("washanyanya", zid or f"{chan}_{mid}", title,
                         f"https://t.me/{chan}/{mid}",
                         text=" · ".join(p for p in parts if p)[:600],
                         salary=salary[:120],
                         company="Агентство Ваша Няня" + (f" · {mgr}" if mgr else ""),
                         place=place, ts=ts))

    print(f"[washanyanya] постов {len(nodes)}, не по гео {skipped}, принято {len(out)}")
    return out, (min(ids) if ids else 0)

def washanyanya(cfg, state):
    c = cfg["sources"].get("washanyanya") or {}
    if not c.get("enabled"):
        print("[washanyanya] выключен в конфиге"); return []
    urls = c.get("urls") or ["https://t.me/s/washanyanya"]

    now = int(time.time())
    gap = int(c.get("min_gap_min", 5)) * 60
    prev = int(state.get("wa_try_ts", 0))
    if now - prev < gap:
        print(f"[washanyanya] интервал: следующий заход через {(gap - (now - prev)) // 60} мин")
        return []
    state["wa_try_ts"] = now

    allow = [str(p).lower().replace("ё", "е") for p in (c.get("allow_geo") or [])]
    pages = max(1, int(c.get("pages", 1)))
    s = requests.Session(); s.headers.update(BROWSER)
    out, ok = [], 0
    for base in urls:
        base = base.rstrip("/")
        url = base
        for p in range(pages):
            try:
                r = s.get(url, timeout=30)
                if r.status_code != 200:
                    print(f"[washanyanya] {r.status_code} {url}"); break
                got = _wa_parse(r.text, allow)
                if got is None:
                    t = re.search(r"<title>(.*?)</title>", r.text, re.S)
                    print(f"[washanyanya] 200, посты не найдены ({len(r.text)} б, "
                          f"title={(t.group(1).strip()[:60] if t else None)!r}) {url}")
                    break
                items, min_id = got
                out += items; ok += 1
                if not min_id or p + 1 >= pages: break
                url = f"{base}?before={min_id}"
            except Exception as e:
                print(f"[washanyanya] {type(e).__name__}: {str(e)[:100]}"); break
            time.sleep(1.2)
    print(f"[washanyanya] итого {len(out)}, страниц отработало {ok}")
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

def _vless_nodes(src, ru_only=False):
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

    pref, rest, bad, total, ru_count = [], [], 0, 0, 0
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
                        "settings": {"address": host, "port": port,
                                     "id": unquote(u.username or ""),
                                     "encryption": "none", "flow": q.get("flow", "")},
                        "streamSettings": stream}]}
            node = {"key": str(host) + ":" + str(port), "label": label[:36], "conf": conf}
            low = label.lower()
            ru_domain = any(
                value.lower().rstrip(".").endswith((".ru", ".рф"))
                for value in (host, q.get("sni", ""), q.get("host", ""))
            )
            ru_label = (
                "росси" in low or "russia" in low or "🇷🇺" in label
                or re.search(r"(^|[\W_])ru($|[\W_])", low) is not None
            )
            ru_hint = ru_domain or ru_label
            if ru_hint: ru_count += 1
            if ru_only and not ru_hint: continue
            hint = (".ru" in (q.get("sni", "") + q.get("host", ""))) or ("обход" in low) \
                   or ("россия" in low) or ("бел" in low)
            if hint and len(pref) < CAP: pref.append(node)
            elif not hint and len(rest) < CAP: rest.append(node)
        except Exception:
            bad += 1
            continue
    nodes = pref + rest
    suffix = f", явных RU {ru_count}" if ru_only else ""
    print(f"[vless] vless-строк {total}, кривых {bad}, пригодных {len(nodes)} "
          f"(приоритетных {len(pref)}{suffix})")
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

def _avito_sweep(urls, fetch, label, total_urls):
    out, pending = [], []
    for u in urls:
        slug = u.split("avito.ru/")[-1].split("/")[0].split("?")[0]
        city = CITIES.get(slug, slug)
        try:
            r = fetch(u)
        except Exception as e:
            print(f"[avito:{city}] {label}: {type(e).__name__}")
            pending.append(u)
            continue
        if r.status_code != 200:
            print(f"[avito:{city}] {label}: HTTP {r.status_code}")
            pending.append(u)
            continue
        got = _avito_parse(r.text, slug, city)
        if got is None:
            print(f"[avito:{city}] {label}: 200, выдача не разобрана")
            pending.append(u)
            continue
        print(f"[avito:{city}] {len(got)} объявлений ({label})")
        out += got
        time.sleep(1.5)

    checked = total_urls - len(pending)
    print(f"[avito:{label}] проверено ссылок: {checked}/{total_urls}; "
          f"осталось повторить: {len(pending)}")
    return out, pending

# ── Авито: ВСЕ ссылки за один прогон через один рабочий туннель ─────────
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

    gap = int(c.get("min_gap_min", 15)) * 60
    prev = int(state.get("avito_try_ts", 0))
    if now - prev < gap:
        print(f"[avito] интервал: следующий заход через {(gap - (now - prev)) // 60} мин")
        return []
    state["avito_try_ts"] = now

    found = {}

    def merge(items):
        for item in items:
            found[f'{item["source"]}:{item["id"]}'] = item

    def sweep_with(sess, proxies, targets, label):
        def fetch(url):
            return sess.get(url, timeout=25, proxies=proxies)
        got, remaining = _avito_sweep(targets, fetch, label, len(urls))
        merge(got)
        return remaining

    def done(how):
        state["avito_ok_ts"] = now
        state["avito_fail"] = 0
        print(f"[avito] итого {len(found)} объявлений, проверены все ссылки ({how})")
        return list(found.values())

    pending = list(urls)

    paid = os.environ.get("AVITO_PROXY")
    if paid:
        try:
            s = cq.Session(impersonate=AVITO_IMP)
            pending = sweep_with(s, {"http": paid, "https": paid}, pending, "платный прокси")
            if not pending: return done("платный прокси")
        except Exception as e:
            print("[avito] платный прокси:", type(e).__name__)

    try:
        s = cq.Session(impersonate=AVITO_IMP)
        cookies = os.environ.get("AVITO_COOKIES")
        if cookies: s.headers.update({"Cookie": cookies})
        pending = sweep_with(s, None, pending, "напрямую")
        if not pending: return done("напрямую")
    except Exception as e:
        print("[avito] напрямую:", type(e).__name__)

    if not c.get("vless_enabled"):
        print("[avito] vless выключен, завершаю")
        state["avito_fail"] = int(state.get("avito_fail", 0)) + 1
        if found:
            print(f"[avito] частичный результат: {len(found)} объявлений; "
                  f"не проверено ссылок: {len(pending)}/{len(urls)}")
        return list(found.values())

    nodes = _vless_nodes(c.get("vless_source", ""))
    if not nodes:
        print("[avito] vless-узлы не получены, завершаю")
        state["avito_fail"] = int(state.get("avito_fail", 0)) + 1
        if found:
            print(f"[avito] частичный результат: {len(found)} объявлений; "
                  f"не проверено ссылок: {len(pending)}/{len(urls)}")
        return list(found.values())
    if not _xray_ready():
        print("[avito] xray недоступен, завершаю")
        state["avito_fail"] = int(state.get("avito_fail", 0)) + 1
        if found:
            print(f"[avito] частичный результат: {len(found)} объявлений; "
                  f"не проверено ссылок: {len(pending)}/{len(urls)}")
        return list(found.values())

    remembered = state.get("avito_node")
    if remembered:
        nodes.sort(key=lambda x: 0 if x["key"] == remembered else 1)

    px = "socks5h://127.0.0.1:10808"
    proxies = {"http": px, "https": px}
    tries = int(c.get("vless_tries", 12))
    tried = set()
    for node in nodes:
        if len(tried) >= tries: break
        if node["key"] in tried: continue
        tried.add(node["key"])
        proc = None
        xray_log = tempfile.TemporaryFile(mode="w+t", encoding="utf-8")
        try:
            with open("xr/c.json", "w") as f: json.dump(node["conf"], f)
            proc = subprocess.Popen(["xr/xray", "run", "-c", "xr/c.json"],
                                    stdout=xray_log, stderr=subprocess.STDOUT, text=True)
            if not _wait_port(10808, proc, xray_log):
                print(f"[vless] {node['key']} порт не поднялся")
                continue
            try:
                ip_r = cq.get("https://api.ipify.org?format=json", timeout=6, proxies=proxies)
                exit_ip = ip_r.json().get("ip")
                print(f"[vless] {node['key']} exit {exit_ip}")
            except Exception as e:
                print(f"[vless] {node['key']} не отвечает ({type(e).__name__}) — пропускаю")
                continue
            s = cq.Session(impersonate=AVITO_IMP)
            before = len(pending)
            pending = sweep_with(s, proxies, pending, f"туннель {node['key']}")
            if len(pending) < before:
                state["avito_node"] = node["key"]
            if not pending:
                return done(f"туннель {node['key']} exit {exit_ip}")
        except Exception as e:
            print(f"[vless] {node['key']}: {type(e).__name__}")
        finally:
            try:
                if proc:
                    proc.terminate()
                    try: proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
            finally:
                xray_log.close()
        time.sleep(0.5)

    state["avito_fail"] = int(state.get("avito_fail", 0)) + 1
    if pending:
        print(f"[avito] не удалось проверить все ссылки: "
              f"{len(urls) - len(pending)}/{len(urls)} проверено; "
              f"{len(pending)} повторим при следующем запуске")
    return list(found.values())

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

# ── Дополнительные доски вакансий ──────────────────────────────────────
def _board_fetch(specs, c, state, source):
    responses, pending = {}, []

    def fetch(spec, proxies=None, browser_impersonation=False):
        key, method, url, kwargs = spec
        client = requests
        errors = (requests.RequestException,)
        if browser_impersonation:
            from curl_cffi import requests as cq
            client = cq
            errors = (requests.RequestException, cq.exceptions.RequestException)
        try:
            if browser_impersonation:
                r = client.request(method, url, headers=BROWSER, timeout=18,
                                   proxies=proxies, impersonate="chrome", **kwargs)
            else:
                r = client.request(method, url, headers=BROWSER, timeout=18,
                                   proxies=proxies, **kwargs)
        except errors as e:
            print(f"[{source}] {key}: {type(e).__name__}")
            return None
        if r.status_code != 200:
            print(f"[{source}] {key}: HTTP {r.status_code}")
            return None
        body = r.text.lower() if method == "GET" else ""
        if any(marker in body for marker in
               ("captcha", "antibot", "access denied", "доступ ограничен", "проверка браузера")):
            print(f"[{source}] {key}: похоже на страницу проверки")
            return None
        host = urlparse(url).hostname or ""
        if method == "POST" or "/api-web/" in url or host.startswith("api."):
            try: r.json()
            except ValueError:
                print(f"[{source}] {key}: ожидался JSON-ответ")
                return None
        return r

    for spec in specs:
        r = fetch(spec)
        if r is None: pending.append(spec)
        else: responses[spec[0]] = r

    paid = os.environ.get("AVITO_PROXY")
    if pending and paid:
        still_pending = []
        proxies = {"http": paid, "https": paid}
        for spec in pending:
            r = fetch(spec, proxies, browser_impersonation=True)
            if r is None: still_pending.append(spec)
            else: responses[spec[0]] = r
        pending = still_pending

    if pending and c.get("vless_enabled"):
        nodes = _vless_nodes(c.get("vless_source", ""), ru_only=True)
        if nodes and _xray_ready():
            remembered = state.get(f"{source}_node")
            if remembered:
                nodes.sort(key=lambda n: 0 if n["key"] == remembered else 1)
            px = "socks5h://127.0.0.1:10808"
            proxies = {"http": px, "https": px}
            for node in nodes[:max(1, int(c.get("vless_tries", 3)))]:
                proc, log = None, tempfile.TemporaryFile(mode="w+t", encoding="utf-8")
                try:
                    with open("xr/c.json", "w") as f:
                        json.dump(node["conf"], f)
                    proc = subprocess.Popen(["xr/xray", "run", "-c", "xr/c.json"],
                                            stdout=log, stderr=subprocess.STDOUT, text=True)
                    if not _wait_port(10808, proc, log):
                        continue
                    first, *rest = pending
                    r = fetch(first, proxies, browser_impersonation=True)
                    if r is None: continue
                    responses[first[0]] = r
                    state[f"{source}_node"] = node["key"]
                    still_pending = []
                    for spec in rest:
                        r = fetch(spec, proxies, browser_impersonation=True)
                        if r is None: still_pending.append(spec)
                        else: responses[spec[0]] = r
                    pending = still_pending
                except Exception as e:
                    print(f"[{source}] Xray {node['key']}: {type(e).__name__}")
                finally:
                    try:
                        if proc:
                            proc.terminate()
                            try: proc.wait(timeout=5)
                            except subprocess.TimeoutExpired:
                                proc.kill()
                                proc.wait()
                    finally:
                        log.close()
                if not pending: break

    if pending:
        print(f"[{source}] не получено страниц: {len(pending)}/{len(specs)}")
    return responses

def _board_norm(text):
    return " ".join((text or "").lower().replace("ё", "е").split())

def _page_cards(soup, selectors, href_re):
    cards = []
    for selector in selectors:
        cards = soup.select(selector)
        if cards: break
    if cards: return cards
    seen = set()
    for a in soup.find_all("a", href=True):
        if not href_re.search(a["href"]): continue
        node = a
        for _ in range(5):
            if node.parent is None or node.parent.name in ("body", "html"): break
            node = node.parent
            text = node.get_text(" ", strip=True)
            if len(text) >= 40:
                break
        if id(node) not in seen:
            cards.append(node)
            seen.add(id(node))
    return cards

def _job_board_html(page, source, base_url, href_re, selectors, allowed_places=()):
    soup = BeautifulSoup(page, "html.parser")
    out, seen = [], set()
    for card in _page_cards(soup, selectors, href_re):
        container = card.parent if card.name == "p" and "prof" in card.get("class", []) else card
        a = next((x for x in container.find_all("a", href=True) if href_re.search(x["href"])), None)
        if not a: continue
        url = urljoin(base_url, a["href"].split("?")[0])
        if url in seen: continue
        seen.add(url)
        title = a.get_text(" ", strip=True)
        if len(title) < 3: continue
        text = container.get_text(" ", strip=True)
        place = next((city for city in allowed_places
                      if _board_norm(city) in _board_norm(text)), "")
        if allowed_places and not place: continue
        salary_match = re.search(r"(?:от|до)?\s*\d[\d\s]*(?:₽|руб\.?)(?:\s*[-–—]\s*\d[\d\s]*(?:₽|руб\.?))?", text, re.I)
        ident = re.search(r"/(?:vacancy|vakansii?)/(\d+)", url, re.I)
        item_id = ident.group(1) if ident else hashlib.sha1(url.encode()).hexdigest()[:16]
        time_el = container.select_one("time[datetime]")
        ts = _ts(time_el.get("datetime")) if time_el else 0
        out.append(_item(source, item_id, title, url, text=text[:600],
                         salary=salary_match.group(0) if salary_match else "",
                         place=place, ts=ts))
    return out

def superjob(cfg, state):
    c = cfg["sources"].get("superjob") or {}
    if not c.get("enabled"): return []
    now, key = int(time.time()), "superjob_try_ts"
    gap = int(c.get("min_gap_min", 60)) * 60
    if now - int(state.get(key, 0)) < gap: return []
    state[key] = now
    queries = c.get("queries") or ["няня", "гувернантка", "гувернер"]
    pages = max(1, int(c.get("pages", 1)))
    base = c.get("url", "https://www.superjob.ru/vacancy/search/")
    geo_ids = c.get("geo_ids") or []
    allowed = c.get("allow_geo") or []
    specs = []
    for q in queries:
        for page in range(pages):
            params = {"keywords": q, "page": page + 1}
            if geo_ids:
                params["geo[c][0]"] = geo_ids[0]
            specs.append((f"{q} page {page + 1}", "GET", base, {"params": params}))
    pages_by_key = _board_fetch(specs, c, state, "superjob")
    out = []
    for spec in specs:
        r = pages_by_key.get(spec[0])
        if r is None: continue
        got = _job_board_html(r.text, "superjob", r.url,
                              re.compile(r"/(?:vacancy|vakansii?)/", re.I),
                              ("[data-test='vacancy-item']", ".f-test-search-result-item"),
                              allowed)
        print(f"[superjob] {spec[0]}: {len(got)} карточек")
        out += got
    return out

def _rabota_item(row):
    ident, title = str(row.get("id") or ""), (row.get("title") or "").strip()
    if not ident or not title: return None
    salary = row.get("salary") or {}
    places = row.get("places") or []
    place_names = []
    for p in places:
        if not isinstance(p, dict): continue
        region = p.get("region") or {}
        place_names.append(p.get("name") or (region.get("name", "") if isinstance(region, dict) else ""))
    place = ", ".join(dict.fromkeys(x for x in place_names if x))
    description = BeautifulSoup(row.get("description") or "", "html.parser").get_text(" ", strip=True)
    company = (row.get("company") or {}).get("name", "")
    url = f"https://www.rabota.ru/vacancy/{ident}/"
    return _item("rabota", ident, title, url, description,
                 _salary(salary), company, place, _ts(row.get("modified_date") or row.get("published_at")))

def rabota(cfg, state):
    c = cfg["sources"].get("rabota") or {}
    if not c.get("enabled"): return []
    now, key = int(time.time()), "rabota_try_ts"
    gap = int(c.get("min_gap_min", 60)) * 60
    if now - int(state.get(key, 0)) < gap: return []
    state[key] = now

    area_url = "https://www.rabota.ru/api-web/v4/regions/suggest.json"
    search_url = "https://api.rabota.ru/v5/vacancies/search.json"
    cities = c.get("cities") or ["Краснодар"]
    queries = c.get("queries") or ["няня", "гувернантка", "гувернер"]
    pages = max(1, int(c.get("pages", 1)))
    size = max(1, int(c.get("page_size", 20)))
    specs = []
    for city in cities:
        specs.append((f"area {city}", "POST", area_url,
                      {"json": {"request": {"filter": {"query": city}}}}))
    results = _board_fetch(specs, c, state, "rabota")
    areas = {}
    for city in cities:
        r = results.get(f"area {city}")
        try:
            regs = (r.json().get("response") or {}).get("regions") or [] if r else []
            match = next((x for x in regs
                          if _board_norm(x.get("name")) == _board_norm(city)), None)
            if match and match.get("id") is not None: areas[city] = match["id"]
            else: print(f"[rabota] не найден регион: {city}")
        except (ValueError, AttributeError, TypeError) as e:
            print(f"[rabota] регион {city}: {type(e).__name__}")
    specs = []
    for city, area_id in areas.items():
        for q in queries:
            for page in range(pages):
                body = {"request": {"query": q, "limit": size, "offset": page * size,
                        "sort": {"field": "date", "direction": "desc"},
                        "location": {"region_id": area_id}}}
                specs.append((f"{city} {q} page {page + 1}", "POST", search_url, {"json": body}))
    results = _board_fetch(specs, c, state, "rabota")
    out = []
    for spec in specs:
        r = results.get(spec[0])
        if r is None: continue
        try:
            rows = ((r.json().get("response") or {}).get("vacancies") or [])
        except (ValueError, AttributeError, TypeError):
            print(f"[rabota] {spec[0]}: не удалось разобрать JSON")
            continue
        got = [item for row in rows if (item := _rabota_item(row))]
        print(f"[rabota] {spec[0]}: {len(got)} карточек")
        out += got
    return out

def _zarplata_item(row):
    ident, title = str(row.get("id") or ""), (row.get("name") or row.get("title") or "").strip()
    if not ident or not title: return None
    salary = row.get("salary") or {}
    address = row.get("address") or {}
    place = address.get("raw", "") if isinstance(address, dict) else str(address)
    company = (row.get("employer") or {}).get("name", "")
    url = row.get("alternate_url") or f"https://www.zarplata.ru/vacancy/card/id{ident}"
    snippet = row.get("snippet") or {}
    text = " ".join(x for x in (snippet.get("requirement"), snippet.get("responsibility"),
                                 row.get("description")) if isinstance(x, str))
    return _item("zarplata", ident, title, url, text, _salary(salary), company, place,
                 _ts(row.get("published_at") or row.get("created_at")))

def zarplata(cfg, state):
    c = cfg["sources"].get("zarplata") or {}
    if not c.get("enabled"): return []
    now, key = int(time.time()), "zarplata_try_ts"
    gap = int(c.get("min_gap_min", 60)) * 60
    if now - int(state.get(key, 0)) < gap: return []
    state[key] = now
    base = c.get("url", "https://api.zarplata.ru/vacancies")
    queries = c.get("queries") or ["няня", "гувернантка", "гувернер"]
    areas = c.get("area_ids") or [53, 1]
    pages = max(1, int(c.get("pages", 1)))
    size = max(1, int(c.get("page_size", 20)))
    specs = []
    for area in areas:
        for q in queries:
            for page in range(pages):
                specs.append((f"area {area} {q} page {page + 1}", "GET", base,
                              {"params": {"text": q, "area": area, "page": page,
                                          "per_page": size}}))
    results = _board_fetch(specs, c, state, "zarplata")
    out = []
    for spec in specs:
        r = results.get(spec[0])
        if r is None: continue
        try: rows = r.json().get("items") or []
        except (ValueError, AttributeError, TypeError):
            print(f"[zarplata] {spec[0]}: не удалось разобрать JSON")
            continue
        got = [item for row in rows if (item := _zarplata_item(row))]
        print(f"[zarplata] {spec[0]}: {len(got)} карточек")
        out += got
    return out

def joblab(cfg, state):
    c = cfg["sources"].get("joblab") or {}
    if not c.get("enabled"): return []
    now, key = int(time.time()), "joblab_try_ts"
    gap = int(c.get("min_gap_min", 60)) * 60
    if now - int(state.get(key, 0)) < gap: return []
    state[key] = now
    base = c.get("url", "https://joblab.ru/search.php")
    queries = c.get("queries") or ["няня", "гувернантка", "гувернер"]
    pages = max(1, int(c.get("pages", 1)))
    region = c.get("region_id")
    allowed = c.get("allow_geo") or []
    specs = []
    for q in queries:
        for page in range(1, pages + 1):
            params = {"r": "vac", "view": "short", "srtext": q,
                      "maxThread": 90, "page": page, "submit": 1}
            if region is not None: params["srregion"] = region
            specs.append((f"{q} page {page}", "GET", base, {"params": params}))
    results = _board_fetch(specs, c, state, "joblab")
    out = []
    for spec in specs:
        r = results.get(spec[0])
        if r is None: continue
        got = _job_board_html(r.text, "joblab", r.url,
                              re.compile(r"/(?:vacancy|vakansii?)/", re.I),
                              ("p.prof",), allowed)
        print(f"[joblab] {spec[0]}: {len(got)} карточек")
        out += got
    return out

def _sevenhands_jsonld(page, base_url):
    soup = BeautifulSoup(page, "html.parser")
    out, seen = [], set()

    def visit(obj):
        if isinstance(obj, list):
            for value in obj: visit(value)
        elif isinstance(obj, dict):
            types = obj.get("@type", [])
            if isinstance(types, str): types = [types]
            if any("jobposting" in str(t).lower() for t in types):
                title = obj.get("title") or obj.get("name") or ""
                url = urljoin(base_url, obj.get("url") or "")
                if title and url and url not in seen:
                    seen.add(url)
                    ident = obj.get("identifier") or {}
                    if isinstance(ident, dict): ident = ident.get("value") or ident.get("name") or ""
                    employer = obj.get("hiringOrganization") or {}
                    company = employer.get("name", "") if isinstance(employer, dict) else str(employer)
                    location = obj.get("jobLocation") or {}
                    if isinstance(location, list): location = location[0] if location else {}
                    address = location.get("address") or {} if isinstance(location, dict) else {}
                    place = (address.get("addressLocality") or address.get("addressRegion") or ""
                             if isinstance(address, dict) else "")
                    salary = obj.get("baseSalary") or {}
                    if isinstance(salary, dict):
                        value = salary.get("value") or {}
                        if isinstance(value, dict):
                            salary = _salary({"from": value.get("minValue"),
                                              "to": value.get("maxValue"),
                                              "currency": salary.get("currency")})
                        else:
                            salary = str(value)
                    else:
                        salary = str(salary)
                    text = BeautifulSoup(str(obj.get("description") or ""), "html.parser").get_text(" ", strip=True)
                    out.append(_item("sevenhands", ident or hashlib.sha1(url.encode()).hexdigest()[:16],
                                     title, url, text, salary, company, place,
                                     _ts(obj.get("datePosted") or obj.get("datePublished"))))
            for value in obj.values():
                visit(value)

    for script in soup.select('script[type="application/ld+json"]'):
        try: visit(json.loads(script.string or script.get_text()))
        except (ValueError, TypeError): continue
    return out

def _sevenhands_card(anchor, href_re, base_url):
    card = anchor.find_parent(
        lambda tag: tag.name and tag.has_attr("class")
        and any(name == "v21-user-card" or name == "js-catalog-item"
                for name in tag.get("class", [])))
    if card:
        return card
    node, best = anchor, anchor.parent or anchor
    for _ in range(7):
        parent = node.parent
        if parent is None or parent.name in ("body", "html"): break
        node = parent
        classes = set(node.get("class") or [])
        if "js-catalog-item" in classes or "v21-user-card" in classes:
            return node
        links = [a for a in node.find_all("a", href=True)
                 if href_re.search(urlparse(urljoin(base_url, a["href"])).path)]
        if len(links) > 1: break
        text = node.get_text(" ", strip=True)
        if len(text) >= 35:
            best = node
            if len(text) > 1800: break
    return best

def _sevenhands_detail(page):
    soup = BeautifulSoup(page, "html.parser")
    title_el = soup.select_one("h1")
    title = title_el.get_text(" ", strip=True) if title_el else ""
    title = re.sub(r"^\s*Вакансия:\s*", "", title, flags=re.I)

    profile = soup.select_one("#about_vacancy")
    description = ""
    if profile:
        for entry in profile.select(".v21-profile-personal__entry"):
            caption = entry.select_one(".v21-profile-personal__caption")
            if caption and caption.get_text(" ", strip=True).lower() == "подробнее":
                data = entry.select_one(".v21-profile-personal__text, .profile-personal__data")
                if data:
                    description = data.get_text("\n", strip=True)
                break

    details = []
    for section in soup.select(".v21-profile-personal"):
        for entry in section.select(".v21-profile-personal__entry"):
            caption_el = entry.select_one(".v21-profile-personal__caption, .profile-personal__caption")
            data_el = entry.select_one(".v21-profile-personal__text, .profile-personal__data")
            if not caption_el or not data_el: continue
            caption = " ".join(caption_el.get_text(" ", strip=True).split()).rstrip(":")
            value = " ".join(data_el.get_text(" ", strip=True).split())
            if not caption or not value or caption.lower() == "подробнее": continue
            if value not in [v for _, v in details]:
                details.append((caption, value))

    salary = ""
    for caption in soup.select(".v21-user-card__caption, .profile-personal__caption"):
        if "оплата" not in caption.get_text(" ", strip=True).lower(): continue
        parent = caption.parent
        data = parent.select_one(".profile-personal__data, strong")
        if data:
            salary = data.get_text(" ", strip=True)
            break

    place = ""
    for el in soup.select(".v21-user-card__info-item"):
        text = el.get_text(" ", strip=True)
        if "краснодар" in text.lower():
            place = text
            break

    text_parts = []
    if description: text_parts.append(description)
    text_parts.extend(f"{label}: {value}" for label, value in details
                      if label.lower() not in ("оплата",))
    return {"title": title, "text": "\n".join(text_parts),
            "salary": salary, "place": place}

def _sevenhands_parse(page, base_url):
    out = _sevenhands_jsonld(page, base_url)
    seen = {item["url"] for item in out}
    soup = BeautifulSoup(page, "html.parser")
    href_re = re.compile(r"/(?:krasnodar/)?poisk-raboty/nyanya/\d+(?:/|$)", re.I)
    for anchor in list(soup.find_all("a", href=True)):
        url = urljoin(base_url, anchor["href"].split("#")[0])
        if url in seen or url.rstrip("/") == base_url.rstrip("/"): continue
        if not href_re.search(urlparse(url).path): continue
        card = _sevenhands_card(anchor, href_re, base_url)
        heading = card.select_one("h2.v21-user-card__name, .v21-user-card__name, h2")
        title = heading.get_text(" ", strip=True) if heading else anchor.get_text(" ", strip=True)
        title = re.sub(r"^\s*Вакансия:\s*", "", title, flags=re.I)
        if len(title) < 3 or title.lower() == "подробнее": continue
        summary = card.select_one(".js-crop-text, .v21-user-card__personal--desc")
        if summary:
            summary_copy = BeautifulSoup(str(summary), "html.parser")
            for link in summary_copy.select("a"):
                link.decompose()
            text = summary_copy.get_text(" ", strip=True)
        else:
            text = card.get_text(" ", strip=True)
        if len(text) < 20: text = title
        if len(text) > 2000: text = anchor.parent.get_text(" ", strip=True)
        ident_match = re.search(r"/(\d{4,})(?:/|$)", urlparse(url).path)
        ident = ident_match.group(1) if ident_match else hashlib.sha1(url.encode()).hexdigest()[:16]
        salary = ""
        for caption in card.select(".v21-user-card__caption, .profile-personal__caption"):
            if "оплата" not in caption.get_text(" ", strip=True).lower(): continue
            parent = caption.parent
            data = parent.select_one(".profile-personal__data, strong")
            if data:
                salary = data.get_text(" ", strip=True)
                break
        if not salary:
            salary_match = re.search(r"(?:от|до)?\s*\d[\d\s]*(?:₽|руб\.?)(?:\s*/\s*[а-яё]+)?(?:\s*[-–—]\s*\d[\d\s]*(?:₽|руб\.?))?", text, re.I)
            salary = salary_match.group(0) if salary_match else ""
        time_el = card.select_one("time[datetime]")
        ts = _ts(time_el.get("datetime")) if time_el else 0
        out.append(_item("sevenhands", ident, title, url, text=text[:1600],
                         salary=salary, place="Краснодар", ts=ts))
        seen.add(url)
    return out

def sevenhands(cfg, state):
    c = cfg["sources"].get("sevenhands") or {}
    if not c.get("enabled"): return []
    now, key = int(time.time()), "sevenhands_try_ts"
    gap = int(c.get("min_gap_min", 30)) * 60
    if now - int(state.get(key, 0)) < gap: return []
    state[key] = now
    urls = c.get("urls") or ["https://7hands.com/krasnodar/poisk-raboty/nyanya"]
    specs = [(url, "GET", url, {}) for url in urls]
    pages = _board_fetch(specs, c, state, "sevenhands")
    out = []
    for key, _, url, _ in specs:
        r = pages.get(key)
        if r is None: continue
        got = _sevenhands_parse(r.text, r.url or url)
        print(f"[sevenhands] {url}: {len(got)} вакансий")
        out += got

    detail_limit = max(0, int(c.get("detail_limit", 10)))
    seen = state.get("seen") or {}
    fresh_urls = [item["url"] for item in out if f'sevenhands:{item["id"]}' not in seen]
    detail_urls = list(dict.fromkeys(fresh_urls))[:detail_limit]
    detail_specs = [(url, "GET", url, {}) for url in detail_urls]
    details = _board_fetch(detail_specs, c, state, "sevenhands")
    detail_ok = 0
    for item in out:
        r = details.get(item["url"])
        if r is None: continue
        detail = _sevenhands_detail(r.text)
        if detail["title"]: item["title"] = detail["title"][:200]
        if detail["text"]: item["text"] = detail["text"][:1600]
        if detail["salary"]: item["salary"] = detail["salary"][:120]
        if detail["place"]: item["place"] = detail["place"][:120]
        detail_ok += 1
    if detail_urls:
        print(f"[sevenhands] подробных карточек: {detail_ok}/{len(detail_urls)}")
    return out

# ── hh.ru: HTML-выдача (API без токена закрыт с апреля 2026) ──────────
HH_IMP = "chrome"
HH_STATE_RE = re.compile(r'<template[^>]*id="HH-Lux-InitialState"[^>]*>(.*?)</template>', re.S)

def _xray_startup_log(log):
    log.flush()
    log.seek(0)
    lines = log.read().splitlines()[-12:]
    if not lines:
        return
    details = "\n".join(lines)
    details = re.sub(
        r"(?i)\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
        "[redacted-id]",
        details,
    )
    print(f"[xray] вывод при запуске:\n{details[:2000]}")

def _wait_port(port, proc, log, timeout=6.0):
    end = time.time() + timeout
    while time.time() < end:
        if proc.poll() is not None:
            print(f"[xray] процесс завершился до открытия порта (код {proc.returncode})")
            _xray_startup_log(log)
            return False
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.2)
    print(f"[xray] порт {port} не открылся за {timeout:g} с")
    _xray_startup_log(log)
    return False

def _find_vacancies(obj, depth=0):
    if depth > 6: return None
    if isinstance(obj, dict):
        v = obj.get("vacancies")
        if isinstance(v, list) and v and isinstance(v[0], dict) and ("vacancyId" in v[0] or "name" in v[0]):
            return v
        for x in obj.values():
            r = _find_vacancies(x, depth + 1)
            if r: return r
    elif isinstance(obj, list):
        for x in obj[:50]:
            r = _find_vacancies(x, depth + 1)
            if r: return r
    return None

def _hh_comp(c):
    if not isinstance(c, dict) or c.get("noCompensation"): return ""
    lo, hi = c.get("from"), c.get("to")
    cur = {"RUR": "₽", "RUB": "₽"}.get(c.get("currencyCode"), c.get("currencyCode") or "")
    parts = []
    if lo: parts.append(f"от {lo}")
    if hi: parts.append(f"до {hi}")
    return (" ".join(parts) + " " + cur).strip() if parts else ""

def _hh_ts(v):
    t = v.get("publicationTime") or v.get("creationTime") or {}
    if isinstance(t, dict):
        return int(t.get("@timestamp") or 0) or _ts(t.get("$"))
    return _ts(t)

_HH_SRC = ""

def _hh_state(page):
    m = HH_STATE_RE.search(page)
    if not m: return None
    try:
        return json.loads(_html.unescape(m.group(1)))
    except Exception:
        return None

def _hh_parse_state(page):
    global _HH_SRC
    data = _hh_state(page)
    if data is None: return None
    vac = (data.get("vacancySearchResult") or {}).get("vacancies")
    _HH_SRC = "vsr"
    if not vac:
        vac = _find_vacancies(data)
        _HH_SRC = "find"
    if vac is None: return None
    out = []
    for v in vac:
        vid = v.get("vacancyId") or v.get("id")
        if not vid: continue
        link = ((v.get("links") or {}).get("desktop")) or f"https://hh.ru/vacancy/{vid}"
        sn = v.get("snippet")
        parts = [x for x in (sn.values() if isinstance(sn, dict) else []) if isinstance(x, str) and x]
        for k in ("description", "shortDescription", "workSchedule"):
            if isinstance(v.get(k), str) and v.get(k): parts.append(v[k])
        out.append(_item("hh", vid, v.get("name", ""), link, " ".join(parts), _hh_comp(v.get("compensation")),
                         (v.get("company") or {}).get("name", ""),
                         (v.get("area") or {}).get("name", ""), _hh_ts(v)))
    return out

def _find_str(obj, key, minlen=40, depth=0):
    if depth > 8: return None
    if isinstance(obj, dict):
        v = obj.get(key)
        if isinstance(v, str) and len(v) >= minlen: return v
        for x in obj.values():
            r = _find_str(x, key, minlen, depth + 1)
            if r: return r
    elif isinstance(obj, list):
        for x in obj[:50]:
            r = _find_str(x, key, minlen, depth + 1)
            if r: return r
    return None

def _hh_description(vid):
    r = _hh_get(f"https://hh.ru/vacancy/{vid}", None, 25)
    if r.status_code != 200: return None
    data = _hh_state(r.text)
    d = _find_str(data, "description") if data else None
    if d:
        return re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", " ", d))).strip()
    e = BeautifulSoup(r.text, "html.parser").select_one('[data-qa="vacancy-description"]')
    return e.get_text(" ", strip=True) if e else None

def _hh_parse_cards(page):
    soup = BeautifulSoup(page, "html.parser")
    cards = soup.select('[data-qa="vacancy-serp__vacancy"]')
    if not cards: return None
    out = []
    for cd in cards:
        a = cd.select_one('[data-qa="serp-item__title"]') or cd.select_one("a[href*='/vacancy/']")
        if not a: continue
        href = a.get("href", "")
        m = re.search(r"/vacancy/(\d+)", href)
        if not m: continue
        def tx(sel):
            e = cd.select_one(sel)
            return e.get_text(" ", strip=True) if e else ""
        out.append(_item("hh", m.group(1), a.get_text(" ", strip=True),
                         "https://hh.ru/vacancy/" + m.group(1),
                         " ".join(x.get_text(" ", strip=True) for x in cd.select('[data-qa^="vacancy-serp__vacancy_snippet"]')),
                         tx('[data-qa="vacancy-serp__vacancy-compensation"]'),
                         tx('[data-qa="vacancy-serp__vacancy-employer"]'),
                         tx('[data-qa="vacancy-serp__vacancy-address"]'), 0))
    return out

def _hh_parse(page):
    r = _hh_parse_state(page)
    return r if r is not None else _hh_parse_cards(page)

def _hh_get(url, proxies=None, timeout=30):
    from curl_cffi import requests as cq
    s = cq.Session(impersonate=HH_IMP)
    s.headers.update({"Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8"})
    cookies = os.environ.get("HH_COOKIES")
    if cookies: s.headers.update({"Cookie": cookies})
    return s.get(url, timeout=timeout, proxies=proxies)

def _hh_try(url, label, proxies=None):
    try:
        r = _hh_get(url, proxies)
    except Exception as e:
        print(f"[hh] {label}: {type(e).__name__}: {str(e)[:100]}")
        return None
    if r.status_code != 200:
        print(f"[hh] {label}: {r.status_code} | {r.text[:120]!r}")
        return None
    out = _hh_parse(r.text)
    if out is None:
        t = re.search(r"<title>(.*?)</title>", r.text, re.S)
        cap = "captcha" in r.text.lower() or "antibot" in r.text.lower()
        print(f"[hh] {label}: 200, но выдача не разобрана (html {len(r.text)} б, "
              f"title={(t.group(1).strip()[:60] if t else None)!r}, капча={cap})")
    return out

def _hh_fill_text(items, cfg, state, limit=12):
    seen = state.get("seen") or {}
    inc = [k.lower().replace("ё", "е") for k in (cfg.get("filters") or {}).get("include_any", [])]
    todo, ids = [], set()
    for i in items:
        if i["text"] or i["id"] in ids or f'hh:{i["id"]}' in seen: continue
        t = i["title"].lower().replace("ё", "е")
        if inc and not any(k in t for k in inc): continue
        ids.add(i["id"]); todo.append(i)
    got = fail = 0
    for i in todo[:limit]:
        try:
            d = _hh_description(i["id"])
        except Exception as e:
            print(f"[hh] описание {i['id']}: {type(e).__name__}: {str(e)[:80]}")
            fail += 1
            if fail >= 2: break
            continue
        if d:
            for j in items:
                if j["id"] == i["id"]: j["text"] = d[:600]
            got += 1
        else:
            fail += 1
            if fail >= 2: break
        time.sleep(1)
    if todo: print(f"[hh] описаний: {got} из {min(len(todo), limit)}")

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

    area = state.get("hh_area") or c.get("area_id") or 53  # 53 = Краснодар
    days = int(c.get("days", 3))
    field = (c.get("search_field") or "").strip()
    max_pages = max(1, int(c.get("pages", 2)))

    def url_for(q, page=0):
        parts = ["text=" + requests.utils.quote(q), f"area={area}",
                 "order_by=publication_time", f"search_period={days}",
                 "items_on_page=50"]
        if field: parts.append("search_field=" + field)
        if page: parts.append(f"page={page}")
        return "https://hh.ru/search/vacancy?" + "&".join(parts)

    out, pending, ids = [], [], set()
    for q in queries:
        failed = False
        for p in range(max_pages):
            items = _hh_try(url_for(q, p), f"{q} стр.{p}")
            if items is None:
                if p == 0: failed = True
                break
            new = [i for i in items if i["id"] not in ids]
            print(f"[hh] {q} стр.{p}: {len(items)} всего, {len(new)} новых "
                  f"[{_HH_SRC or 'cards'}] ids={[i['id'] for i in new[:3]]}")
            if not new: break
            ids.update(i["id"] for i in new)
            out += new
            if p + 1 < max_pages: time.sleep(1)
        if failed: pending.append(q)
        time.sleep(1)

    _hh_fill_text(out, cfg, state)

    if not pending or not c.get("vless_enabled"):
        if pending: print(f"[hh] не удалось получить: {', '.join(pending)}")
        return out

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
        xray_log = tempfile.TemporaryFile(mode="w+t", encoding="utf-8")
        try:
            with open("xr/c.json", "w") as f:
                json.dump(node["conf"], f)
            proc = subprocess.Popen(["xr/xray", "run", "-c", "xr/c.json"],
                                    stdout=xray_log, stderr=subprocess.STDOUT, text=True)
            if not _wait_port(10808, proc, xray_log):
                continue
            for q in list(pending):
                items = _hh_try(url_for(q), f"{q} через {node['key']}", proxies)
                if items is None:
                    break
                new = [i for i in items if i["id"] not in ids]
                print(f"[hh] {q}: {len(new)} новых через {node['key']}")
                ids.update(i["id"] for i in new)
                out += new
                pending.remove(q)
                state["hh_node"] = node["key"]
                time.sleep(1)
        except Exception as e:
            print(f"[hh] узел {node['key']}: {type(e).__name__}: {str(e)[:100]}")
        finally:
            try:
                if proc:
                    proc.terminate()
                    try: proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
            finally:
                xray_log.close()
        if not pending or state.get("hh_node") == node["key"]:
            break

    if pending:
        print(f"[hh] не удалось получить: {', '.join(pending)}")
    return out
