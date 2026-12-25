import json, os, re, time, html, hashlib
from datetime import datetime, timezone, timedelta
from pathlib import Path
import yaml, requests
import sources

STATE, TZ = Path("state.json"), timezone(timedelta(hours=3))
PHONE = re.compile("(?:[+]7|8)[ ()-]*[0-9]{3}[ ()-]*[0-9]{3}[ -]*[0-9]{2}[ -]*[0-9]{2}")
SRC_NAME = {"avito": "AVITO", "hh": "HH.RU", "pomogatel": "POMOGATEL.RU",
            "nashanyanya": "НАШАНЯНЯ.РУ", "washanyanya": "ВАША НЯНЯ · TG",
            "superjob": "SUPERJOB", "rabota": "РАБОТА.РУ",
            "zarplata": "ЗАРПЛАТА.РУ", "joblab": "JOBLAB",
            "sevenhands": "7HANDS",
            "tg": "TELEGRAM", "vk": "VK", "mail": "ПОЧТА", "web": "WEB", "inbox": "INBOX"}
SOURCES = ["pomogatel", "nashanyanya", "washanyanya", "avito",
           "superjob", "rabota", "zarplata", "joblab", "sevenhands",
           "tg", "vk", "mail", "web", "inbox", "hh"]

# у канальных источников телефон — это менеджер агентства, а не работодатель:
# один номер на десятки вакансий, дедуп по нему убил бы весь источник
FP_SKIP = {"tg", "washanyanya"}

def norm(s):
    return " ".join((s or "").lower().replace("ё", "е").split())

def key(i):
    return f'{i["source"]}:{i["id"]}'

def phones(i):
    out = []
    for f in PHONE.findall(i["title"] + " " + i["text"]):
        d = "".join(ch for ch in f if ch.isdigit())
        if len(d) == 11: out.append("+7" + d[1:])
    return list(dict.fromkeys(out))

def fp(i):
    if i["source"] in FP_SKIP: return None
    p = phones(i)
    return "fp:" + p[0] if p else None

def check(i, f, now):
    t = norm(i["title"] + " " + i["text"] + " " + i["company"])
    inc = [norm(k) for k in f.get("include_any", [])]
    exc = [norm(k) for k in f.get("exclude_any", [])]
    if inc and not any(k in t for k in inc):
        return "не по теме", []
    hits = [k for k in exc if k in t]
    if hits:
        return "стоп-слова", hits
    if f.get("exclude_agency") and any(k in t for k in ("агентств", "кадров", "подбор персонал", "от рекрутера")):
        return "агентство", []
    if i["ts"] and now - i["ts"] > f.get("max_age_days", 21) * 86400:
        return "старше срока", []
    return "", []

def score(i, b):
    t = norm(i["title"] + " " + i["text"] + " " + i["place"] + " " + i["company"])
    s = 0
    if any(norm(k) in t for k in b.get("districts", [])): s += 2
    s += sum(1 for k in b.get("plus", []) if norm(k) in t)
    s -= sum(3 for k in b.get("minus", []) if norm(k) in t)
    if re.search("[0-9]{3,}", t): s += 1
    return s

def card(i):
    badge = "🔥 " if i.get("_score", 0) >= 3 else ""
    L = [f'📌 <b>{html.escape(SRC_NAME.get(i["source"], i["source"].upper()))}</b>',
         f'{badge}🍼 <b>{html.escape(i["title"][:180])}</b>']
    if i["salary"]: L.append("💰 " + html.escape(i["salary"]))
    ph = phones(i)
    if ph: L.append("📞 " + "  ".join(ph))
    meta = " · ".join(x for x in (i["company"], i["place"]) if x)
    if meta: L.append("🏠 " + html.escape(meta))
    when = datetime.fromtimestamp(i["ts"], TZ).strftime("%d.%m %H:%M") if i["ts"] else ""
    if when: L.append("🕒 " + when)
    if i["text"] and norm(i["text"]) != norm(i["title"]):
        text_limit = 1200 if i["source"] == "sevenhands" else 400
        L.append("<blockquote>" + html.escape(i["text"][:text_limit]) + "</blockquote>")
    return "\n".join(L)

def tg_send(text, url=None):
    tok = os.environ.get("TG_BOT_TOKEN")
    if not tok:
        print("[tg_send] нет TG_BOT_TOKEN"); return False
    chats = [c.strip() for c in os.environ.get("TG_CHAT_ID", "").split(",") if c.strip()]
    api = f"https://api.telegram.org/bot{tok}/sendMessage"
    ok_any = False
    for chat in chats:
        data = {"chat_id": chat, "text": text[:4000], "parse_mode": "HTML",
                "disable_web_page_preview": "true"}
        if url:
            data["reply_markup"] = json.dumps({"inline_keyboard": [[{"text": "🔗 Открыть", "url": url}]]})
        for attempt in range(4):
            try:
                r = requests.post(api, data=data, timeout=(10, 30))
            except requests.RequestException as e:
                print(f"[tg_send] сеть: {type(e).__name__}, попытка {attempt + 1}/4")
                time.sleep(2 * (attempt + 1))
                continue
            if r.status_code == 429:
                wait = r.json().get("parameters", {}).get("retry_after", 5)
                print(f"[tg_send] 429, ждём {wait} с")
                time.sleep(wait + 1)
                continue
            if r.ok:
                ok_any = True
            else:
                print("[tg_send]", r.status_code, r.text[:150])
            break
        time.sleep(0.5)
    return ok_any

