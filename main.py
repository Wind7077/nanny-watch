import json, os, re, time, hashlib, sys, html
from pathlib import Path
from datetime import datetime, timezone, timedelta
import yaml
import sources

TZ = timezone(timedelta(hours=3))

def norm_phone(text):
    matches = re.findall(r'[\+]?[78][\s\-\(]*\d{3}[\s\-\)]*\d{3}[\s\-]*\d{2}[\s\-]*\d{2}', text)
    return [m.replace(' ', '').replace('-', '').replace('(', '').replace(')', '') for m in matches]

def card(i):
    badge = "🔥 " if i.get("_score", 0) >= 3 else ""
    
    source_icons = {
        "pomogatel": "🍼 ПОМОГАТЕЛЬ",
        "avito": "🟢 АВИТО",
        "hh": "💼 HH.RU",
        "tg": "📨 TELEGRAM",
        "vk": "💙 VK",
        "mail": "📧 EMAIL",
        "web": "🌐 WEB",
        "inbox": "📥 INBOX"
    }
    
    source_label = source_icons.get(i["source"], f"📋 {i['source'].upper()}")
    
    city = ""
    if "Краснодар" in (i.get("place") or ""):
        city = "<b>КРАСНОДАР</b>"
    elif "Москва" in (i.get("place") or ""):
        city = "<b>МОСКВА</b>"
    elif i.get("place"):
        city = f"<b>{html.escape(i['place'].split(',')[0].upper())}</b>"
    
    meta = " · ".join([source_label, city] if city else [source_label])
    
    L = [f'{badge}<b>{html.escape(i["title"][:180])}</b>']
    L.append(meta)
    
    if i["salary"]:
        L.append(f"💰 {html.escape(i['salary'])}")
    
    phones = norm_phone(i["text"])
    if phones:
        L.append(f"📞 {html.escape(phones[0])}")
    
    if i["company"]:
        L.append(f"🏢 {html.escape(i['company'][:100])}")
    
    if i["place"] and not city:
        L.append(f"📍 {html.escape(i['place'][:100])}")
    
    when = datetime.fromtimestamp(i["ts"], TZ).strftime("%d.%m %H:%M") if i["ts"] else ""
    L.append(f"🕒 {when} · {i['source']}")
    
    if i["text"]:
        L.append(f"<blockquote>{html.escape(i['text'][:400])}</blockquote>")
    
    return "\n".join(L)

def tg_send(text, url=None):
    tok = os.environ.get("TG_BOT_TOKEN")
    if not tok:
        print("[tg_send] нет TG_BOT_TOKEN")
        return False
    
    chats = [c.strip() for c in os.environ.get("TG_CHAT_ID", "").split(",") if c.strip()]
    if not chats:
        print("[tg_send] нет TG_CHAT_ID")
        return False
    
    api = f"https://api.telegram.org/bot{tok}/sendMessage"
    
    for chat in chats:
        data = {
            "chat_id": chat,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": "true"
        }
        
        if url:
            data["reply_markup"] = json.dumps({
                "inline_keyboard": [[{"text": "🔗 Открыть", "url": url}]]
            })
        
        for attempt in range(4):
            try:
                import requests
                r = requests.post(api, data=data, timeout=(10, 30))
                if r.status_code == 429:
                    wait = r.json().get("parameters", {}).get("retry_after", 5)
                    print(f"[tg_send] 429, ждём {wait} с")
                    time.sleep(wait + 1)
                    continue
                if r.ok:
                    break
                print(f"[tg_send] {r.status_code}: {r.text[:200]}")
            except Exception as e:
                print(f"[tg_send] попытка {attempt+1}/4: {type(e).__name__}: {e}")
                if attempt < 3:
                    time.sleep(2 * (attempt + 1))
        time.sleep(0.5)
    
    return True

