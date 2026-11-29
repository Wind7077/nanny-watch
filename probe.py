import re, requests

H = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
     "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
     "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8"}

URLS = {
    "pomogatel":     "https://pomogatel.ru/vakansii/nyanya/krasnodar/",
    "pomogatel_gmr": "https://pomogatel.ru/vakansii/nyanya/krasnodar/v_rajone_gmr/",
    "avito":         "https://www.avito.ru/krasnodar/vakansii?q=%D0%BD%D1%8F%D0%BD%D1%8F",
    "hh_api":        "https://api.hh.ru/vacancies?text=%D0%BD%D1%8F%D0%BD%D1%8F&per_page=1",
    "trudvsem":      "https://opendata.trudvsem.ru/api/v1/vacancies?text=%D0%BD%D1%8F%D0%BD%D1%8F&limit=3",
    "vk":            "https://api.vk.com/method/utils.resolveScreenName?screen_name=durov&v=5.199",
    "rabota":        "https://krasnodar.rabota.ru/vacancy/?query=%D0%BD%D1%8F%D0%BD%D1%8F",
}

for name, u in URLS.items():
    try:
        r = requests.get(u, headers=H, timeout=25)
        print(f"=== {name}: {r.status_code}  len={len(r.text)}")
        if name.startswith("pomogatel") and r.ok:
            links = [l for l in re.findall(r'href="([^"]+)"', r.text) if re.search(r"\d{4,}", l)][:12]
            print("LINKS:", links)
            i = r.text.find("Оплата")
            print("HTML:", r.text[max(0, i - 2000):i + 300])
    except Exception as e:
        print(f"=== {name}: ERR {type(e).__name__}: {e}")
