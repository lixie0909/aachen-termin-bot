from types import SimpleNamespace

import termin


class DummyResponse:
    def __init__(self, *, content: bytes = b"", text: str = ""):
        self.content = content
        self.text = text
        self.status_code = 200


ARKADEN_HTML = """
<html>
  <body>
    <h3>Einladung/Visa</h3>
    <ul>
      <li id="li-342">Verpflichtungserklärung/ Einladung (Antragstellung vor Ort)</li>
      <li id="li-368">Verpflichtungserklärung/ Einladung (Videotermin)</li>
    </ul>
  </body>
</html>
"""


def test_get_service_url_resolves_vor_ort_to_cnc_342():
    res_1 = SimpleNamespace(content=ARKADEN_HTML.encode("utf-8"))
    url = termin.get_service_url(
        res_1,
        "Einladung/Visa",
        "Verpflichtungserklärung/ Einladung (Antragstellung vor Ort)",
    )
    assert "cnc-342=1" in url


def test_get_service_url_resolves_video_to_cnc_368():
    res_1 = SimpleNamespace(content=ARKADEN_HTML.encode("utf-8"))
    url = termin.get_service_url(
        res_1,
        "Einladung/Visa",
        "Verpflichtungserklärung/ Einladung (Videotermin)",
    )
    assert "cnc-368=1" in url


def test_get_service_url_returns_none_instead_of_falling_back():
    res_1 = SimpleNamespace(content=ARKADEN_HTML.encode("utf-8"))
    assert (
        termin.get_service_url(res_1, "Einladung/Visa", "Some removed service")
        is None
    )
    assert termin.get_service_url(res_1, "Aufenthalt", "irrelevant") is None


def test_aachen_hbf_termin_posts_arkaden_select_location(monkeypatch):
    loc_html = """
    <html>
      <body>
        <input name="loc" value="LOC123" />
      </body>
    </html>
    """

    suggest_html = """
    <div id="sugg_accordion">
      <h3>Mon, 01.12.2026</h3>
      <h3>Tue, 02.12.2026</h3>
    </div>
    """

    url_1 = "https://termine.staedteregion-aachen.de/auslaenderamt/select2?md=1"
    url_3 = "https://termine.staedteregion-aachen.de/auslaenderamt/suggest"
    url_2 = "https://termine.staedteregion-aachen.de/auslaenderamt/location?mdt=89&select_cnc=1&cnc-342=1"

    posted = {}

    class MockSession:
        def __init__(self, **kwargs):
            self.headers = {}

        def get(self, url, timeout=None):
            if url == url_1:
                return DummyResponse(content=ARKADEN_HTML.encode("utf-8"))
            if url == url_2:
                return DummyResponse(content=loc_html.encode("utf-8"))
            if url == url_3:
                return DummyResponse(text=suggest_html)
            raise AssertionError(f"Unexpected GET url: {url}")

        def post(self, url, data, timeout=None):
            posted["url"] = url
            posted["data"] = data
            return DummyResponse()

    monkeypatch.setattr(termin.requests, "Session", MockSession)

    ok, message = termin.aachen_hbf_termin("einladung_vor_ort")
    assert ok is True
    assert message.startswith("Aachen Arkaden – Einladung/Visa (vor Ort)\n")
    assert "Mon, 01.12.2026" in message

    assert posted["url"] == url_2
    assert posted["data"]["select_location"] == (
        "Ausländeramt Aachen - Aachen Arkaden, Trierer Straße 1, Aachen auswählen"
    )
    assert posted["data"]["loc"] == "LOC123"


def test_aachen_hbf_termin_rejects_unknown_service():
    ok, message = termin.aachen_hbf_termin("Team 3")
    assert ok is False
    assert "Unknown Arkaden service" in message


