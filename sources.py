import os, re, json, time, hashlib, imaplib, email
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
                if not tail.isdigit(): continue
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


# ── Авито: один запрос за прогон по кругу, город из ссылки ──────────────
def avito(cfg, state):
    c = cfg["sources"].get("avito") or {}
    if not c.get("enabled"): return []
    urls = c.get("urls") or []
    if not urls: return []
    from curl_cffi import requests as cq
    names = c.get("city_names") or {}
    marker = "window.__initialData__ = "
    n = int(state.get("avito_rot", 0)) % len(urls
