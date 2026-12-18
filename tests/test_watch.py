"""Tests for the source-change watcher (``lgrc watch``).

No test touches the network. Checks go through an injected fake fetcher; the fetch policy is
exercised through a fake urllib opener and a patched resolver.
"""

from __future__ import annotations

import datetime as dt
import email.message
import hashlib
import io
import json
import socket
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from conftest import REF_DATE, ROOT, read_yaml
from open_lgrc import cli, watch
from open_lgrc.compiler import compile_workspace

HASH_A = "sha256:" + "a" * 64
HASH_B = "sha256:" + "b" * 64
PAGE_URL = "https://www.legislation.gov.uk/eur/2016/679/article/5"
TODAY = dt.date(2026, 12, 18)

PAGE_V1 = "<html><body><nav>Menu</nav><div id='law'><p>Art. 5 text</p></div><footer>Generated 10:00</footer></body></html>"
PAGE_V2 = PAGE_V1.replace("Art. 5 text", "Art. 5 amended text")

SOURCE_TEMPLATE = """id: "{sid}"
schema_version: "0.1"
type: "legislation"
authority_level: "binding"
issuer: "Test issuer"
jurisdiction: "UK"
title: "Test source for the watcher"
canonical_url: "{url}"
effective_from: "2021-01-01"
status: "in_force"
watch_feed:
  feed_type: "{feed_type}"
  url: "{url}"
{selector_line}  check_cadence_days: 90
  last_checked: "2026-12-15"
  watch_status: "ok"
  content_hash: "{content_hash}"
verification:
  verified_by: "@octocat"
  verified_at: "2026-12-15"
  method: "ai_assisted_draft"
"""


def write_source(root: Path, sid: str = "test.law.2024", *, feed_type="html_hash", url=PAGE_URL, selector=None, content_hash=HASH_A) -> Path:
    directory = root / "library/sources"
    directory.mkdir(parents=True, exist_ok=True)
    selector_line = f'  selector: "{selector}"\n' if selector else ""
    path = directory / f"{sid}.yaml"
    text = SOURCE_TEMPLATE.format(sid=sid, feed_type=feed_type, url=url, selector_line=selector_line, content_hash=content_hash)
    path.write_text(text, encoding="utf-8")
    return path


def page(markup: str, content_type: str = "text/html; charset=utf-8", url: str = PAGE_URL) -> watch.FetchResult:
    return watch.FetchResult(url=url, final_url=url, status=200, content_type=content_type, body=markup.encode("utf-8"))


def html_hash(markup: str, selector: str | None = None) -> str:
    return watch.content_hash("html_hash", markup.encode("utf-8"), "text/html; charset=utf-8", selector)