def test_format_url_by_heading_and_item_text_finds_expected_item():
    html = """
    <html>
      <body>
        <h3>Infostelle</h3>
        <ul>
          <li id="li-341">Beratungs- und Antragsservice</li>
          <li id="li-777">Antragstellung Verlängerung/ Erteilung Aufenthaltstitel</li>
        </ul>
      </body>
    </html>
    """
    soup = termin.bs4.BeautifulSoup(html, "html.parser")
    ok, url = termin.format_url_by_heading_and_item_text(
        soup,
        heading_needles=["Infostelle"],
        item_text_needles=["Verlängerung/ Erteilung Aufenthaltstitel"],
    )
    assert ok is True
    assert "cnc-777=1" in url


def test_format_url_by_heading_and_item_text_can_match_primary_label_only():
    html = """
    <html>
      <body>
        <h3>Infostelle</h3>
        <ul>
          <li id="li-341">Beratungs- und Antragsservice Tooltip long text</li>
        </ul>
      </body>
    </html>
    """
    soup = termin.bs4.BeautifulSoup(html, "html.parser")
    ok, url = termin.format_url_by_heading_and_item_text(
        soup,
        heading_needles=["Infostelle"],
        primary_label_needles=["Beratungs- und Antragsservice"],
    )
    assert ok is True
    assert "cnc-341=1" in url


def test_format_url_by_heading_and_item_text_requires_primary_label_to_avoid_false_match():
    html = """
    <html>
      <body>
        <h3>Infostelle</h3>
        <ul>
          <li id="li-111">Other Service Tooltip includes Verlängerung/ Erteilung Aufenthaltstitel text</li>
          <li id="li-341">Beratungs- und Antragsservice Tooltip includes Verlängerung/ Erteilung Aufenthaltstitel text</li>
        </ul>
      </body>
    </html>
    """
    soup = termin.bs4.BeautifulSoup(html, "html.parser")
    ok, url = termin.format_url_by_heading_and_item_text(
        soup,
        heading_needles=["Infostelle"],
        primary_label_needles=["Beratungs- und Antragsservice"],
        item_text_needles=["Verlängerung/ Erteilung Aufenthaltstitel"],
    )
    assert ok is True
    assert "cnc-341=1" in url


def test_infostelle_verlaengerung_termin_posts_arkaden_select_location(monkeypatch):
    initial_html = """
    <html>
      <body>
        <h3>Infostelle</h3>
        <ul>
          <li id="li-777">Beratungs- und Antragsservice Tooltip Antragstellung Verlängerung/ Erteilung Aufenthaltstitel</li>
        </ul>
      </body>
    </html>
    """
    loc_html = """
    <html>
      <body>
        <input name="loc" value="LOC-INFOSTELLE" />
      </body>
    </html>
    """
    suggest_html = """
    <div id="sugg_accordion">
      <h3>Mon, 01.12.2026</h3>
    </div>
    """

    url_1 = "https://termine.staedteregion-aachen.de/auslaenderamt/select2?md=1"
    url_3 = "https://termine.staedteregion-aachen.de/auslaenderamt/suggest"
    url_2 = "https://termine.staedteregion-aachen.de/auslaenderamt/location?mdt=89&select_cnc=1&cnc-777=1"
    posted = {}

    class MockSession:
        def __init__(self, **kwargs):
            self.headers = {}

        def get(self, url, timeout=None):
            if url == url_1:
                return DummyResponse(content=initial_html.encode("utf-8"))
            if url == url_2:
                return DummyResponse(content=loc_html.encode("utf-8"))
            if url == url_3:
                return DummyResponse(text=suggest_html)
            raise AssertionError(f"Unexpected GET url: {url}")

        def post(self, url, data, timeout=None):
            posted["url"] = url
            posted["data"] = data
            return DummyResponse()

    monkeypatch.setattr(termin.requests, "Session", MockSession)

    ok, message = termin.infostelle_verlaengerung_termin()
    assert ok is True
    assert "Mon, 01.12.2026" in message
    assert posted["url"] == url_2
    assert posted["data"]["loc"] == "LOC-INFOSTELLE"
    assert posted["data"]["select_location"] == (
        "Ausländeramt Aachen - Aachen Arkaden, Trierer Straße 1, Aachen auswählen"
    )

