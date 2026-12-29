import re
import unittest
from unittest.mock import patch

import sources
from sources import (
    _avito_sweep, _job_board_html, _rabota_item, _sevenhands_detail, _sevenhands_parse,
    _zarplata_item,
)


class FakeResponse:
    status_code = 200
    url = "https://example.test/search"

    def __init__(self, text="", data=None):
        self.text = text
        self.data = data or {}

    def json(self):
        return self.data


class JobBoardParserTests(unittest.TestCase):
    def test_browser_user_agent_uses_common_chrome_signature(self):
        self.assertRegex(
            sources.BROWSER["User-Agent"],
            r"Windows NT 10\.0; Win64; x64.*Chrome/\d+\.0\.0\.0 Safari/537\.36",
        )

    @patch("sources.requests.get")
    def test_vless_ru_only_keeps_only_explicit_russian_nodes(self, get):
        get.return_value = FakeResponse("\n".join([
            "vless://id@edge.example:443?type=tcp&security=reality&sni=proxy.example.ru&pbk=x#node",
            "vless://id@edge.example:443?type=tcp&security=reality&pbk=x#Russia-Moscow",
            "vless://id@edge.example:443?type=tcp&security=reality&pbk=x#RU-Moscow",
            "vless://id@edge.example:443?type=tcp&security=reality&pbk=x#bypass",
            "vless://id@edge.example:443?type=tcp&security=reality&pbk=x#Belarus",
        ]))

        nodes = sources._vless_nodes("https://example.test/nodes", ru_only=True)

        self.assertEqual(len(nodes), 3)
        self.assertEqual({node["label"] for node in nodes},
                         {"node", "Russia-Moscow", "RU-Moscow"})

    @patch("sources._vless_nodes", return_value=[])
    @patch("sources.requests.request")
    def test_job_board_vless_fallback_requests_ru_only_nodes(self, request, nodes):
        request.return_value = FakeResponse()
        request.return_value.status_code = 403
        spec = ("няня page 1", "GET", "https://www.superjob.ru/search", {})

        sources._board_fetch([spec], {"vless_enabled": True}, {}, "superjob")

        nodes.assert_called_once_with("", ru_only=True)

    @patch("sources.time.sleep")
    @patch("sources._avito_parse", return_value=[])
    def test_avito_sweep_attempts_every_url_and_returns_only_failed_urls(self, parse, sleep):
        urls = [
            "https://www.avito.ru/krasnodar/vakansii?q=nanny",
            "https://www.avito.ru/krasnodar/vakansii?q=governess",
            "https://www.avito.ru/moskva/vakansii?q=nanny",
            "https://www.avito.ru/moskva/vakansii?q=governess",
        ]
        attempted = []

        def fetch(url):
            attempted.append(url)
            if url == urls[1]:
                raise TimeoutError("temporary failure")
            return FakeResponse("<html>listing</html>")

        found, pending = _avito_sweep(urls, fetch, "test", len(urls))

        self.assertEqual(attempted, urls)
        self.assertEqual(found, [])
        self.assertEqual(pending, [urls[1]])
        self.assertEqual(parse.call_count, 3)

    def test_parses_superjob_listing_and_keeps_only_configured_cities(self):
        page = """
        <div data-test="vacancy-item">
          <a href="/vacancy/12345/">Няня-гувернантка</a>
          <div>Краснодар · 70 000 ₽ · Семья ищет няню на полный день</div>
        </div>
        <div data-test="vacancy-item">
          <a href="/vacancy/54321/">Няня</a>
          <div>Сочи · 80 000 ₽ · Требуется няня</div>
        </div>
        """
        items = _job_board_html(
            page, "superjob", "https://www.superjob.ru/vacancy/search/",
            re.compile(r"/vacancy/"),
            ("[data-test='vacancy-item']",), ("Краснодар", "Москва"))

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], "12345")
        self.assertEqual(items[0]["place"], "Краснодар")
        self.assertEqual(items[0]["url"], "https://www.superjob.ru/vacancy/12345/")

    def test_parses_joblab_title_when_details_are_in_parent_row(self):
        page = """
        <table><tr><td><p class="prof"><a href="/vacancy/789/">Гувернантка</a></p>
        <span>Москва · 100 000 руб. · полный день</span></td></tr></table>
        """
        items = _job_board_html(
            page, "joblab", "https://joblab.ru/search.php",
            re.compile(r"/vacancy/"), ("p.prof",), ("Краснодар", "Москва"))

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], "789")
        self.assertEqual(items[0]["place"], "Москва")

    def test_normalizes_rabota_api_vacancy(self):
        item = _rabota_item({
            "id": 321,
            "title": "Няня",
            "description": "<p>Уход за ребенком</p>",
            "company": {"name": "Семья"},
            "places": [{"region": {"name": "Краснодар"}}],
            "salary": {"from": 50000, "to": 70000, "currency": "RUB"},
            "modified_date": "2026-12-24T12:00:00+03:00",
        })

        self.assertEqual(item["url"], "https://www.rabota.ru/vacancy/321/")
        self.assertEqual(item["place"], "Краснодар")
        self.assertIn("Уход за ребенком", item["text"])
        self.assertEqual(item["salary"], "50 000–70 000 ₽")

    def test_normalizes_zarplata_api_vacancy(self):
        item = _zarplata_item({
            "id": 456,
            "name": "Гувернантка",
            "alternate_url": "https://www.zarplata.ru/vacancy/456",
            "address": {"raw": "Москва"},
            "employer": {"name": "Семья"},
            "salary": {"from": 90000, "currency": "RUR"},
            "snippet": {"requirement": "Педагогический опыт"},
        })

        self.assertEqual(item["url"], "https://www.zarplata.ru/vacancy/456")
        self.assertEqual(item["place"], "Москва")
        self.assertEqual(item["salary"], "от 90 000 ₽")
        self.assertIn("Педагогический опыт", item["text"])

    @patch("sources.requests.request")
    def test_superjob_fetches_search_page(self, request):
        request.return_value = FakeResponse("""
        <div data-test="vacancy-item"><a href="/vacancy/12/">Няня</a>
        <span>Краснодар · 50 000 руб.</span></div>
        """)
        items = sources.superjob({"sources": {"superjob": {
            "enabled": True, "min_gap_min": 30, "queries": ["няня"],
            "allow_geo": ["Краснодар"], "vless_enabled": False,
        }}}, {})

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source"], "superjob")

    @patch("curl_cffi.requests.request")
    @patch("sources.requests.request")
    def test_superjob_retries_blocked_page_through_configured_proxy(self, direct, proxied):
        direct.return_value = FakeResponse()
        direct.return_value.status_code = 403
        proxied.return_value = FakeResponse("""
        <div data-test="vacancy-item"><a href="/vacancy/13/">Няня</a>
        <span>Краснодар · 50 000 руб.</span></div>
        """)
        with patch.dict("os.environ", {"AVITO_PROXY": "http://proxy.example:8080"}):
            items = sources.superjob({"sources": {"superjob": {
                "enabled": True, "min_gap_min": 30, "queries": ["няня"],
                "allow_geo": ["Краснодар"], "vless_enabled": False,
            }}}, {})

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], "13")
        self.assertEqual(proxied.call_args.kwargs["impersonate"], "chrome")
        self.assertEqual(proxied.call_args.kwargs["proxies"]["https"],
                         "http://proxy.example:8080")

    @patch("sources.requests.request")
    def test_rabota_resolves_city_then_fetches_api_results(self, request):
        request.side_effect = [
            FakeResponse(data={"response": {"regions": [{"name": "Краснодар", "id": 12}]}}),
            FakeResponse(data={"response": {"vacancies": [{"id": 21, "title": "Няня"}]}}),
        ]
        items = sources.rabota({"sources": {"rabota": {
            "enabled": True, "min_gap_min": 30, "cities": ["Краснодар"],
            "queries": ["няня"], "vless_enabled": False,
        }}}, {})

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["url"], "https://www.rabota.ru/vacancy/21/")
        self.assertEqual(request.call_count, 2)

    @patch("sources.requests.request")
    def test_zarplata_queries_api_directly(self, request):
        request.return_value = FakeResponse(data={"items": [{"id": 31, "name": "Гувернантка"}]})
        items = sources.zarplata({"sources": {"zarplata": {
            "enabled": True, "min_gap_min": 30, "area_ids": [53],
            "queries": ["гувернантка"], "vless_enabled": False,
        }}}, {})

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source"], "zarplata")

    @patch("sources.requests.request")
    def test_joblab_fetches_html_search_page(self, request):
        request.return_value = FakeResponse("""
        <table><tr><td><p class="prof"><a href="/vacancy/45/">Няня</a></p>
        <span>Москва · 60 000 руб.</span></td></tr></table>
        """)
        items = sources.joblab({"sources": {"joblab": {
            "enabled": True, "min_gap_min": 30, "queries": ["няня"],
            "allow_geo": ["Москва"], "vless_enabled": False,
        }}}, {})

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source"], "joblab")

    def test_sevenhands_parses_listing_card_and_keeps_linked_job_details(self):
        page = """
        <div class="v21-user-card">
          <h2><a href="/krasnodar/poisk-raboty/nyanya/146356">
            <span>Вакансия: Няня для девочки 2-х лет</span>
          </a></h2>
          <div class="v21-user-card__info-item"><span>Краснодар</span></div>
          <div class="v21-user-card__stats-entry">
            <div class="v21-user-card__caption">Оплата:</div>
            <div class="profile-personal__data"><strong>450 руб/час</strong></div>
          </div>
          <div class="v21-user-card__personal--desc">
            <span class="js-crop-text">Ищем добрую и надёжную няню для девочки 2 года.</span>
            <a href="/krasnodar/poisk-raboty/nyanya/146356">подробнее</a>
          </div>
        </div>
        """
        items = _sevenhands_parse(page, "https://7hands.com/krasnodar/poisk-raboty/nyanya")

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], "146356")
        self.assertEqual(items[0]["source"], "sevenhands")
        self.assertEqual(items[0]["place"], "Краснодар")
        self.assertEqual(items[0]["salary"], "450 руб/час")
        self.assertEqual(items[0]["title"], "Няня для девочки 2-х лет")
        self.assertIn("Ищем добрую и надёжную няню", items[0]["text"])

    def test_sevenhands_parses_jobposting_jsonld(self):
        page = """
        <script type="application/ld+json">
        {"@context":"https://schema.org","@type":"JobPosting","identifier":{"value":"abc-1"},
         "title":"Гувернантка","url":"/vacancy/abc-1",
         "description":"<p>Работа с ребенком</p>","datePosted":"2026-12-24",
         "hiringOrganization":{"name":"Семья"},
         "jobLocation":{"address":{"addressLocality":"Краснодар"}},
         "baseSalary":{"currency":"RUB","value":{"minValue":80000,"maxValue":100000}}}
        </script>
        """
        items = _sevenhands_parse(page, "https://7hands.com/krasnodar/poisk-raboty/nyanya")

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], "abc-1")
        self.assertEqual(items[0]["url"], "https://7hands.com/vacancy/abc-1")
        self.assertEqual(items[0]["company"], "Семья")
        self.assertEqual(items[0]["place"], "Краснодар")
        self.assertEqual(items[0]["salary"], "80 000–100 000 ₽")
        self.assertIn("Работа с ребенком", items[0]["text"])

    def test_sevenhands_listing_uses_actual_card_container_not_title_heading(self):
        page = """
        <div class="page-block--rel js-catalog-item" data-worksheet="127302">
          <div class="v21-user-card user-card profile-card">
            <div class="profile-card__text">
              <h2 class="v21-user-card__name">
                <a href="https://7hands.com/krasnodar/poisk-raboty/nyanya/127302">
                  <span>Вакансия: Няня для мальчика 8 лет</span>
                </a>
              </h2>
              <div class="v21-user-card__stats-entry">
                <div class="v21-user-card__caption">Оплата:</div>
                <div class="profile-personal__data"><strong>по договоренности</strong></div>
              </div>
              <div class="v21-user-card__personal--desc">
                <span class="js-crop-text">Нужна няня на длительный срок для ребенка.
                Помощь с уроками. Спокойный уравновешенный характер.</span>
                <a href="https://7hands.com/krasnodar/poisk-raboty/nyanya/127302">подробнее</a>
              </div>
            </div>
          </div>
        </div>
        """
        items = _sevenhands_parse(page, "https://7hands.com/krasnodar/poisk-raboty/nyanya")

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "Няня для мальчика 8 лет")
        self.assertEqual(items[0]["salary"], "по договоренности")
        self.assertIn("Нужна няня на длительный срок", items[0]["text"])
        self.assertNotIn("подробнее", items[0]["text"])

    def test_sevenhands_detail_includes_description_schedule_and_requirements(self):
        page = """
        <h1>Няня для девочки 2-х лет</h1>
        <div class="v21-user-card__info-item"><span>Краснодар</span></div>
        <div class="v21-user-card__stats-entry">
          <div class="v21-user-card__caption">Оплата:</div>
          <div class="profile-personal__data"><strong>450 руб/час</strong></div>
        </div>
        <div class="v21-profile-personal" id="about_vacancy">
          <div class="v21-profile-personal__entry">
            <div class="v21-profile-personal__caption">Подробнее</div>
            <div class="v21-profile-personal__text">Ищем добрую и надёжную няню.
            График: 2/2 с 09:00 до 21:00. Готовить не нужно.</div>
          </div>
          <div class="v21-profile-personal__entry">
            <div class="v21-profile-personal__caption">Удобный вариант работы</div>
            <div class="profile-personal__data"><span>без проживания</span></div>
          </div>
        </div>
        <div class="v21-profile-personal" id="trebovaniya">
          <div class="v21-profile-personal__entry">
            <div class="v21-profile-personal__caption">Обязанности</div>
            <div class="profile-personal__data"><span>сопровождение детей</span>
            <span>купание детей</span></div>
          </div>
        </div>
        """
        detail = _sevenhands_detail(page)

        self.assertEqual(detail["title"], "Няня для девочки 2-х лет")
        self.assertEqual(detail["salary"], "450 руб/час")
        self.assertEqual(detail["place"], "Краснодар")
        self.assertIn("График: 2/2", detail["text"])
        self.assertIn("Удобный вариант работы: без проживания", detail["text"])
        self.assertIn("Обязанности: сопровождение детей купание детей", detail["text"])

    @patch("sources.requests.request")
    def test_sevenhands_fetches_configured_search_page(self, request):
        request.return_value = FakeResponse("""
        <div class="vacancy-card">
          <a href="/krasnodar/poisk-raboty/nyanya/45678">Няня</a>
          <p>Краснодар · Семья ищет няню</p>
        </div>
        """)
        request.return_value.url = "https://7hands.com/krasnodar/poisk-raboty/nyanya"
        items = sources.sevenhands({"sources": {"sevenhands": {
            "enabled": True, "min_gap_min": 30,
            "urls": ["https://7hands.com/krasnodar/poisk-raboty/nyanya"],
            "vless_enabled": False,
        }}}, {})

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["id"], "45678")
        self.assertEqual(request.call_args_list[0].args[1],
                         "https://7hands.com/krasnodar/poisk-raboty/nyanya")


if __name__ == "__main__":
    unittest.main()