class FakeFetcher:
    """Returns (or raises) the queued responses in order and records every call."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls: list[tuple[str, float, str]] = []

    def __call__(self, url, *, timeout, accept):
        self.calls.append((url, timeout, accept))
        if not self.responses:
            raise AssertionError(f"unexpected fetch of {url}")
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class Sleep:
    def __init__(self):
        self.calls: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def run(root: Path, *responses, **kwargs):
    """run_watch with a fake fetcher and no real sleeping; returns (exit code, stdout, fetcher)."""
    fetcher = FakeFetcher(*responses)
    out, err = io.StringIO(), io.StringIO()
    code = watch.run_watch(root, fetcher=fetcher, sleep=Sleep(), today=TODAY, stdout=out, stderr=err, **kwargs)
    return code, out.getvalue() + err.getvalue(), fetcher


# --------------------------------------------------------------------------------------------
# Canonicalization
# --------------------------------------------------------------------------------------------


def test_html_text_drops_scripts_styles_noscript_templates_and_comments():
    markup = (
        "<html><head><title>T</title><style>p { color: red }</style><script>var s = '<p>x</p>';</script></head>"
        "<body><p>Kept<!-- gone --></p><noscript>gone</noscript><template><p>gone</p></template></body></html>"
    )
    assert watch.html_canonical_text(markup) == "T Kept"


def test_html_whitespace_collapses_and_block_elements_separate_words():
    markup = "<p>Article\t\n 5</p><p>applies</p>\N{NO-BREAK SPACE}\N{IDEOGRAPHIC SPACE}<span>in</span><b>line</b><br>end  "
    assert watch.html_canonical_text(markup) == "Article 5 applies inline end"


def test_html_text_is_unicode_nfc():
    assert html_hash("<p>Cafe\N{COMBINING ACUTE ACCENT}</p>") == html_hash("<p>Caf\N{LATIN SMALL LETTER E WITH ACUTE}</p>")
    assert html_hash("<p>Cafe&#x301;</p>") == html_hash("<p>Caf&eacute;</p>")


def test_markup_only_changes_keep_the_hash_and_text_changes_move_it():
    assert html_hash("<div><p>Art. 5</p></div>") == html_hash("<section class='x'>\n  <p id=a>Art. 5</p>\n</section>")
    assert html_hash("<p>Art. 5</p>") != html_hash("<p>Art. 6</p>")


def test_selector_narrows_the_hash_to_the_selected_element():
    other_chrome = PAGE_V1.replace("Menu", "New menu").replace("10:00", "10:05")
    assert html_hash(PAGE_V1) != html_hash(other_chrome)
    assert html_hash(PAGE_V1, "#law") == html_hash(other_chrome, "#law")
    assert html_hash(PAGE_V1, "#law") != html_hash(PAGE_V2, "#law")


def test_selector_html_equals_the_whole_page_rule():
    assert html_hash(PAGE_V1, "html") == html_hash(PAGE_V1)


def test_selector_matches_join_in_document_order_and_nested_matches_count_once():
    markup = "<div class='s'>one<div class='s'>two</div></div><p>skip</p><div class='s'>three</div>"
    assert watch.html_canonical_text(markup, "div.s") == "one two three"


def test_selector_that_matches_nothing_is_an_error():
    with pytest.raises(watch.CanonicalizationError, match="matched no element"):
        watch.html_canonical_text("<p>text</p>", "#law")


def test_selector_without_beautifulsoup_is_refused_never_hashed_as_the_whole_page(monkeypatch):
    monkeypatch.setitem(sys.modules, "bs4", None)
    with pytest.raises(watch.SelectorUnavailableError, match=r"open-lgrc\[watch\]"):
        html_hash(PAGE_V1, "#law")
    with pytest.raises(watch.SelectorUnavailableError):
        watch.check_selector("#law")
    # Without a selector the standard library is enough.
    assert html_hash(PAGE_V1).startswith("sha256:")


def test_invalid_selector_is_a_configuration_error():
    with pytest.raises(watch.WatchConfigError, match="invalid CSS selector"):
        watch.check_selector("//div[@id='law']")


def test_charset_comes_from_bom_then_header_then_meta():
    text = "<p>חוק הגנת הפרטיות</p>"
    expected = watch.content_hash("html_hash", text.encode("utf-8"), "text/html; charset=utf-8")
    assert watch.content_hash("html_hash", text.encode("cp1255"), "text/html; charset=windows-1255") == expected
    meta = ('<meta charset="windows-1255">' + text).encode("cp1255")
    assert watch.content_hash("html_hash", meta, "text/html") == expected
    assert watch.content_hash("html_hash", b"\xef\xbb\xbf" + text.encode("utf-8"), "text/html; charset=iso-8859-1") == expected


def test_html_feed_refuses_a_non_html_response():
    with pytest.raises(watch.CanonicalizationError, match="expected an HTML response"):
        watch.content_hash("html_hash", b'{"error": "rate limited"}', "application/json")


def test_page_without_visible_text_is_an_error_not_a_constant_hash():
    shell = b"<html><body><div id='app'></div><script>render()</script></body></html>"
    with pytest.raises(watch.CanonicalizationError, match="no visible text"):
        watch.content_hash("html_hash", shell, "text/html")


def test_pdf_hash_is_sha256_of_the_raw_bytes_and_requires_a_pdf_header():
    body = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj\n"
    assert watch.content_hash("pdf_sha256", body, "application/octet-stream") == "sha256:" + hashlib.sha256(body).hexdigest()
    with pytest.raises(watch.CanonicalizationError, match="not a PDF"):
        watch.content_hash("pdf_sha256", b"<html>Request blocked</html>", "text/html")


ATOM_FEED = b"""<?xml version="1.0" encoding="utf-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"><title>Changes</title><updated>2026-12-18T06:00:00Z</updated>
<entry><id>urn:change:1</id><updated>2026-01-05T00:00:00Z</updated><title>One</title></entry>
<entry><id>urn:change:2</id><updated>2026-06-02T00:00:00Z</updated><title>Two</title></entry>
</feed>"""


def test_feed_hash_ignores_entry_order_feed_metadata_and_entry_bodies():
    first, second = ATOM_FEED.split(b"<entry>")[1:]
    reordered = ATOM_FEED.split(b"<entry>")[0] + b"<entry>" + second.replace(b"</feed>", b"") + b"<entry>" + first + b"</feed>"
    variant = reordered.replace(b"2026-12-18T06:00:00Z", b"2026-12-19T06:00:00Z").replace(b"One", b"First")
    assert watch.content_hash("eli_atom", variant) == watch.content_hash("eli_atom", ATOM_FEED)
    assert watch.content_hash("eli_atom", ATOM_FEED.replace(b"2026-06-02", b"2026-06-03")) != watch.content_hash("eli_atom", ATOM_FEED)


def test_feed_lines_for_atom_rss2_and_rss1():
    assert watch.feed_canonical_lines(ATOM_FEED) == "urn:change:1|2026-01-05T00:00:00Z\nurn:change:2|2026-06-02T00:00:00Z"
    rss2 = b"""<rss version="2.0"><channel><item><link> https://x.example.org/b </link><pubDate>Tue, 02 Jun 2026</pubDate></item>
    <item><guid>urn:a</guid><pubDate>Mon, 05 Jan 2026</pubDate></item></channel></rss>"""
    assert watch.feed_canonical_lines(rss2) == "https://x.example.org/b|Tue, 02 Jun 2026\nurn:a|Mon, 05 Jan 2026"
    rss1 = b"""<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" xmlns="http://purl.org/rss/1.0/"
    xmlns:dc="http://purl.org/dc/elements/1.1/"><item rdf:about="https://x.example.org/1"><dc:date>2026-01-05</dc:date></item></rdf:RDF>"""
    assert watch.feed_canonical_lines(rss1) == "https://x.example.org/1|2026-01-05"


@pytest.mark.parametrize(
    "body, message",
    [
        (b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]><rss><channel/></rss>', "DOCTYPE"),
        (b"<html><body>Access denied</body></html>", "not an Atom or RSS feed"),
        (b'<feed xmlns="http://www.w3.org/2005/Atom"><title>empty</title></feed>', "no entries"),
        (b"<rss><channel><item>", "invalid XML"),
    ],
)
def test_feed_refuses_dtds_non_feeds_empty_feeds_and_broken_xml(body, message):
    with pytest.raises(watch.CanonicalizationError, match=message):
        watch.content_hash("rss", body)


def test_api_json_is_canonical_json():
    compact = watch.content_hash("api", b'{"b": [1, 2], "a": {"y": 1, "x": 2}}', "application/json")
    pretty = watch.content_hash("api", b'{\n  "a": {"x": 2, "y": 1},\n  "b": [1, 2]\n}', "application/json; charset=utf-8")
    assert compact == pretty
    assert watch.api_canonical('{"b": [1, 2], "a": "é"}'.encode(), "application/json") == '{"a":"\\u00e9","b":[1,2]}'
    # JSON served under another media type is still recognized by its first character.
    assert watch.content_hash("api", b'{"a": 1}', "text/plain") == watch.content_hash("api", b'{ "a" : 1 }', "application/json")


@pytest.mark.parametrize("body", [b'{"a": 1, "a": 2}', b'{"a": NaN}', b"{not json"])
def test_api_refuses_ambiguous_or_invalid_json(body):
    with pytest.raises(watch.CanonicalizationError, match="invalid JSON"):
        watch.content_hash("api", body, "application/json")


def test_api_without_json_uses_the_text_rule():
    assert watch.api_canonical(b"<law><title>Act</title><p>Text   here</p></law>", "application/xml") == "Act Text here"


def test_selector_is_refused_for_feed_types_other_than_html():
    with pytest.raises(watch.WatchConfigError, match="only supported"):
        watch.content_hash("api", b'{"a": 1}', "application/json", "#x")


# The test vectors published in docs/spec/watch-canonicalization.md. A change here is a change of
# lgrc-canon-v1 and needs a new canonicalization identifier.
SPEC_VECTORS = [
    (
        "html_hash",
        "text/html; charset=utf-8",
        None,
        b'<!DOCTYPE html>\n<html><head><title>Data Act</title><style>p { color: red }</style><script>var note = "<p>not text</p>";</script>'
        b"</head>\n<body><p>Article&nbsp;5</p>\n<p>Cafe&#x301;   rules<!-- reviewer note --></p><noscript>Enable JavaScript</noscript>"
        b"<template><p>hidden</p></template></body></html>\n",
        "Data Act Article 5 Caf\N{LATIN SMALL LETTER E WITH ACUTE} rules".encode(),
        "sha256:4c47a074680794c3d897107800ec0f6948ce5302a1fc745f6a8e603080a0103c",
    ),
    (
        "html_hash",
        "text/html; charset=utf-8",
        "#law",
        b'<html><body><nav>Menu</nav><div id="law"><h1>Art. 5</h1><p>Personal data shall be processed lawfully.</p></div>'
        b"<footer>Page generated 2026-12-18 10:00</footer></body></html>\n",
        b"Art. 5 Personal data shall be processed lawfully.",
        "sha256:8f53f822cf2dba502e956386ac3d4adbee6d8b70ebc0ba82fc1359d575823288",
    ),
    (
        "rss",
        "application/rss+xml",
        None,
        b'<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0"><channel><title>Amendments</title>'
        b"<lastBuildDate>Fri, 18 Dec 2026 06:00:00 GMT</lastBuildDate>\n"
        b"<item><guid>urn:amendment:2</guid><pubDate>Tue, 02 Jun 2026 00:00:00 GMT</pubDate></item>\n"
        b"<item><link>https://example.org/amendment/1</link><pubDate>Mon, 05 Jan 2026 00:00:00 GMT</pubDate></item>\n"
        b"</channel></rss>\n",
        b"https://example.org/amendment/1|Mon, 05 Jan 2026 00:00:00 GMT\nurn:amendment:2|Tue, 02 Jun 2026 00:00:00 GMT",
        "sha256:8a01a2800a8bfab9de6b7a328930ab1f93a1cfb5b88dfae48c854e64ea601d88",
    ),
    (
        "api",
        "application/json",
        None,
        '{"b": [1, 2.5], "a": "\N{LATIN SMALL LETTER E WITH ACUTE}"}'.encode(),
        b'{"a":"\\u00e9","b":[1,2.5]}',
        "sha256:1d5aa48ef9cd2b6be14efd77e6aa32fc7767713b66a7abf3c772a7863e7c199a",
    ),
    (
        "pdf_sha256",
        "application/pdf",
        None,
        b"%PDF-1.7\n% test vector\n",
        b"%PDF-1.7\n% test vector\n",
        "sha256:b1f48a19d6f97cd463b545695a7443edaecc5c6638693b4b3281b842f73e8d92",
    ),
]


@pytest.mark.parametrize("feed_type, content_type, selector, body, canonical, digest", SPEC_VECTORS)
def test_spec_test_vectors(feed_type, content_type, selector, body, canonical, digest):
    assert watch.canonical_form(feed_type, body, content_type, selector) == canonical
    assert watch.content_hash(feed_type, body, content_type, selector) == digest


# --------------------------------------------------------------------------------------------
# Fetch policy
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "http://www.legislation.gov.uk/eur/2016/679",
        "ftp://eur-lex.europa.eu/",
        "file:///etc/passwd",
        "https://127.0.0.1/x",
        "https://[::1]/x",
        "https://[::ffff:127.0.0.1]/x",
        "https://169.254.169.254/latest/meta-data/",
        "https://2130706433/x",
        "https://0x7f.1/x",
        "https://localhost/x",
        "https://localhost./x",
        "https://api.localhost/x",
        "https://intranet/x",
        "https://printer.local/x",
        "https://metadata.google.internal/x",
        "https://user:secret@www.legislation.gov.uk/x",
        "https://www.legislation.gov.uk/a b",
        "https://www.legislation.gov.uk:0/x",
        "",
    ],
)
def test_validate_url_refuses(url):
    with pytest.raises(watch.UnsafeURLError):
        watch.validate_url(url)


def test_validate_url_accepts_every_url_in_the_library():
    for path in sorted((ROOT / "library/sources").glob("*.yaml")):
        doc = read_yaml(path)
        urls = [doc["canonical_url"], doc["watch_feed"].get("url")] + [lang["url"] for lang in doc.get("languages", [])]
        for url in filter(None, urls):
            assert watch.validate_url(url), url


@pytest.mark.parametrize(
    "host, domain",
    [
        ("eur-lex.europa.eu", "europa.eu"),
        ("www.legislation.gov.uk", "legislation.gov.uk"),
        ("main.knesset.gov.il", "knesset.gov.il"),
        ("www.gov.il", "www.gov.il"),
        ("ofac.treasury.gov", "treasury.gov"),
        ("www.nist.gov", "nist.gov"),
    ],
)
def test_registrable_domain(host, domain):
    assert watch.registrable_domain(host) == domain


class FakeHTTPResponse:
    """Enough of http.client.HTTPResponse for https_fetch; counts the bytes handed out."""

    def __init__(self, body: bytes = b"", *, status: int = 200, headers: dict[str, str] | None = None, endless: bool = False):
        self.status = status
        self.headers = email.message.Message()
        for key, value in (headers if headers is not None else {"Content-Type": "text/html; charset=utf-8"}).items():
            self.headers[key] = value
        self._body = io.BytesIO(body)
        self._endless = endless
        self.bytes_served = 0

    def read(self, size: int = -1) -> bytes:
        data = b"a" * size if self._endless else self._body.read(size)
        self.bytes_served += len(data)
        return data

    def close(self) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class FakeOpener:
    """Routes requests by URL to a response or an exception and records them."""

    def __init__(self, routes):
        self.routes = routes
        self.requests: list[urllib.request.Request] = []

    def open(self, request, timeout):
        self.requests.append(request)
        action = self.routes[request.full_url]
        if isinstance(action, Exception):
            raise action
        return action


def redirect(url: str, location: str, code: int = 302) -> urllib.error.HTTPError:
    headers = email.message.Message()
    headers["Location"] = location
    return urllib.error.HTTPError(url, code, "Redirect", headers, None)


EURLEX = "https://eur-lex.europa.eu/eli/reg/2016/679/oj/eng"


def test_redirects_within_the_registrable_domain_are_followed():
    opener = FakeOpener(
        {
            EURLEX: redirect(EURLEX, "/legal-content/EN/TXT/?uri=CELEX:32016R0679"),
            "https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:32016R0679": redirect(EURLEX, "https://op.europa.eu/x", 301),
            "https://op.europa.eu/x": FakeHTTPResponse(b"<p>GDPR</p>"),
        }
    )
    result = watch.https_fetch(EURLEX, opener=opener)
    assert (result.url, result.final_url, result.status, result.body) == (EURLEX, "https://op.europa.eu/x", 200, b"<p>GDPR</p>")


@pytest.mark.parametrize(
    "location, reason",
    [
        ("https://evil.example.com/x", "leaves europa.eu"),
        ("http://eur-lex.europa.eu/x", "only https"),
        ("https://10.0.0.1/x", "IP-literal"),
        ("https://localhost/x", "special-use"),
    ],
)
def test_redirects_outside_the_policy_are_refused(location, reason):
    with pytest.raises(watch.FetchError, match=reason):
        watch.https_fetch(EURLEX, opener=FakeOpener({EURLEX: redirect(EURLEX, location)}))


def test_at_most_five_redirects_are_followed():
    base = "https://www.legislation.gov.uk/hop"
    routes = {f"{base}{i}": redirect(f"{base}{i}", f"/hop{i + 1}") for i in range(5)}
    routes[f"{base}5"] = FakeHTTPResponse(b"<p>found</p>")
    assert watch.https_fetch(f"{base}0", opener=FakeOpener(routes)).final_url == f"{base}5"
    routes[f"{base}5"] = redirect(f"{base}5", "/hop6")
    with pytest.raises(watch.FetchError, match="more than 5 redirects"):
        watch.https_fetch(f"{base}0", opener=FakeOpener(routes))


def test_redirect_without_location_is_a_fetch_error():
    with pytest.raises(watch.FetchError, match="without a Location"):
        watch.https_fetch(EURLEX, opener=FakeOpener({EURLEX: urllib.error.HTTPError(EURLEX, 302, "Found", email.message.Message(), None)}))


def test_size_cap_is_enforced_while_streaming():
    endless = FakeHTTPResponse(endless=True)
    with pytest.raises(watch.FetchError, match="exceeds"):
        watch.https_fetch(PAGE_URL, opener=FakeOpener({PAGE_URL: endless}))
    assert watch.MAX_RESPONSE_BYTES < endless.bytes_served <= watch.MAX_RESPONSE_BYTES + 64 * 1024


def test_declared_oversize_response_is_refused_before_reading():
    response = FakeHTTPResponse(b"x", headers={"Content-Length": str(watch.MAX_RESPONSE_BYTES + 1)})
    with pytest.raises(watch.FetchError, match="declares"):
        watch.https_fetch(PAGE_URL, opener=FakeOpener({PAGE_URL: response}))
    assert response.bytes_served == 0


def test_only_http_200_is_accepted():
    challenge = FakeHTTPResponse(b"<html>checking your browser</html>", status=202)
    with pytest.raises(watch.FetchError, match="HTTP 202") as info:
        watch.https_fetch(PAGE_URL, opener=FakeOpener({PAGE_URL: challenge}))
    assert info.value.status == 202
    forbidden = urllib.error.HTTPError(PAGE_URL, 403, "Forbidden", email.message.Message(), None)
    with pytest.raises(watch.FetchError, match="HTTP 403") as info:
        watch.https_fetch(PAGE_URL, opener=FakeOpener({PAGE_URL: forbidden}))
    assert info.value.status == 403


def test_compressed_responses_are_refused():
    response = FakeHTTPResponse(b"\x1f\x8b\x08", headers={"Content-Encoding": "gzip"})
    with pytest.raises(watch.FetchError, match="content coding"):
        watch.https_fetch(PAGE_URL, opener=FakeOpener({PAGE_URL: response}))


def test_requests_identify_the_watcher_and_carry_no_cookie_or_credentials():
    opener = FakeOpener({PAGE_URL: FakeHTTPResponse(b"<p>x</p>")})
    watch.https_fetch(PAGE_URL, opener=opener, accept=watch.ACCEPT_HEADERS["html_hash"])
    request = opener.requests[0]
    headers = {key.lower(): value for key, value in request.header_items()}
    assert headers["user-agent"] == "open-lgrc-watch/0.1 (+https://github.com/royazr/open-lgrc)"
    assert headers["accept-encoding"] == "identity"
    assert headers["accept"].startswith("text/html")
    assert "cookie" not in headers and "authorization" not in headers
    assert request.get_method() == "GET"


def test_default_opener_has_no_redirect_cookie_proxy_auth_or_plain_http_handler():
    forbidden = (
        urllib.request.HTTPRedirectHandler,
        urllib.request.HTTPCookieProcessor,
        urllib.request.ProxyHandler,
        urllib.request.HTTPBasicAuthHandler,
        urllib.request.HTTPHandler,
        urllib.request.FileHandler,
        urllib.request.FTPHandler,
        urllib.request.DataHandler,
    )
    handlers = watch.build_opener().handlers
    assert handlers
    assert not any(isinstance(handler, forbidden) for handler in handlers)


def _addrinfo(*addresses):
    return lambda host, port, *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port)) for address in addresses]


@pytest.mark.parametrize("addresses", [("10.0.0.7",), ("93.184.216.34", "127.0.0.1"), ("169.254.169.254",)])
def test_connections_to_non_public_addresses_are_refused(monkeypatch, addresses):
    monkeypatch.setattr(socket, "getaddrinfo", _addrinfo(*addresses))
    monkeypatch.setattr(socket, "create_connection", lambda *args, **kwargs: pytest.fail("must not connect"))
    with pytest.raises(watch.UnsafeURLError, match="non-public"):
        watch._guarded_create_connection(("rebinding.example.org", 443), 5)


def test_connections_go_to_the_address_that_was_checked(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", _addrinfo("93.184.216.34"))
    connected = []
    monkeypatch.setattr(socket, "create_connection", lambda address, *args, **kwargs: connected.append(address) or "socket")
    assert watch._guarded_create_connection(("www.legislation.gov.uk", 443), 5) == "socket"
    assert connected == [("93.184.216.34", 443)]


def test_refused_connection_becomes_a_fetch_error():
    opener = FakeOpener({PAGE_URL: watch.UnsafeURLError("the host resolves to a non-public address (10.0.0.7)")})
    with pytest.raises(watch.FetchError, match="non-public"):
        watch.https_fetch(PAGE_URL, opener=opener)


# --------------------------------------------------------------------------------------------
# Hysteresis
# --------------------------------------------------------------------------------------------


def feed(recorded: str | None = HASH_A, selector: str | None = None) -> watch.Feed:
    return watch.Feed("test.law.2024", None, "html_hash", PAGE_URL, selector, recorded)


def test_matching_hash_is_ok_after_a_single_fetch():
    fetcher, sleep = FakeFetcher(page(PAGE_V1)), Sleep()
    result = watch.check_feed(feed(html_hash(PAGE_V1)), fetcher, confirm_delay=5, sleep=sleep)
    assert result.outcome == "ok"
    assert len(fetcher.calls) == 1 and sleep.calls == []


def test_drift_is_confirmed_only_when_both_new_fetches_agree():
    fetcher, sleep = FakeFetcher(page(PAGE_V2), page(PAGE_V2)), Sleep()
    result = watch.check_feed(feed(html_hash(PAGE_V1)), fetcher, confirm_delay=5, sleep=sleep)
    assert result.outcome == "drift"
    assert result.observed_hash == html_hash(PAGE_V2)
    assert sleep.calls == [5] and len(fetcher.calls) == 2


def test_disagreeing_fetches_are_unstable_not_drift():
    fetcher = FakeFetcher(page(PAGE_V2), page(PAGE_V2.replace("amended", "re-amended")))
    result = watch.check_feed(feed(html_hash(PAGE_V1)), fetcher, sleep=Sleep())
    assert result.outcome == "unstable" and result.observed_hash is None


def test_a_page_that_flips_back_to_the_recorded_version_is_unstable():
    result = watch.check_feed(feed(html_hash(PAGE_V1)), FakeFetcher(page(PAGE_V2), page(PAGE_V1)), sleep=Sleep())
    assert result.outcome == "unstable"


def test_failed_first_fetch_is_a_watch_error_without_a_confirmation_fetch():
    fetcher, sleep = FakeFetcher(watch.FetchError("HTTP 403 Forbidden", status=403)), Sleep()
    result = watch.check_feed(feed(), fetcher, sleep=sleep)
    assert result.outcome == "watch_error" and "403" in result.detail
    assert len(fetcher.calls) == 1 and sleep.calls == []


def test_failed_confirmation_fetch_is_a_watch_error():
    result = watch.check_feed(feed(html_hash(PAGE_V1)), FakeFetcher(page(PAGE_V2), watch.FetchError("timed out")), sleep=Sleep())
    assert result.outcome == "watch_error" and "confirmation fetch failed" in result.detail


def test_bot_challenge_page_is_a_watch_error_not_drift():
    challenge = page("<html><body><h1>Checking your browser</h1></body></html>")
    result = watch.check_feed(feed(html_hash(PAGE_V1, "#law"), "#law"), FakeFetcher(challenge), sleep=Sleep())
    assert result.outcome == "watch_error" and "matched no element" in result.detail


def test_fetcher_receives_the_timeout_and_the_accept_header_of_the_feed_type():
    fetcher = FakeFetcher(page(PAGE_V1))
    watch.check_feed(feed(html_hash(PAGE_V1)), fetcher, timeout=7.5, sleep=Sleep())
    assert fetcher.calls == [(PAGE_URL, 7.5, watch.ACCEPT_HEADERS["html_hash"])]


# --------------------------------------------------------------------------------------------
# --update: surgical rewrite of the source YAML
# --------------------------------------------------------------------------------------------


def test_update_after_ok_rewrites_only_last_checked(tmp_path):
    path = write_source(tmp_path, content_hash=html_hash(PAGE_V1))
    original = path.read_bytes()
    code, _, _ = run(tmp_path, page(PAGE_V1), update=True)
    assert code == 0
    assert path.read_bytes() == original.replace(b'last_checked: "2026-12-15"', b'last_checked: "2026-12-18"')


def test_update_after_drift_flags_the_source_and_keeps_the_verified_baseline(tmp_path):
    path = write_source(tmp_path, content_hash=html_hash(PAGE_V1))
    original = path.read_bytes()
    code, out, _ = run(tmp_path, page(PAGE_V2), page(PAGE_V2), update=True)
    assert code == 1
    assert path.read_bytes() == original.replace(b'watch_status: "ok"', b'watch_status: "watch_error"')
    assert "--source test.law.2024 --accept" in out


def test_update_after_a_fetch_error_only_sets_watch_status(tmp_path):
    path = write_source(tmp_path, content_hash=html_hash(PAGE_V1))
    original = path.read_bytes()
    code, _, _ = run(tmp_path, watch.FetchError("HTTP 503"), update=True)
    assert code == 3
    assert path.read_bytes() == original.replace(b'watch_status: "ok"', b'watch_status: "watch_error"')


def test_accept_records_the_confirmed_hash_as_the_new_baseline(tmp_path):
    old, new = html_hash(PAGE_V1), html_hash(PAGE_V2)
    path = write_source(tmp_path, content_hash=old)
    original = path.read_bytes()
    code, out, _ = run(tmp_path, page(PAGE_V2), page(PAGE_V2), source_ids=["test.law.2024"], accept=True)
    assert code == 0
    expected = original.replace(old.encode(), new.encode()).replace(b'last_checked: "2026-12-15"', b'last_checked: "2026-12-18"')
    assert path.read_bytes() == expected
    assert "accepted" in out


def test_accept_never_records_an_unstable_hash(tmp_path):
    path = write_source(tmp_path, content_hash=html_hash(PAGE_V1))
    original = path.read_bytes()
    code, _, _ = run(tmp_path, page(PAGE_V2), page(PAGE_V2 + "<p>x</p>"), source_ids=["test.law.2024"], accept=True)
    assert code == 3
    assert path.read_bytes() == original.replace(b'watch_status: "ok"', b'watch_status: "watch_error"')


def test_accept_requires_explicit_source_ids(tmp_path):
    write_source(tmp_path)
    code, out, fetcher = run(tmp_path, accept=True)
    assert code == 2 and "--accept requires" in out and fetcher.calls == []


def test_rewrite_preserves_crlf_comments_quoting_and_inserts_missing_fields():
    text = (
        'id: "x.y"\r\n'
        "watch_feed:  # feed\r\n"
        "  feed_type: html_hash\r\n"
        "  url: 'https://www.nist.gov/privacy-framework'\r\n"
        "  last_checked: '2026-12-15'   # set by the watcher\r\n"
        f"  content_hash: {HASH_A}\r\n"
        "\r\n"
        "  # trailing comment\r\n"
        "verification:\r\n"
        '  verified_at: "2026-12-15"\r\n'
    )
    new, changed = watch.rewrite_watch_feed(text, {"content_hash": HASH_B, "last_checked": "2026-12-18", "watch_status": "watch_error"})
    expected = text.replace("last_checked: '2026-12-15'", "last_checked: '2026-12-18'").replace(
        f"content_hash: {HASH_A}\r\n", f'content_hash: {HASH_B}\r\n  watch_status: "watch_error"\r\n'
    )
    assert new == expected
    assert changed == ["content_hash", "last_checked", "watch_status"]


def test_rewrite_fills_an_empty_value_and_keeps_its_comment():
    text = 'watch_feed:\n  feed_type: "html_hash"\n  content_hash:   # recorded by lgrc watch --accept\n  last_checked: "2026-12-15"\n'
    new, changed = watch.rewrite_watch_feed(text, {"content_hash": HASH_B})
    assert new == text.replace("content_hash:   #", f'content_hash: "{HASH_B}"   #')
    assert changed == ["content_hash"]


def test_rewrite_does_not_insert_the_default_watch_status():
    text = f'watch_feed:\n  feed_type: "html_hash"\n  last_checked: "2026-12-15"\n  content_hash: "{HASH_A}"\n'
    new, changed = watch.rewrite_watch_feed(text, {"last_checked": "2026-12-15", "watch_status": "ok"})
    assert (new, changed) == (text, [])


@pytest.mark.parametrize(
    "text",
    [
        'watch_feed: {feed_type: html_hash, last_checked: "2026-12-15"}\n',
        "watch_feed:\n  feed_type: html_hash\n  last_checked: >-\n    2026-12-15\n",
        "watch_feed:\n  feed_type: html_hash\n  last_checked: &d '2026-12-15'\n",
        "watch_feed:\n  feed_type: html_hash\n  last_checked: '2026-12-15'\n  last_checked: '2026-12-16'\n",
        "id: x\n",
    ],
)
def test_rewrite_refuses_yaml_it_cannot_edit_line_by_line(text):
    with pytest.raises(watch.WatchConfigError):
        watch.rewrite_watch_feed(text, {"last_checked": "2026-12-18"})


@pytest.mark.parametrize(
    "updates", [{"watch_status": "drift"}, {"content_hash": "md5:abc"}, {"last_checked": "18/12/2026"}, {"url": "https://x.org"}]
)
def test_rewrite_refuses_values_outside_the_schema(updates):
    text = f'watch_feed:\n  last_checked: "2026-12-15"\n  watch_status: "ok"\n  content_hash: "{HASH_A}"\n'
    with pytest.raises(watch.WatchConfigError):
        watch.rewrite_watch_feed(text, updates)


def test_update_refuses_unsupported_yaml_before_fetching(tmp_path):
    path = write_source(tmp_path)
    original = path.read_text(encoding="utf-8").replace('  last_checked: "2026-12-15"\n', "  last_checked: >-\n    2026-12-15\n")
    path.write_text(original, encoding="utf-8")
    code, out, fetcher = run(tmp_path, update=True)
    assert code == 2 and "cannot be updated in place" in out
    assert fetcher.calls == [] and path.read_text(encoding="utf-8") == original


def test_update_refuses_to_write_through_a_symlink(tmp_path):
    real = write_source(tmp_path / "elsewhere")
    sources = tmp_path / "ws/library/sources"
    sources.mkdir(parents=True)
    (sources / real.name).symlink_to(real)
    code, out, fetcher = run(tmp_path / "ws", update=True)
    assert code == 2 and "symlink" in out and fetcher.calls == []


def test_update_never_touches_manual_feeds(workspace):
    sources = sorted((workspace / "library/sources").glob("*.yaml"))
    for path in sources[:2]:
        text = path.read_text(encoding="utf-8")
        assert 'feed_type: "manual"' in text
    before = {path: path.read_bytes() for path in sources}
    manual_ids = [read_yaml(path)["id"] for path in sources[:2]]
    code, out, fetcher = run(workspace, update=True, source_ids=manual_ids)
    assert code == 0 and fetcher.calls == [] and out.count("manual") >= 2
    assert {path: path.read_bytes() for path in sources} == before


def test_drift_fails_clean_only_golden_evals_until_the_new_baseline_is_accepted(workspace):
    """End to end: a flagged drift reaches the compiled graph and blocks validation; --accept clears it."""
    sid = "uk.uk-gdpr.2018"
    path = workspace / f"library/sources/{sid}.yaml"
    text = path.read_text(encoding="utf-8")
    assert '  feed_type: "manual"\n' in text and '  watch_status: "ok"\n' in text
    old, new = html_hash(PAGE_V1, "#law"), html_hash(PAGE_V2, "#law")
    text = text.replace('  feed_type: "manual"\n', '  feed_type: "html_hash"\n')
    text = text.replace('  watch_status: "ok"\n', f'  watch_status: "ok"\n  selector: "#law"\n  content_hash: "{old}"\n')
    path.write_text(text, encoding="utf-8")
    graph, errors = compile_workspace(workspace, REF_DATE, deterministic=True)
    assert not errors, errors
    assert graph["sources"][sid]["_compiled"]["drift_status"] == "clean"

    code, _, _ = run(workspace, page(PAGE_V2), page(PAGE_V2), source_ids=[sid], update=True)
    assert code == 1
    assert read_yaml(path)["watch_feed"]["content_hash"] == old
    _, errors = compile_workspace(workspace, REF_DATE, deterministic=True)
    assert errors and all(f"Source drift violation (clean_only): ['{sid}']" in error for error in errors), errors

    code, _, _ = run(workspace, page(PAGE_V2), page(PAGE_V2), source_ids=[sid], accept=True)
    assert code == 0
    graph, errors = compile_workspace(workspace, REF_DATE, deterministic=True)
    assert not errors, errors
    assert graph["sources"][sid]["_compiled"]["drift_status"] == "clean"
    assert graph["sources"][sid]["watch_feed"]["content_hash"] == new


# --------------------------------------------------------------------------------------------
# Configuration, exit codes and the command line
# --------------------------------------------------------------------------------------------


def test_the_library_watch_configuration_loads_cleanly():
    feeds, problems = watch.load_feeds(ROOT)
    assert not problems, problems
    assert len(feeds) == len(list((ROOT / "library/sources").glob("*.yaml")))


@pytest.mark.parametrize(
    "edit, message",
    [
        ({"url": "https://10.0.0.1/law"}, "IP-literal"),
        ({"url": "http://www.legislation.gov.uk/x"}, "only https"),
        ({"content_hash": "sha256:short"}, "sha256:<64"),
        ({"feed_type": "pdf_sha256", "selector": "#law"}, "selector is only supported"),
        ({"feed_type": "carrier_pigeon"}, "is not one of"),
    ],
)
def test_invalid_watch_configuration_is_reported_before_fetching(tmp_path, edit, message):
    write_source(tmp_path, **edit)
    code, out, fetcher = run(tmp_path)
    assert code == 2 and message in out and fetcher.calls == []


def test_missing_content_hash_points_to_probe_and_accept(tmp_path):
    path = write_source(tmp_path)
    path.write_text(path.read_text(encoding="utf-8").replace(f'  content_hash: "{HASH_A}"\n', ""), encoding="utf-8")
    code, out, _ = run(tmp_path)
    assert code == 2 and "--probe" in out and "--accept" in out


def test_accept_can_record_the_first_baseline(tmp_path):
    path = write_source(tmp_path)
    path.write_text(path.read_text(encoding="utf-8").replace(f'  content_hash: "{HASH_A}"\n', ""), encoding="utf-8")
    code, _, _ = run(tmp_path, page(PAGE_V1), page(PAGE_V1), source_ids=["test.law.2024"], accept=True)
    assert code == 0
    assert read_yaml(path)["watch_feed"]["content_hash"] == html_hash(PAGE_V1)


@pytest.fixture
def fake_network(monkeypatch):
    """Replace the real fetcher used by the CLI."""

    def install(*responses):
        fetcher = FakeFetcher(*responses)
        monkeypatch.setattr(watch, "https_fetch", fetcher)
        return fetcher

    return install


def test_cli_exit_0_when_everything_matches(tmp_path, fake_network, capsys):
    write_source(tmp_path, content_hash=html_hash(PAGE_V1))
    fake_network(page(PAGE_V1))
    assert cli.main(["watch", "--root", str(tmp_path), "--confirm-delay", "0"]) == 0
    assert "1 ok" in capsys.readouterr().out


def test_cli_exit_0_for_manual_feeds_only(tmp_path, fake_network, capsys):
    write_source(tmp_path, feed_type="manual")
    fetcher = fake_network()
    assert cli.main(["watch", "--root", str(tmp_path)]) == 0
    assert fetcher.calls == [] and "1 manual" in capsys.readouterr().out


def test_cli_exit_1_on_drift_even_when_another_feed_failed(tmp_path, fake_network, capsys):
    write_source(tmp_path, "a.drift.2024", content_hash=html_hash(PAGE_V1))
    write_source(tmp_path, "b.error.2024", content_hash=html_hash(PAGE_V1))
    fake_network(page(PAGE_V2), page(PAGE_V2), watch.FetchError("HTTP 403 Forbidden", status=403))
    assert cli.main(["watch", "--root", str(tmp_path), "--confirm-delay", "0"]) == 1
    out = capsys.readouterr().out
    assert "1 drift" in out and "1 watch_error" in out


@pytest.mark.parametrize(
    "responses",
    [
        (watch.FetchError("HTTP 403 Forbidden", status=403),),
        (page(PAGE_V2), page(PAGE_V2.replace("amended", "changed again"))),
    ],
    ids=["fetch-error", "unstable"],
)
def test_cli_exit_3_when_a_feed_cannot_be_checked(tmp_path, fake_network, responses):
    write_source(tmp_path, content_hash=html_hash(PAGE_V1))
    fake_network(*responses)
    assert cli.main(["watch", "--root", str(tmp_path), "--confirm-delay", "0"]) == 3


@pytest.mark.parametrize(
    "argv",
    [
        ["--source", "no.such.source"],
        ["--accept"],
        ["--update", "--probe", "https://www.nist.gov/privacy-framework"],
        ["--feed-type", "rss"],
        ["--selector", "#law"],
        ["--probe", "http://www.nist.gov/privacy-framework"],
        ["--probe", "https://www.nist.gov/privacy-framework", "--feed-type", "pdf_sha256", "--selector", "#x"],
    ],
)
def test_cli_exit_2_on_usage_errors(tmp_path, fake_network, argv):
    write_source(tmp_path)
    fetcher = fake_network()
    assert cli.main(["watch", "--root", str(tmp_path), *argv]) == 2
    assert fetcher.calls == []


@pytest.mark.parametrize("argv", [["--timeout", "0"], ["--confirm-delay", "-1"], ["--feed-type", "manual"]])
def test_cli_rejects_bad_option_values(argv):
    with pytest.raises(SystemExit) as info:
        cli.main(["watch", *argv])
    assert info.value.code == 2


def test_cli_refuses_selector_feeds_without_beautifulsoup(tmp_path, monkeypatch, fake_network, capsys):
    monkeypatch.setitem(sys.modules, "bs4", None)
    write_source(tmp_path, selector="#law")
    fetcher = fake_network()
    assert cli.main(["watch", "--root", str(tmp_path)]) == 2
    assert fetcher.calls == []
    assert "beautifulsoup4" in capsys.readouterr().err


def test_cli_json_report(tmp_path, fake_network, capsys):
    write_source(tmp_path, content_hash=html_hash(PAGE_V1))
    fake_network(page(PAGE_V2), page(PAGE_V2))
    assert cli.main(["watch", "--root", str(tmp_path), "--confirm-delay", "0", "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["canonicalization"] == "lgrc-canon-v1"
    assert report["exit_code"] == 1 and report["summary"]["drift"] == 1
    (result,) = report["results"]
    assert result["source_id"] == "test.law.2024" and result["path"] == "library/sources/test.law.2024.yaml"
    assert result["outcome"] == "drift" and result["observed_hash"] == html_hash(PAGE_V2)
    assert [fetch["status"] for fetch in result["fetches"]] == [200, 200]
    assert result["updated_fields"] == []


def test_probe_prints_two_hashes_and_writes_nothing(tmp_path, monkeypatch, fake_network, capsys):
    monkeypatch.chdir(tmp_path)
    fetcher = fake_network(page(PAGE_V1), page(PAGE_V1.replace("10:00", "10:05")))
    assert cli.main(["watch", "--probe", PAGE_URL, "--selector", "#law", "--confirm-delay", "0"]) == 0
    out = capsys.readouterr().out
    assert out.count(html_hash(PAGE_V1, "#law")) == 3 and "stable" in out
    assert len(fetcher.calls) == 2
    assert list(tmp_path.iterdir()) == []


def test_probe_reports_an_unstable_page(fake_network, capsys):
    fake_network(page(PAGE_V1), page(PAGE_V1.replace("10:00", "10:05")))
    assert cli.main(["watch", "--probe", PAGE_URL, "--confirm-delay", "0", "--json"]) == 3
    report = json.loads(capsys.readouterr().out)
    assert report["stable"] is False and report["content_hash"] is None
    assert [fetch["hash"] for fetch in report["fetches"]] == [html_hash(PAGE_V1), html_hash(PAGE_V1.replace("10:00", "10:05"))]


def test_probe_reports_fetch_errors_with_their_http_status(fake_network, capsys):
    fake_network(watch.FetchError("HTTP 403 Forbidden", status=403, content_type="text/html"), page(PAGE_V1))
    assert cli.main(["watch", "--probe", PAGE_URL, "--confirm-delay", "0", "--json"]) == 3
    report = json.loads(capsys.readouterr().out)
    assert report["fetches"][0]["status"] == 403 and "403" in report["fetches"][0]["error"]


def test_watch_is_registered_on_the_lgrc_parser():
    argv = ["watch", "--source", "a.b", "c.d", "--source", "e.f", "--update", "--timeout", "7", "--confirm-delay", "0", "--json"]
    args = cli.build_parser().parse_args(argv)
    assert args.sources == ["a.b", "c.d", "e.f"]
    assert args.update and args.as_json and not args.accept
    assert (args.timeout, args.confirm_delay) == (7.0, 0.0)
    assert args.func is watch.cmd_watch
