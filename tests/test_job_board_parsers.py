import re
import unittest
from unittest.mock import patch

import sources
from sources import _job_board_html, _rabota_item, _zarplata_item


class FakeResponse:
    status_code = 200
    url = "https://example.test/search"

    def __init__(self, text="", data=None):
        self.text = text
        self.data = data or {}

    def json(self):
        return self.data


class JobBoardParserTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