def save(state, now):
    seen = state["seen"]
    to_del = [k for k, v in seen.items() if v <= now - 45 * 86400]
    for k in to_del:
        del seen[k]
    if len(seen) > 20000:
        state["seen"] = dict(sorted(seen.items(), key=lambda kv: -kv[1])[:20000])
    state["updated"] = datetime.now(TZ).isoformat(timespec="seconds")
    try:
        Path("state.json").write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        print(f"[state] не записался: {type(e).__name__}: {e}")

def main():
    cfg = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
    state = json.loads(Path("state.json").read_text(encoding="utf-8")) if Path("state.json").exists() else {}
    seen = state.setdefault("seen", {})
    now, errors = int(time.time()), []

    fver = cfg["filters"].get("version", 1)
    if state.get("filters_ver") != fver:
        print(f"[reset] версия фильтров {fver} — память очищена")
        seen.clear()
        state["filters_ver"] = fver
        save(state, now)

    try:
        only = os.environ.get("ONLY_SOURCE")
        items = []
        for n in ([only] if only else sources.SOURCES):
            try:
                got = getattr(sources, n)(cfg, state)
                print(f"[{n}] {len(got)}")
                items += got
            except Exception as e:
                errors.append(f"{n}: {type(e).__name__}: {e}")
                print(f"[{n}] ERROR {e}")

        uniq, dupes = {}, 0
        for i in items:
            k = f'{i["source"]}:{i["id"]}'
            if k in uniq:
                dupes += 1
            else:
                uniq[k] = i

        fresh, why, words, already, dropped = [], {}, {}, 0, []
        for k, i in uniq.items():
            fp = f'fp:{i["url"]}' if i.get("url") else None
            if k in seen or (fp and fp in seen):
                already += 1
                continue
            
            reason, hits = sources.check(i, cfg["filters"], now)
            if reason:
                why[reason] = why.get(reason, 0) + 1
                for w in hits:
                    words[w] = words.get(w, 0) + 1
                if reason == "не по теме":
                    dropped.append(f'{i["source"]}: {i["title"][:70]}')
                continue
            
            i["_score"] = sources.score(i, cfg.get("boost", {}))
            fresh.append(i)

        fresh.sort(key=lambda x: (-x["_score"], -x["ts"]))
        first = not seen
        if first:
            fresh = fresh[:3]

        parts = [f"собрано {len(items)}", f"дублей {dupes}", f"уже отправлено {already}"]
        parts += [f"{k}: {v}" for k, v in why.items()]
        parts.append(f"НОВЫХ {len(fresh)}")
        print("[воронка] " + " | ".join(parts))

        if words:
            print("[стоп-слова] " + ", ".join(f"{w}: {n}" for w, n in sorted(words.items(), key=lambda x: -x[1])))
        if dropped:
            print("[не по теме] заголовки отсеянных:")
            for d in dropped[:12]:
                print("   ", d)

        quiet = False
        qh = cfg.get("notify", {}).get("quiet_hours", [])
        if qh and len(qh) == 2:
            h = datetime.now(TZ).hour
            quiet = h >= qh[0] or h < qh[1]

        limit = cfg["notify"].get("max_per_run", 15)
        batch = 15
        sent = 0

        if quiet:
            print(f"тихие часы: {len(fresh)} отложены до 08:00")
            for i in fresh:
                seen[f'{i["source"]}:{i["id"]}'] = now
                if i.get("url"):
                    seen[f'fp:{i["url"]}'] = now
            sent = 0
        else:
            for i in fresh[:limit]:
                if tg_send(card(i), i["url"]):
                    seen[f'{i["source"]}:{i["id"]}'] = now
                    if i.get("url"):
                        seen[f'fp:{i["url"]}'] = now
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
                    f'• <a href="{html.escape(i["url"])}">{html.escape(i["title"][:70])}</a>'
                    for i in chunk
                )
                if tg_send(body):
                    for i in chunk:
                        seen[f'{i["source"]}:{i["id"]}'] = now
                        if i.get("url"):
                            seen[f'fp:{i["url"]}'] = now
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
