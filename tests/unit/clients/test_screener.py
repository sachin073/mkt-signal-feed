import unittest

from signalfeed.clients.screener import ScreenerClient


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body
        self.status = 200

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None

    def read(self) -> bytes:
        return self._body


class ScreenerClientTest(unittest.TestCase):
    def test_search_company_returns_first_company_url(self) -> None:
        requested: list[str] = []

        def fake_urlopen(request, timeout=30):
            requested.append(request.full_url)
            return FakeResponse(
                b'[{"name":"Asian Paints","url":"/company/ASIANPAINT/"}]'
            )

        client = ScreenerClient(
            "https://www.screener.in",
            urlopen=fake_urlopen,
            sleep=lambda seconds: None,
        )
        url = client.search_company("Asian Paints")
        self.assertEqual(
            url, "https://www.screener.in/company/ASIANPAINT/"
        )
        self.assertIn("/api/company/search/?q=Asian+Paints", requested[0])


if __name__ == "__main__":
    unittest.main()
