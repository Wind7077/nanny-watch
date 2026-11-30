import json, time

KEY = "af0deccbgcgidddjgnvljitntccdduijhdinfgjgfjir"
SEARCH = "https://www.avito.ru/krasnodar/vakansii?q=%D0%BD%D1%8F%D0%BD%D1%8F&s=104"

def show(name, r):
    body = r.text
    print(f"=== {name}: {r.status_code}  len={len(body)}")
    print("HEAD:", " ".join(body[:250].split()))
    try:
        j = r.json()
        print("JSON keys:", list(j)[:12])
        res = j.get("result") if isinstance(j.get("result"), dict) else {}
        if res:
            print("result keys:", list(res)[:12])
            items = res.get("items") or res.get("list") or []
            print("ITEMS:", len(items))
            if items:
                print("FIRST:", json.dumps(items[0], ensure_ascii=False)[:700])
    except Exception:
        for m in ("__initialData__", "data-state", "beduin", "captcha", "Доступ ограничен", "firewall"):
            if m in body: print("marker:", m)
    print()

import requests
try:
    show("A requests HTML (baseline)", requests.get(SEARCH, headers={"User-Agent": "Mozilla/5.0"}, timeout=25))
except Exception as e:
    print("A ERR", type(e).__name__, e)
time.sleep(3)

try:
    from curl_cffi import requests as cq
except ImportError as e:
    cq = None
    print("curl_cffi недоступен:", e)

if cq:
    for imp in ("safari180_ios", "chrome"):
        try:
            show(f"B HTML impersonate={imp}", cq.get(SEARCH, impersonate=imp, timeout=30))
        except Exception as e:
            print("B ERR", imp, type(e).__name__, e)
        time.sleep(3)

    for ver in ("11", "9"):
        try:
            r = cq.get(f"https://m.avito.ru/api/{ver}/items",
                       params={"key": KEY, "query": "няня", "locationId": 637640, "limit": 5},
                       impersonate="safari180_ios", timeout=30)
            show(f"C mobile api/{ver}", r)
        except Exception as e:
            print("C ERR", ver, type(e).__name__, e)
        time.sleep(3)

    try:
        r = cq.get("https://m.avito.ru/api/1/locations",
                   params={"key": KEY, "query": "Краснодар"},
                   impersonate="safari180_ios", timeout=30)
        show("D locations (id Краснодара)", r)
    except Exception as e:
        print("D ERR", type(e).__name__, e)