def save(state, now):
    seen = state.setdefault("seen", {})
    for k in list(seen):
        if seen[k] <= now - 45 * 86400:
            del seen[k]
    if len(seen) > 20000:
        keep = dict(sorted(seen.items(), key=lambda kv: -kv[1])[:20000])
        seen.clear()
        seen.update(keep)
    state["updated"] = datetime.now(TZ).isoformat(timespec="seconds")
    try:
        STATE.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        print("[state] не записался:", type(e).__name__, e)

def main():
    cfg = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    seen = state.setdefault("seen", {})
    first = not seen and not state.get("filters_ver")
    now, errors = int(time.time()), []

    fver = cfg["filters"].get("version", 1)
    if state.get("filters_ver") != fver:
        print(f"[reset] версия фильтров {fver} — память очищена")
        seen.clear()
        state["filters_ver"] = fver
        save(state, now)

    try:
        only = os.environ.get("ONLY_SOURCE")
        if only:
            # ручной прогон одного источника — всегда принудительно, без троттлинга
            for k in ("nn_try_ts", "wa_try_ts", "avito_try_ts", "hh_try_ts",
                      "superjob_try_ts", "rabota_try_ts", "zarplata_try_ts", "joblab_try_ts",
                      "sevenhands_try_ts"):
                state.pop(k, None)
            print(f"[probe] только {only}, троттлинг сброшен")
        items = []
        source_list = [only] if only else SOURCES
        for n in source_list:
            try:
                got = getattr(sources, n)(cfg, state)
                print(f"[{n}] {len(got)}")
                items += got
            except Exception as e:
                errors.append(f"{n}: {type(e).__name__}: {e}")
                print(f"[{n}] ERROR {e}")

        uniq, dupes = {}, 0
        for i in items:
            k = key(i)
            if k in uniq: dupes += 1
            else: uniq[k] = i

        dbg = int(os.environ.get("DEBUG_CARDS") or 0)
        if dbg:
            for i in list(uniq.values())[:dbg]:
                print("=" * 60)
                print(card(i))
            print("=" * 60)

        fresh, why, words, already, dropped = [], {}, {}, 0, []
        for k, i in uniq.items():
            f = fp(i)
            if k in seen or (f and f in seen):
                already += 1
                continue
            reason, hits = check(i, cfg["filters"], now)
            if reason:
                why[reason] = why.get(reason, 0) + 1
                for w in hits: words[w] = words.get(w, 0) + 1
                if reason == "не по теме":
                    dropped.append(f'{i["source"]}: {i["title"][:70]}')
                continue
            i["_score"] = score(i, cfg.get("boost", {}))
            fresh.append(i)
        fresh.sort(key=lambda x: (-x["_score"], -x["ts"]))
        if first: fresh = fresh[:3]

        parts = [f"собрано {len(items)}", f"дублей {dupes}", f"уже отправлено {already}"]
        parts += [f"{k}: {v}" for k, v in why.items()]
        parts.append(f"НОВЫХ {len(fresh)}")
        print("[воронка] " + " | ".join(parts))
        if words:
            print("[стоп-слова] " + ", ".join(f"{w}: {n}" for w, n in sorted(words.items(), key=lambda x: -x[1])))
        if dropped:
            print("[не по теме] заголовки отсеянных:")
            for d in dropped[:12]: print("   ", d)

        q = cfg["notify"].get("quiet_hours")
        h = datetime.now(TZ).hour
        quiet = bool(q) and (h >= q[0] or h < q[1])
        limit = cfg["notify"].get("max_per_run", 15)
        batch = 15
        sent = 0

        if quiet:
            print(f"тихие часы: {len(fresh)} отложены до 08:00")
            for i in fresh:
                seen[key(i)] = now
                if fp(i): seen[fp(i)] = now
            sent = 0
        else:
            for i in fresh[:limit]:
                if tg_send(card(i), i["url"]):
                    seen[key(i)] = now
                    if fp(i): seen[fp(i)] = now
                    sent += 1
                    save(state, now)
                else:
                    print("[tg] отправка не удалась — останавливаюсь, остаток уйдёт в следующий прогон")
                    break
                time.sleep(1.5)

            rest = fresh[sent:]
            if rest and sent:
                chunk = rest[:batch]
                body = f"📦 Ещё {len(rest)} (в списке {len(chunk)}):\n"
                body += "\n".join(
                    f'• <b>{html.escape(SRC_NAME.get(i["source"], i["source"].upper()))}</b> · <a href="{html.escape(i["url"])}">{html.escape(i["title"][:70])}</a>'
                    for i in chunk
                )
                if tg_send(body):
                    for i in chunk:
                        seen[key(i)] = now
                        if fp(i): seen[fp(i)] = now
                    sent += len(chunk)
                    save(state, now)

        left = len(fresh) - sent
        print(f"отправлено {sent}, на следующий прогон отложено {left}")
        print(f"[state] записей в памяти: {len(seen)}")

        sig = hashlib.sha1("|".join(errors).encode()).hexdigest() if errors else ""
        if errors and state.get("err_sig") != sig:
            tg_send("⚠️ Проблемы с источниками:\n" + html.escape("\n".join(errors))[:800])
        state["err_sig"] = sig
    finally:
        save(state, now)

if __name__ == "__main__":
    main()
