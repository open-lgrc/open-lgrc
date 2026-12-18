"""Tests for the source-change watcher (``lgrc watch``).

No test reaches the internet. Checks go through an injected fake fetcher; the fetch policy is
exercised through a fake urllib opener, a patched resolver, local socket pairs and a local server on
127.0.0.1. The output tests run ``lgrc`` in a subprocess with a fake fetcher.

Workspaces are built in tmp_path. Only the two library contract tests read library/, and they check
rules that every valid library must meet (its URLs pass the fetch policy, its watch configuration
loads), not what the library contains today.
"""

from __future__ import annotations

import codecs
import datetime as dt
import email.message
import errno
import hashlib
import http.client
import io
import ipaddress
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import types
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
TODAY_EPOCH = str(int(dt.datetime(2026, 12, 18, tzinfo=dt.timezone.utc).timestamp()))

PAGE_V1 = "<html><body><nav>Menu</nav><div id='law'><p>Art. 5 text</p></div><footer>Generated 10:00</footer></body></html>"
PAGE_V2 = PAGE_V1.replace("Art. 5 text", "Art. 5 amended text")
CHALLENGE = "<html><body><h1>Please enable JavaScript and cookies to continue</h1></body></html>"
CHALLENGE_TEXT = "Please enable JavaScript and cookies to continue"

SOURCE_TEMPLATE = """id: "{sid}"
schema_version: "0.1"
type: "legislation"
authority_level: "binding"
issuer: "Test issuer"
jurisdiction: "GB"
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


class UnexpectedFetch(BaseException):
    """An unplanned fetch. A BaseException, so the watcher cannot absorb it as a watch_error."""


class FakeFetcher:
    """Returns (or raises) the queued responses in order and records every call."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls: list[tuple[str, float, str]] = []

    def __call__(self, url, *, timeout, accept):
        self.calls.append((url, timeout, accept))
        if not self.responses:
            raise UnexpectedFetch(f"unexpected fetch of {url}")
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
    """run_watch with a fake fetcher and no real sleeping; returns (exit code, stdout + stderr, fetcher)."""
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


def test_selector_html_matches_the_whole_page_rule_on_a_well_formed_page():
    """Only for well-formed markup: text after </html>, for example, is outside the html element."""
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


@pytest.mark.parametrize("label", ["base64", "hex", "zlib", "bz2", "rot13", "uu", "quopri", "undefined", "idna", "no-such-charset"])
def test_a_charset_label_that_cannot_decode_text_is_ignored(label):
    """Regression: these labels used to raise LookupError or UnicodeError out of the whole run."""
    text = "<p>חוק הגנת הפרטיות</p>"
    assert watch.decode_text(text.encode("utf-8"), f"text/html; charset={label}") == text
    meta = f'<meta charset="{label}">' + text
    assert watch.decode_text(meta.encode("utf-8"), "text/html") == meta


def test_an_unusable_charset_parameter_falls_through_to_the_meta_charset():
    text = '<meta charset="windows-1255"><p>חוק</p>'
    assert watch.decode_text(text.encode("cp1255"), "text/html; charset=base64") == text


def test_windows_only_codecs_are_ignored_on_every_platform():
    """mbcs (alias ansi) decodes with the Windows code page, so it would make the hash depend on the OS."""

    def search(name):
        if name in ("mbcs", "ansi"):
            return codecs.CodecInfo(name="mbcs", encode=codecs.latin_1_encode, decode=codecs.latin_1_decode)
        return None

    codecs.register(search)
    try:
        assert codecs.lookup("ansi").name == "mbcs"
        text = "<p>חוק</p>"
        for label in ("mbcs", "ansi"):
            assert watch.decode_text(text.encode("utf-8"), f"text/html; charset={label}") == text
    finally:
        codecs.unregister(search)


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


def test_feed_entries_without_an_identifier_fail_closed():
    """Regression: such entries all reduced to the line '|', so titles and descriptions could change unseen."""
    v1 = b'<rss version="2.0"><channel><item><title>A</title><description>old</description></item><item><title>B</title></item></channel></rss>'
    v2 = v1.replace(b"old", b"completely new text").replace(b"<title>A</title>", b"<title>Z</title>")
    for body in (v1, v2):
        with pytest.raises(watch.CanonicalizationError, match="entry 1 has no identifier"):
            watch.content_hash("rss", body)


def test_a_feed_without_any_date_fails_closed_and_a_partly_dated_feed_is_accepted():
    undated = b'<rss version="2.0"><channel><item><guid>urn:a</guid></item><item><guid>urn:b</guid></item></channel></rss>'
    with pytest.raises(watch.CanonicalizationError, match="no feed entry has a date"):
        watch.content_hash("rss", undated)
    partly = undated.replace(b"<guid>urn:a</guid>", b"<guid>urn:a</guid><pubDate>Mon, 05 Jan 2026</pubDate>")
    assert watch.feed_canonical_lines(partly) == "urn:a|Mon, 05 Jan 2026\nurn:b|"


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


def test_api_uses_the_xml_rule_for_xml_and_the_text_rule_for_html():
    assert watch.api_canonical(b"<law><title>Act</title><p>Text   here</p></law>", "application/xml") == "Act Text here"
    assert watch.api_canonical(b"<html><body><p>Act</p><script>x()</script></body></html>", "text/html") == "Act"


CLML = b"""<?xml version="1.0" encoding="UTF-8"?>
<Legislation xmlns="http://www.legislation.gov.uk/namespaces/legislation" xmlns:dc="http://purl.org/dc/elements/1.1/">
<Metadata><dc:title>UK GDPR</dc:title></Metadata>
<P1group><Title>Principles relating to processing of personal data<CommentaryRef Ref="c123"/></Title>
<P1><Pnumber>5</Pnumber><P1para><Text>Personal data shall be processed lawfully.</Text></P1para></P1></P1group>
</Legislation>"""


def test_api_xml_is_its_text_content_without_markup_or_attributes():
    """Regression: html.parser read <Title> as RCDATA, so child markup and its attributes leaked into the hash."""
    text = watch.api_canonical(CLML, "application/xml;charset=utf-8")
    assert text == "UK GDPR Principles relating to processing of personal data 5 Personal data shall be processed lawfully."
    baseline = watch.content_hash("api", CLML, "application/xml")
    assert watch.content_hash("api", CLML.replace(b'Ref="c123"', b'Ref="c999"'), "application/xml") == baseline
    assert watch.content_hash("api", CLML.replace(b"<Title>", b'<Title Status="Prospective">'), "application/xml") == baseline
    assert watch.content_hash("api", CLML.replace(b"lawfully", b"fairly"), "application/xml") != baseline


def test_api_xml_text_inside_cdata_is_watched():
    """Regression: html.parser dropped CDATA sections, so a change inside one never moved the hash."""
    v1 = b'<?xml version="1.0"?><law><title>Act</title><body><![CDATA[Clause 1: original <wording>]]></body></law>'
    assert watch.api_canonical(v1, "application/xml") == "Act Clause 1: original <wording>"
    assert watch.content_hash("api", v1, "application/xml") != watch.content_hash("api", v1.replace(b"original", b"AMENDED"), "application/xml")


@pytest.mark.parametrize("content_type", ["application/xml", "text/xml; charset=utf-8", "application/atom+xml", "text/plain", None])
def test_api_xml_is_recognized_by_media_type_or_xml_declaration(content_type):
    # Under the HTML rule, the script element's content would be dropped or kept as raw markup.
    body = b'<?xml version="1.0"?><law><title>Act</title><script>Text <b>here</b></script></law>'
    assert watch.api_canonical(body, content_type) == "Act Text here"


def test_api_xhtml_still_uses_the_html_rule():
    body = b'<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><body><p>Act</p><script>x()</script></body></html>'
    assert watch.api_canonical(body, "application/xhtml+xml") == "Act"
    assert watch.api_canonical(body, "text/html; charset=utf-8") == "Act"


@pytest.mark.parametrize(
    "body, message",
    [
        (b'<?xml version="1.0"?><!DOCTYPE law [<!ENTITY a "x">]><law>&a;</law>', "DOCTYPE"),
        (b'<?xml version="1.0"?><law><p>unclosed</law>', "invalid XML"),
        (b'<?xml version="1.0"?><law><p id="only-attributes"/></law>', "no text content"),
    ],
)
def test_api_xml_refuses_dtds_broken_xml_and_documents_without_text(body, message):
    with pytest.raises(watch.CanonicalizationError, match=message):
        watch.content_hash("api", body, "application/xml")


def xml_declaring(encoding: str) -> bytes:
    return (
        f'<?xml version="1.0" encoding="{encoding}"?>'
        '<rss version="2.0"><channel><item><guid>urn:a</guid><pubDate>Mon, 05 Jan 2026</pubDate></item></channel></rss>'
    ).encode("ascii")


@pytest.mark.parametrize(
    "encoding, reason",
    [
        ("base64", "which is not a known text encoding"),  # a binary transform: LookupError
        ("text", "which is not a known text encoding"),  # an unknown name: LookupError
        ("shift_jis", "which cannot be read: multi-byte encodings are not supported"),  # ValueError
        ("utf-32", "which cannot be read: multi-byte encodings are not supported"),  # ValueError
        ("undefined", "which cannot be read: undefined encoding"),  # UnicodeError
    ],
)
@pytest.mark.parametrize("feed_type", ["rss", "api"])
def test_an_xml_declaration_naming_an_unreadable_encoding_is_a_canonicalization_error(feed_type, encoding, reason):
    """Regression: expat raised LookupError, ValueError or UnicodeError, which only observe()'s catch-all caught."""
    with pytest.raises(watch.CanonicalizationError, match=f"^the XML declaration names the encoding '{encoding}', {reason}"):
        watch.content_hash(feed_type, xml_declaring(encoding), "application/xml")


def test_an_xml_declaration_naming_a_readable_single_byte_encoding_still_parses():
    assert watch.feed_canonical_lines(xml_declaring("windows-1255")) == "urn:a|Mon, 05 Jan 2026"


def test_a_feed_declaring_an_unreadable_encoding_is_a_watch_error_with_a_clear_message(tmp_path):
    write_source(tmp_path, feed_type="rss")
    feed_body = watch.FetchResult(url=PAGE_URL, final_url=PAGE_URL, status=200, content_type="application/rss+xml", body=xml_declaring("base64"))
    code, out, _ = run(tmp_path, feed_body)
    assert code == 3
    assert "watch_error test.law.2024" in out
    assert "the XML declaration names the encoding 'base64', which is not a known text encoding" in out
    assert "could not be canonicalized" not in out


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
    (
        "api",
        "application/xml",
        None,
        b'<?xml version="1.0" encoding="UTF-8"?>\n'
        b'<Legislation xmlns="http://www.legislation.gov.uk/namespaces/legislation"><Title>Principles<CommentaryRef Ref="c1"/>'
        b" of processing</Title>\n"
        b'<P1 id="article-5"><Pnumber>5</Pnumber><Text><![CDATA[Personal data shall be processed <lawfully>.]]></Text></P1>'
        b"<!-- editorial note --></Legislation>\n",
        b"Principles of processing 5 Personal data shall be processed <lawfully>.",
        "sha256:786ac07e3cf25a4f143eeb13fe9c02c52543f1452301a99ba29fcd700e8f282c",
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
        "https://www.legislation.gov.uk./x",
        "https://printer.local/x",
        "https://metadata.google.internal/x",
        "https://user:secret@www.legislation.gov.uk/x",
        "https://www.legislation.gov.uk/a b",
        "https://www.legislation.gov.uk:0/x",
        "https://www.gov.il/\ud800",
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


HEBREW_URL = "https://www.gov.il/he/חוק?q=ק#א"
HEBREW_WIRE = "https://www.gov.il/he/%D7%97%D7%95%D7%A7?q=%D7%A7#%D7%90"


@pytest.mark.parametrize(
    "url, wire",
    [
        (PAGE_URL, PAGE_URL),
        ("https://www.legislation.gov.uk/a%20b?x=1&y=[2]", "https://www.legislation.gov.uk/a%20b?x=1&y=[2]"),
        (HEBREW_URL, HEBREW_WIRE),
        ("https://www.gov.il/a%20b/ק", "https://www.gov.il/a%20b/%D7%A7"),
        ("https://bücher.example.org:8443/é", "https://xn--bcher-kva.example.org:8443/%C3%A9"),
    ],
)
def test_ascii_url_percent_encodes_non_ascii_characters_and_keeps_ascii_urls(url, wire):
    assert watch.ascii_url(url) == wire


def test_a_non_ascii_url_is_requested_in_ascii_form():
    """Regression: http.client could not encode the request line, and the error ended the whole run."""
    opener = FakeOpener({HEBREW_WIRE: FakeHTTPResponse(b"<p>law</p>")})
    result = watch.https_fetch(HEBREW_URL, opener=opener)
    assert (result.url, result.final_url) == (HEBREW_URL, HEBREW_WIRE)
    assert opener.requests[0].selector.isascii()


def test_a_non_ascii_url_reaches_the_address_guard_through_the_real_opener(monkeypatch):
    resolved, request_targets = [], []
    real_putrequest = http.client.HTTPConnection.putrequest

    def recording_putrequest(self, method, url, *args, **kwargs):
        request_targets.append(url)
        return real_putrequest(self, method, url, *args, **kwargs)

    monkeypatch.setattr(http.client.HTTPConnection, "putrequest", recording_putrequest)
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, *a, **k: resolved.append(host) or _addrinfo("127.0.0.1")(host, port))
    monkeypatch.setattr(socket, "create_connection", lambda *args, **kwargs: pytest.fail("connected without the address guard"))
    with pytest.raises(watch.FetchError, match="non-public address"):
        watch.https_fetch(HEBREW_URL, timeout=5)
    assert request_targets == ["/he/%D7%97%D7%95%D7%A7?q=%D7%A7"]
    assert resolved == ["www.gov.il"]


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
    """Enough of http.client.HTTPResponse for https_fetch; counts the reads and the bytes handed out.

    ``drip`` caps the bytes returned per read, as a slow server would.
    """

    def __init__(self, body: bytes = b"", *, status: int = 200, headers: dict[str, str] | None = None, endless: bool = False, drip=None):
        self.status = status
        self.headers = email.message.Message()
        for key, value in (headers if headers is not None else {"Content-Type": "text/html; charset=utf-8"}).items():
            self.headers[key] = value
        self._body = io.BytesIO(body)
        self._endless = endless
        self._drip = drip
        self.bytes_served = 0
        self.reads = 0

    def read1(self, size: int = -1) -> bytes:
        self.reads += 1
        if self._endless:
            data = b"a" * size
        else:
            data = self._body.read(size if self._drip is None else min(size, self._drip))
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


class FakeClock:
    """A monotonic clock that advances ``step`` seconds every time it is read."""

    def __init__(self, step: float):
        self.now = 1000.0
        self.step = step

    def __call__(self) -> float:
        self.now += self.step
        return self.now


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
        ("https://evileuropa.eu/x", "leaves europa.eu"),
        ("https://europa.eu.evil.example.org/x", "leaves europa.eu"),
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


def test_the_deadline_is_checked_after_every_read_of_the_body(monkeypatch):
    monkeypatch.setattr(watch, "time", types.SimpleNamespace(monotonic=FakeClock(step=1.0)))
    dripping = FakeHTTPResponse(b"x" * 100, drip=1)
    with pytest.raises(watch.FetchError, match=r"timed out after 5s while reading the response"):
        watch.https_fetch(PAGE_URL, timeout=5, opener=FakeOpener({PAGE_URL: dripping}))
    assert dripping.reads < 10


def test_every_request_of_a_fetch_carries_its_one_deadline(monkeypatch):
    """The connection bounds every read of the response by this deadline, so a redirect must not restart it."""
    monkeypatch.setattr(watch, "time", types.SimpleNamespace(monotonic=FakeClock(step=0.0)))
    opener = FakeOpener({EURLEX: redirect(EURLEX, "/next"), "https://eur-lex.europa.eu/next": FakeHTTPResponse(b"<p>x</p>")})
    watch.https_fetch(EURLEX, timeout=5, opener=opener)
    assert [request.deadline for request in opener.requests] == [1005.0, 1005.0]


def test_the_deadline_is_checked_before_every_request(monkeypatch):
    monkeypatch.setattr(watch, "time", types.SimpleNamespace(monotonic=FakeClock(step=3.0)))
    opener = FakeOpener({EURLEX: redirect(EURLEX, "/next"), "https://eur-lex.europa.eu/next": FakeHTTPResponse(b"<p>x</p>")})
    with pytest.raises(watch.FetchError, match=r"timed out after 5s\Z"):
        watch.https_fetch(EURLEX, timeout=5, opener=opener)
    assert [request.full_url for request in opener.requests] == [EURLEX]


def _socket_response(head_and_body: bytes, *, hold: threading.Event | None = None):
    """A real http.client.HTTPResponse over a socket pair; the server writes, then waits for ``hold``."""
    client, server = socket.socketpair()

    def serve():
        server.sendall(head_and_body)
        if hold is not None:
            hold.wait(10)
        server.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    client.settimeout(2.0)
    response = http.client.HTTPResponse(client, method="GET")
    response.begin()
    return response, client, thread


def test_one_read_returns_what_has_arrived_instead_of_waiting_for_a_whole_chunk():
    """Regression: read(64 KiB) kept calling recv until 64 KiB arrived, so a server sending one byte at a
    time could hold a fetch for up to 65,536 socket timeouts."""
    hold = threading.Event()
    response, client, thread = _socket_response(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: 10\r\n\r\na", hold=hold)
    try:
        # The deadline has passed: the only correct result is to stop after the first read returns.
        with pytest.raises(watch.FetchError, match="while reading the response"):
            watch._read_capped(response, watch.MAX_RESPONSE_BYTES, float("-inf"), PAGE_URL, 1.0)
    finally:
        hold.set()
        thread.join()
        response.close()
        client.close()


def test_a_response_shorter_than_its_content_length_is_a_fetch_error():
    response, client, thread = _socket_response(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: 10\r\n\r\nabc")
    try:
        with pytest.raises(watch.FetchError, match="7 bytes short of its Content-Length"):
            watch._read_capped(response, watch.MAX_RESPONSE_BYTES, float("inf"), PAGE_URL, 1.0)
    finally:
        thread.join()
        response.close()
        client.close()


@pytest.mark.parametrize(
    "wire",
    [b"a\r\nabc", b"3\r\nabc\r\n", b"3\r\nabc\r\n2"],
    ids=["inside-a-chunk", "between-chunks", "inside-a-chunk-size-line"],
)
def test_a_chunked_body_cut_off_before_its_last_chunk_is_a_fetch_error(wire):
    response, client, thread = _socket_response(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nTransfer-Encoding: chunked\r\n\r\n" + wire)
    try:
        with pytest.raises(watch.FetchError, match="reading the response failed: IncompleteRead"):
            watch._read_capped(response, watch.MAX_RESPONSE_BYTES, float("inf"), PAGE_URL, 1.0)
    finally:
        thread.join()
        response.close()
        client.close()


def test_a_body_delimited_by_the_connection_closing_cannot_be_checked_for_truncation():
    """The documented limit of section 3.5: without Content-Length or chunks, an early close looks like the end."""
    response, client, thread = _socket_response(b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n\r\nabc")
    try:
        assert watch._read_capped(response, watch.MAX_RESPONSE_BYTES, float("inf"), PAGE_URL, 1.0) == b"abc"
    finally:
        thread.join()
        response.close()
        client.close()


PAYLOAD = b"<p>" + b"a" * 33 + b"</p>"
FRAMINGS = {
    "content-length": (b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: 40\r\n\r\n", PAYLOAD),
    "chunked": (b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nTransfer-Encoding: chunked\r\n\r\n", b"28\r\n" + PAYLOAD + b"\r\n0\r\n\r\n"),
    "close-delimited": (b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\n\r\n", PAYLOAD),
}
SLOW_TIMEOUT = 0.5
# Under SLOW_TIMEOUT, so a socket timeout that is reset to the whole timeout before every read never fires.
SLOW_INTERVAL = 0.45


def _serve_one_request(listener: socket.socket, head: bytes, drip: bytes, interval: float, stop: threading.Event) -> None:
    """Read one request, send ``head``, then ``drip`` one byte every ``interval`` seconds (all at once if 0)."""
    try:
        conn, _ = listener.accept()
    except OSError:
        return
    with conn:
        try:
            conn.settimeout(10)
            request = b""
            while b"\r\n\r\n" not in request:
                data = conn.recv(4096)
                if not data:
                    return
                request += data
            if not interval:
                conn.sendall(head + drip)
                return
            conn.sendall(head)
            for byte in drip:
                if stop.wait(interval):
                    return
                conn.sendall(bytes([byte]))
        except OSError:
            return


@pytest.fixture
def local_server(monkeypatch):
    """Send the real opener's next connection to a one-request server on 127.0.0.1, without TLS.

    The resolver answers with a public address, so the address guard passes; the connection then goes to the local
    server, and TLS is skipped. Everything else is the default opener: urllib, http.client and the watch classes.
    """
    started = []

    def start(head: bytes, drip: bytes = b"", interval: float = 0.0) -> None:
        listener = socket.create_server(("127.0.0.1", 0))
        listener.settimeout(10)
        stop = threading.Event()
        thread = threading.Thread(target=_serve_one_request, args=(listener, head, drip, interval, stop), daemon=True)
        thread.start()
        started.append((listener, stop, thread))
        address = listener.getsockname()

        def connect(remote, timeout=None, source_address=None):
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(timeout)
            sock.connect(address)
            return sock

        monkeypatch.setattr(socket, "getaddrinfo", _addrinfo("93.184.216.34"))
        monkeypatch.setattr(socket, "create_connection", connect)
        monkeypatch.setattr(ssl.SSLContext, "wrap_socket", lambda self, sock, **kwargs: sock)

    yield start
    for listener, stop, thread in started:
        stop.set()
        thread.join(5)
        listener.close()


@pytest.mark.parametrize("framing", sorted(FRAMINGS))
def test_the_default_opener_reads_a_whole_body_of_every_framing(local_server, framing):
    head, wire = FRAMINGS[framing]
    local_server(head, wire)
    result = watch.https_fetch(PAGE_URL, timeout=5)
    assert (result.status, result.content_type, result.body) == (200, "text/html", PAYLOAD)


@pytest.mark.parametrize("framing", ["content-length", "chunked", "close-delimited", "headers"])
def test_the_timeout_bounds_every_read_of_a_response_sent_a_byte_at_a_time(local_server, framing):
    """Regression: each socket read could wait as long as the time left when the request was sent, so a server that
    sent a byte just before each timeout held a fetch for twice --timeout, and far longer while a chunk size line or
    the headers arrived, since a single read of those makes many socket reads."""
    if framing == "headers":
        head, wire = b"", b"".join(FRAMINGS["content-length"])
    else:
        head, wire = FRAMINGS[framing]
    local_server(head, wire, SLOW_INTERVAL)
    start = time.monotonic()
    with pytest.raises(watch.FetchError, match="timed out"):
        watch.https_fetch(PAGE_URL, timeout=SLOW_TIMEOUT)
    elapsed = time.monotonic() - start
    assert SLOW_TIMEOUT <= elapsed < SLOW_TIMEOUT + 0.3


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
    assert headers["user-agent"] == "open-lgrc-watch/0.1 (+https://github.com/open-lgrc/open-lgrc)"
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


def test_tls_is_1_2_or_later_with_certificate_and_host_name_checks_even_where_the_platform_allows_less(monkeypatch):
    real = ssl.create_default_context

    def permissive(*args, **kwargs):
        context = real(*args, **kwargs)
        context.minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED
        return context

    monkeypatch.setattr(ssl, "create_default_context", permissive)
    (handler,) = [handler for handler in watch.build_opener().handlers if isinstance(handler, urllib.request.HTTPSHandler)]
    context = handler._context
    assert context.minimum_version == ssl.TLSVersion.TLSv1_2
    assert context.check_hostname is True and context.verify_mode == ssl.CERT_REQUIRED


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


def test_the_real_opener_checks_every_address_before_connecting(monkeypatch):
    """The guard is wired through a private http.client hook; this fails if that wiring stops working."""
    resolved = []
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, *a, **k: resolved.append(host) or _addrinfo("127.0.0.1")(host, port))
    monkeypatch.setattr(socket, "create_connection", lambda *args, **kwargs: pytest.fail("connected without the address guard"))
    with pytest.raises(watch.FetchError, match=r"refused connection: the host resolves to a non-public address \(127\.0\.0\.1\)"):
        watch.https_fetch(PAGE_URL, timeout=5)
    assert resolved == ["www.legislation.gov.uk"]


class LegacyIPv6Address(ipaddress.IPv6Address):
    """An IPv4-mapped address as interpreters without the ipaddress fix judge it: by the IPv6 registry,
    where ::ffff:0:0/96 is reserved and not global."""

    is_global = property(lambda self: False)
    is_reserved = property(lambda self: True)


@pytest.mark.parametrize("legacy_ipaddress", [False, True], ids=["this-interpreter", "legacy-ipaddress"])
def test_ipv4_mapped_addresses_are_judged_by_their_ipv4_address(monkeypatch, legacy_ipaddress):
    if legacy_ipaddress:
        real = ipaddress.ip_address
        monkeypatch.setattr(ipaddress, "ip_address", lambda address: LegacyIPv6Address(address) if ":" in str(address) else real(address))
    watch._require_public_address("::ffff:93.184.216.34")
    for address in ("::ffff:127.0.0.1", "::ffff:10.0.0.7", "::ffff:169.254.169.254"):
        with pytest.raises(watch.UnsafeURLError, match="non-public"):
            watch._require_public_address(address)


def test_refused_connection_becomes_a_fetch_error():
    opener = FakeOpener({PAGE_URL: watch.UnsafeURLError("the host resolves to a non-public address (10.0.0.7)")})
    with pytest.raises(watch.FetchError, match="non-public"):
        watch.https_fetch(PAGE_URL, opener=opener)


def test_value_errors_from_the_http_stack_become_fetch_errors():
    opener = FakeOpener({PAGE_URL: UnicodeEncodeError("ascii", "ח", 0, 1, "ordinal not in range(128)")})
    with pytest.raises(watch.FetchError, match="request failed"):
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


def test_an_unexpected_fetcher_exception_is_a_watch_error():
    result = watch.check_feed(feed(), FakeFetcher(RuntimeError("socket wrapper bug")), sleep=Sleep())
    assert result.outcome == "watch_error" and "RuntimeError: socket wrapper bug" in result.detail


def test_fetcher_receives_the_timeout_and_the_accept_header_of_the_feed_type():
    fetcher = FakeFetcher(page(PAGE_V1))
    watch.check_feed(feed(html_hash(PAGE_V1)), fetcher, timeout=7.5, sleep=Sleep())
    assert fetcher.calls == [(PAGE_URL, 7.5, watch.ACCEPT_HEADERS["html_hash"])]


def test_an_unexpected_failure_while_canonicalizing_is_a_watch_error_and_the_run_goes_on(tmp_path, monkeypatch):
    """Regression: an exception other than CanonicalizationError escaped observe() and ended the run."""
    write_source(tmp_path, "a.odd.2024", content_hash=html_hash(PAGE_V1))
    good = write_source(tmp_path, "b.good.2024", content_hash=html_hash(PAGE_V1))
    real = watch.canonical_form

    def failing_on_odd(feed_type, body, content_type=None, selector=None):
        if b"odd" in body:
            raise LookupError("'odd' is not a text encoding")
        return real(feed_type, body, content_type, selector)

    monkeypatch.setattr(watch, "canonical_form", failing_on_odd)
    code, out, _ = run(tmp_path, page(PAGE_V1 + "<p>odd</p>"), page(PAGE_V1), update=True)
    assert code == 3
    assert "watch_error a.odd.2024" in out and "LookupError: 'odd' is not a text encoding" in out
    assert "ok          b.good.2024" in out
    assert b'last_checked: "2026-12-18"' in good.read_bytes()


# --------------------------------------------------------------------------------------------
# --update: surgical rewrite of the source YAML
# --------------------------------------------------------------------------------------------


def test_update_after_ok_rewrites_only_last_checked(tmp_path):
    path = write_source(tmp_path, content_hash=html_hash(PAGE_V1))
    original = path.read_bytes()
    code, _, _ = run(tmp_path, page(PAGE_V1), update=True)
    assert code == 0
    assert path.read_bytes() == original.replace(b'last_checked: "2026-12-15"', b'last_checked: "2026-12-18"')


def test_update_after_drift_records_drift_and_keeps_the_verified_baseline(tmp_path):
    path = write_source(tmp_path, content_hash=html_hash(PAGE_V1))
    original = path.read_bytes()
    code, out, _ = run(tmp_path, page(PAGE_V2), page(PAGE_V2), update=True)
    assert code == 1
    assert path.read_bytes() == original.replace(b'watch_status: "ok"', b'watch_status: "drift"')
    assert "--source test.law.2024 --accept" in out


@pytest.mark.parametrize(
    "responses",
    [(watch.FetchError("HTTP 503"),), (page(PAGE_V2), page(PAGE_V2 + "<p>x</p>"))],
    ids=["fetch-error", "unstable"],
)
def test_update_after_a_check_that_could_not_be_completed_records_watch_error(tmp_path, responses):
    path = write_source(tmp_path, content_hash=html_hash(PAGE_V1))
    original = path.read_bytes()
    code, _, _ = run(tmp_path, *responses, update=True)
    assert code == 3
    assert path.read_bytes() == original.replace(b'watch_status: "ok"', b'watch_status: "watch_error"')


def test_a_check_that_could_not_be_completed_never_erases_a_recorded_drift(tmp_path):
    path = write_source(tmp_path, content_hash=html_hash(PAGE_V1))
    path.write_text(path.read_text(encoding="utf-8").replace('watch_status: "ok"', 'watch_status: "drift"'), encoding="utf-8")
    drifted = path.read_bytes()
    for responses in ((watch.FetchError("HTTP 503"),), (page(PAGE_V2), page(PAGE_V2 + "<p>x</p>"))):
        code, _, _ = run(tmp_path, *responses, update=True)
        assert code == 3 and path.read_bytes() == drifted
    # Once the page matches the verified baseline again, the drift is over.
    code, _, _ = run(tmp_path, page(PAGE_V1), update=True)
    assert code == 0
    expected = drifted.replace(b'watch_status: "drift"', b'watch_status: "ok"').replace(b'last_checked: "2026-12-15"', b'last_checked: "2026-12-18"')
    assert path.read_bytes() == expected


def test_accept_records_the_confirmed_hash_as_the_new_baseline(tmp_path):
    old, new = html_hash(PAGE_V1), html_hash(PAGE_V2)
    path = write_source(tmp_path, content_hash=old)
    original = path.read_bytes()
    code, out, _ = run(tmp_path, page(PAGE_V2), page(PAGE_V2), source_ids=["test.law.2024"], accept=True)
    assert code == 0
    expected = original.replace(old.encode(), new.encode()).replace(b'last_checked: "2026-12-15"', b'last_checked: "2026-12-18"')
    assert path.read_bytes() == expected
    assert "accepted" in out


def test_accept_prints_the_text_it_recorded(tmp_path):
    """Regression: --accept recorded a cookie-wall page as the baseline without showing what it hashed."""
    write_source(tmp_path, content_hash=html_hash(PAGE_V1))
    code, out, _ = run(tmp_path, page(CHALLENGE), page(CHALLENGE), source_ids=["test.law.2024"], accept=True)
    assert code == 0
    assert f'canonical text, {len(CHALLENGE_TEXT)} bytes: "{CHALLENGE_TEXT}"' in out
    assert "Read the canonical text of each accepted source before committing" in out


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


def test_rewrite_keeps_plain_style_only_for_values_that_read_back_as_strings():
    text = "watch_feed:\n  feed_type: html_hash\n  last_checked: 2026-12-15\n  watch_status: ok\n"
    new, changed = watch.rewrite_watch_feed(text, {"last_checked": "2026-12-18", "watch_status": "drift"})
    # A plain 2026-12-18 would read back as a date, not a string, so it is quoted.
    assert new == 'watch_feed:\n  feed_type: html_hash\n  last_checked: "2026-12-18"\n  watch_status: drift\n'
    assert changed == ["last_checked", "watch_status"]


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
    "updates", [{"watch_status": "stale"}, {"content_hash": "md5:abc"}, {"last_checked": "18/12/2026"}, {"url": "https://x.org"}]
)
def test_rewrite_refuses_values_outside_the_schema(updates):
    text = f'watch_feed:\n  last_checked: "2026-12-15"\n  watch_status: "ok"\n  content_hash: "{HASH_A}"\n'
    with pytest.raises(watch.WatchConfigError):
        watch.rewrite_watch_feed(text, updates)


@pytest.mark.parametrize("status", ["ok", "drift", "watch_error"])
def test_rewrite_accepts_every_watch_status_of_the_schema(status):
    text = 'watch_feed:\n  watch_status: "watch_error"\n' if status == "ok" else 'watch_feed:\n  watch_status: "ok"\n'
    new, changed = watch.rewrite_watch_feed(text, {"watch_status": status})
    assert new == f'watch_feed:\n  watch_status: "{status}"\n' and changed == ["watch_status"]


def test_update_refuses_unsupported_yaml_before_fetching(tmp_path):
    path = write_source(tmp_path)
    original = path.read_text(encoding="utf-8").replace('  last_checked: "2026-12-15"\n', "  last_checked: >-\n    2026-12-15\n")
    path.write_text(original, encoding="utf-8")
    code, out, fetcher = run(tmp_path, update=True)
    assert code == 2 and "cannot be updated in place" in out
    assert fetcher.calls == [] and path.read_text(encoding="utf-8") == original


@pytest.mark.parametrize(
    "old, new, message",
    [
        (f'  content_hash: "{HASH_A}"\n', f'  ? content_hash\n  : "{HASH_A}"\n', "duplicate key 'content_hash'"),
        ('  watch_status: "ok"\n', "  watch_status: ok\n    pending review\n", "does not parse to the expected document"),
    ],
    ids=["complex-key", "multi-line-plain-value"],
)
def test_update_refuses_before_fetching_a_file_whose_rewrite_would_not_read_back(tmp_path, old, new, message):
    """Regression: the dry run did not parse its result, so these failed after the fetches, outside the report."""
    path = write_source(tmp_path)
    text = path.read_text(encoding="utf-8").replace(old, new)
    path.write_text(text, encoding="utf-8")
    code, out, fetcher = run(tmp_path, source_ids=["test.law.2024"], accept=True)
    assert code == 2 and "cannot be updated in place" in out and message in out
    assert fetcher.calls == [] and path.read_text(encoding="utf-8") == text


def test_apply_updates_reports_a_parse_failure_as_a_configuration_error(tmp_path):
    path = write_source(tmp_path)
    text = path.read_text(encoding="utf-8").replace(f'  content_hash: "{HASH_A}"\n', f'  ? content_hash\n  : "{HASH_A}"\n')
    path.write_text(text, encoding="utf-8")
    with pytest.raises(watch.WatchConfigError, match="duplicate key 'content_hash'.*nothing was written"):
        watch.apply_updates(path, {"content_hash": HASH_B})
    assert path.read_text(encoding="utf-8") == text
    assert [entry.name for entry in path.parent.iterdir()] == [path.name]


def test_apply_updates_refuses_a_rewrite_that_changes_anything_else(tmp_path, monkeypatch):
    path = write_source(tmp_path)
    original = path.read_bytes()
    tampered = original.decode("utf-8").replace('last_checked: "2026-12-15"', 'last_checked: "2026-12-18"').replace("Test issuer", "Someone else")
    monkeypatch.setattr(watch, "rewrite_watch_feed", lambda text, updates: (tampered, ["last_checked"]))
    with pytest.raises(watch.WatchConfigError, match="does not parse to the expected document"):
        watch.apply_updates(path, {"last_checked": "2026-12-18"})
    assert path.read_bytes() == original
    assert [entry.name for entry in path.parent.iterdir()] == [path.name]


def test_apply_updates_checks_the_bytes_that_reached_the_disk(tmp_path, monkeypatch):
    path = write_source(tmp_path)
    original = path.read_bytes()
    real_fdopen = os.fdopen

    class DroppingLastByte:
        def __init__(self, handle):
            self.handle = handle

        def __enter__(self):
            return self

        def __exit__(self, *exc_info):
            self.handle.close()

        def write(self, data):
            return self.handle.write(data[:-1])

        def flush(self):
            self.handle.flush()

        def fileno(self):
            return self.handle.fileno()

    monkeypatch.setattr(os, "fdopen", lambda fd, mode: DroppingLastByte(real_fdopen(fd, mode)))
    with pytest.raises(watch.WatchConfigError, match="temporary file does not hold the verified text"):
        watch.apply_updates(path, {"last_checked": "2026-12-18"})
    assert path.read_bytes() == original
    assert [entry.name for entry in path.parent.iterdir()] == [path.name]


def test_a_source_that_cannot_be_written_is_reported_and_the_other_sources_are_still_updated(tmp_path, monkeypatch):
    """An OSError while writing used to escape as a traceback with exit 1, the drift code."""
    blocked = write_source(tmp_path, "a.blocked.2024", content_hash=html_hash(PAGE_V1))
    good = write_source(tmp_path, "b.good.2024", content_hash=html_hash(PAGE_V1))
    original = blocked.read_bytes()
    real_mkstemp = watch.tempfile.mkstemp

    def mkstemp(*args, **kwargs):
        if kwargs.get("prefix", "").startswith(".a.blocked"):
            raise PermissionError(13, "Permission denied")
        return real_mkstemp(*args, **kwargs)

    monkeypatch.setattr(watch.tempfile, "mkstemp", mkstemp)
    code, out, _ = run(tmp_path, page(PAGE_V1), page(PAGE_V1), update=True)
    assert code == 2 and "FAILED: [a.blocked.2024] [Errno 13] Permission denied" in out
    assert blocked.read_bytes() == original
    assert b'last_checked: "2026-12-18"' in good.read_bytes()


def test_update_refuses_to_write_through_a_symlink(tmp_path):
    real = write_source(tmp_path / "elsewhere")
    sources = tmp_path / "ws/library/sources"
    sources.mkdir(parents=True)
    (sources / real.name).symlink_to(real)
    code, out, fetcher = run(tmp_path / "ws", update=True)
    assert code == 2 and "symlink" in out and fetcher.calls == []


def test_update_never_touches_manual_feeds(tmp_path):
    paths = [write_source(tmp_path, sid, feed_type="manual") for sid in ("a.manual.2024", "b.manual.2024")]
    before = {path: path.read_bytes() for path in paths}
    code, out, fetcher = run(tmp_path, update=True)
    assert code == 0 and fetcher.calls == [] and out.count("manual") >= 2
    assert {path: path.read_bytes() for path in paths} == before


PRINCIPLE = """id: "priv.watched-test-principle"
schema_version: "0.1"
domain: "privacy"
title: "A principle grounded in the watched test source"
version: "0.1.0"
status: "active"
maturity: "beta"
consensus: "settled"
applicability:
  jurisdictions: ["GB"]
  conditions:
    all_of: ["personal_data_collection"]
rule:
  deontic: "obligation"
  summary: "Test obligation grounded in the watched test source."
grounded_in:
  - source_id: "test.law.2024"
    ref: "Art. 5"
    relation: "mandates"
counsel:
  organizational:
    - control_id: "test.watched-control"
      control: "Test control."
      waivable: false
      roles: ["counsel"]
      effort: "low"
      evidence: ["Test evidence"]
risk_profile:
  severity: "low"
  enforcement_priority: "active_enforcement"
provenance:
  ai_assisted: true
lifecycle:
  volatility: "low"
  last_verified: "2026-12-15"
  maintainers: ["@octocat"]
"""

GOLDEN_EVAL = """id: "eval.test-watched-source"
schema_version: "0.1"
title: "A golden eval that relies on the watched test source"
scenario_prompt: "A controller in Great Britain collects personal data."
system_context:
  as_of_date: "2026-12-15"
  jurisdictions: ["GB"]
  actor_roles: ["controller"]
  triggers: ["personal_data_collection"]
  risk_appetite: "balanced"
assertions:
  expected_principles: ["priv.watched-test-principle"]
  max_source_drift_allowed: "clean_only"
"""


def build_workspace(root: Path, content_hash: str) -> Path:
    """A self-contained workspace: this repository's schemas, taxonomy and runtime, one html_hash source,
    one principle grounded in it and one clean_only golden eval that uses it. Returns the source path."""
    for name in ("schemas", "taxonomy", "runtime"):
        shutil.copytree(ROOT / name, root / name, ignore=shutil.ignore_patterns(".DS_Store"))
    source = write_source(root, content_hash=content_hash, selector="#law")
    (root / "library/principles").mkdir(parents=True)
    (root / "library/principles/priv.watched-test-principle.yaml").write_text(PRINCIPLE, encoding="utf-8")
    (root / "evals").mkdir()
    (root / "evals/eval.test-watched-source.yaml").write_text(GOLDEN_EVAL, encoding="utf-8")
    return source


def test_drift_fails_clean_only_golden_evals_until_the_new_baseline_is_accepted(tmp_path):
    """End to end: a recorded drift reaches the compiled graph and blocks validation; --accept clears it."""
    sid = "test.law.2024"
    old, new = html_hash(PAGE_V1, "#law"), html_hash(PAGE_V2, "#law")
    path = build_workspace(tmp_path, old)
    graph, errors = compile_workspace(tmp_path, REF_DATE, deterministic=True)
    assert not errors, errors
    assert graph["sources"][sid]["_compiled"]["drift_status"] == "clean"

    code, _, _ = run(tmp_path, page(PAGE_V2), page(PAGE_V2), source_ids=[sid], update=True)
    assert code == 1
    assert read_yaml(path)["watch_feed"]["content_hash"] == old
    graph, errors = compile_workspace(tmp_path, REF_DATE, deterministic=True)
    assert graph["sources"][sid]["_compiled"]["drift_status"] == "drift"
    assert errors and all(f"Source drift violation (clean_only): ['{sid}']" in error for error in errors), errors

    # A later check that cannot be completed keeps the drift on record.
    code, _, _ = run(tmp_path, watch.FetchError("HTTP 503"), source_ids=[sid], update=True)
    assert code == 3 and read_yaml(path)["watch_feed"]["watch_status"] == "drift"

    code, _, _ = run(tmp_path, page(PAGE_V2), page(PAGE_V2), source_ids=[sid], accept=True)
    assert code == 0
    graph, errors = compile_workspace(tmp_path, REF_DATE, deterministic=True)
    assert not errors, errors
    assert graph["sources"][sid]["_compiled"]["drift_status"] == "clean"
    assert graph["sources"][sid]["watch_feed"]["content_hash"] == new


def test_a_failed_check_compiles_to_watch_error_and_fails_clean_only_golden_evals(tmp_path):
    sid = "test.law.2024"
    build_workspace(tmp_path, html_hash(PAGE_V1, "#law"))
    code, _, _ = run(tmp_path, watch.FetchError("HTTP 503"), source_ids=[sid], update=True)
    assert code == 3
    graph, errors = compile_workspace(tmp_path, REF_DATE, deterministic=True)
    assert graph["sources"][sid]["_compiled"]["drift_status"] == "watch_error"
    assert errors and all(f"Source drift violation (clean_only): ['{sid}']" in error for error in errors), errors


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


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="needs a non-root user so permissions apply")
def test_an_unreadable_source_file_is_a_configuration_error(tmp_path):
    path = write_source(tmp_path)
    path.chmod(0)
    try:
        code, out, fetcher = run(tmp_path)
    finally:
        path.chmod(0o644)
    assert code == 2 and "cannot be read" in out and fetcher.calls == []


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="needs a non-root user so permissions apply")
def test_an_unlistable_sources_directory_is_a_configuration_error(tmp_path):
    write_source(tmp_path)
    directory = tmp_path / "library/sources"
    directory.chmod(0)
    try:
        code, out, fetcher = run(tmp_path)
    finally:
        directory.chmod(0o755)
    assert code == 2 and fetcher.calls == []
    assert "FAILED with 1 configuration problem(s):" in out
    assert "cannot list library/sources: [Errno 13] Permission denied" in out


def test_a_source_file_whose_read_fails_during_the_preflight_is_a_configuration_error(tmp_path, monkeypatch):
    """load_feeds read the file; the preflight reads it again before any fetch, and that read fails."""
    path = write_source(tmp_path)
    real_read_bytes = Path.read_bytes

    def read_bytes(self):
        if self == path:
            raise OSError(errno.EIO, "Input/output error", str(self))
        return real_read_bytes(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    code, out, fetcher = run(tmp_path, update=True)
    assert code == 2 and fetcher.calls == []
    assert "FAILED with 1 configuration problem(s):" in out
    assert f"[test.law.2024] cannot be updated in place: [Errno {errno.EIO}] Input/output error" in out


def test_missing_content_hash_points_to_probe_and_accept(tmp_path):
    path = write_source(tmp_path)
    path.write_text(path.read_text(encoding="utf-8").replace(f'  content_hash: "{HASH_A}"\n', ""), encoding="utf-8")
    code, out, _ = run(tmp_path)
    assert code == 2 and "--probe" in out and "--accept" in out


def test_accept_can_record_the_first_baseline(tmp_path):
    path = write_source(tmp_path)
    path.write_text(path.read_text(encoding="utf-8").replace(f'  content_hash: "{HASH_A}"\n', ""), encoding="utf-8")
    code, out, _ = run(tmp_path, page(PAGE_V1), page(PAGE_V1), source_ids=["test.law.2024"], accept=True)
    assert code == 0
    assert read_yaml(path)["watch_feed"]["content_hash"] == html_hash(PAGE_V1)
    assert "as the first baseline" in out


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


@pytest.mark.parametrize("label", ["base64", "hex", "zlib", "rot13", "uu", "undefined", "idna"])
def test_cli_a_server_sending_a_non_text_charset_cannot_end_the_run(tmp_path, fake_network, monkeypatch, label):
    """Regression: a LookupError escaped as a traceback with exit 1, the drift code, and nothing was written."""
    monkeypatch.setenv("SOURCE_DATE_EPOCH", TODAY_EPOCH)
    first = write_source(tmp_path, "a.good.2024", content_hash=html_hash(PAGE_V1))
    second = write_source(tmp_path, "b.odd.2024", content_hash=html_hash(PAGE_V1))
    fake_network(page(PAGE_V1), page(PAGE_V1, content_type=f"text/html; charset={label}"))
    assert cli.main(["watch", "--root", str(tmp_path), "--update", "--confirm-delay", "0"]) == 0
    for path in (first, second):
        assert b'last_checked: "2026-12-18"' in path.read_bytes()


def test_cli_reports_an_internal_error_with_exit_2_never_1(tmp_path, monkeypatch, capsys):
    def broken(*args, **kwargs):
        raise LookupError("simulated bug")

    monkeypatch.setattr(watch, "run_watch", broken)
    assert cli.main(["watch", "--root", str(tmp_path)]) == 2
    err = capsys.readouterr().err
    assert "LookupError: simulated bug" in err and "not read as drift" in err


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
    text = watch.html_canonical_text(PAGE_V2)
    assert [(fetch["canonical_length"], fetch["canonical_excerpt"]) for fetch in result["fetches"]] == [(len(text.encode()), text)] * 2
    assert result["updated_fields"] == []


def test_probe_prints_two_hashes_and_writes_nothing(tmp_path, monkeypatch, fake_network, capsys):
    monkeypatch.chdir(tmp_path)
    fetcher = fake_network(page(PAGE_V1), page(PAGE_V1.replace("10:00", "10:05")))
    assert cli.main(["watch", "--probe", PAGE_URL, "--selector", "#law", "--confirm-delay", "0"]) == 0
    out = capsys.readouterr().out
    assert out.count(html_hash(PAGE_V1, "#law")) == 3 and "stable" in out
    assert len(fetcher.calls) == 2
    assert list(tmp_path.iterdir()) == []


def test_probe_shows_the_canonical_text_so_a_challenge_page_is_visible(fake_network, capsys):
    """Regression: a stable bot-check page looked like any other stable page."""
    fake_network(page(CHALLENGE), page(CHALLENGE))
    assert cli.main(["watch", "--probe", PAGE_URL, "--confirm-delay", "0"]) == 0
    out = capsys.readouterr().out
    assert out.count(f'canonical text, {len(CHALLENGE_TEXT)} bytes: "{CHALLENGE_TEXT}"') == 2
    assert "Read the canonical text before recording this hash" in out


def test_probe_json_carries_the_canonical_length_and_excerpt(fake_network, capsys):
    fake_network(page(CHALLENGE), page(CHALLENGE))
    assert cli.main(["watch", "--probe", PAGE_URL, "--confirm-delay", "0", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert (report["canonical_length"], report["canonical_excerpt"]) == (len(CHALLENGE_TEXT), CHALLENGE_TEXT)
    assert [fetch["canonical_excerpt"] for fetch in report["fetches"]] == [CHALLENGE_TEXT, CHALLENGE_TEXT]


def test_the_excerpt_is_the_first_200_characters_and_is_escaped_for_the_terminal(fake_network, capsys):
    hebrew = "ח"
    text = "\x1b[2J\u202e" + hebrew * 300  # an escape sequence and a right-to-left override, then 300 letters
    fake_network(page(f"<p>{text}</p>"), page(f"<p>{text}</p>"))
    assert cli.main(["watch", "--probe", PAGE_URL, "--confirm-delay", "0"]) == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\u202e" not in out
    shown = '"\\u001b[2J\\u202e' + hebrew * 195 + '"'
    assert f"canonical text, {len(text.encode())} bytes, first 200 characters: {shown}" in out
    fake_network(page(f"<p>{text}</p>"), page(f"<p>{text}</p>"))
    assert cli.main(["watch", "--probe", PAGE_URL, "--confirm-delay", "0", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert (report["canonical_length"], report["canonical_excerpt"]) == (len(text.encode()), text[:200])


def test_probe_of_a_pdf_reports_its_length_without_an_excerpt(fake_network, capsys):
    url = "https://www.gov.il/BlobFolder/law.pdf"
    pdf = watch.FetchResult(url=url, final_url=url, status=200, content_type="application/pdf", body=b"%PDF-1.7\n% test vector\n")
    fake_network(pdf, pdf)
    assert cli.main(["watch", "--probe", url, "--feed-type", "pdf_sha256", "--confirm-delay", "0"]) == 0
    assert "canonical form: the 23-byte file itself" in capsys.readouterr().out
    fake_network(pdf, pdf)
    assert cli.main(["watch", "--probe", url, "--feed-type", "pdf_sha256", "--confirm-delay", "0", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert (report["canonical_length"], report["canonical_excerpt"]) == (23, None)


def test_probe_survives_a_non_text_charset(fake_network, capsys):
    """Regression: charset=hex made --probe exit 1 with a traceback and no JSON."""
    odd = page(PAGE_V1, content_type="text/html; charset=hex")
    fake_network(odd, odd)
    assert cli.main(["watch", "--probe", PAGE_URL, "--confirm-delay", "0", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["content_hash"] == html_hash(PAGE_V1)


def test_probe_reports_an_unstable_page(fake_network, capsys):
    fake_network(page(PAGE_V1), page(PAGE_V1.replace("10:00", "10:05")))
    assert cli.main(["watch", "--probe", PAGE_URL, "--confirm-delay", "0", "--json"]) == 3
    report = json.loads(capsys.readouterr().out)
    assert report["stable"] is False and report["content_hash"] is None and report["canonical_excerpt"] is None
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


# --------------------------------------------------------------------------------------------
# Output on any stream encoding
# --------------------------------------------------------------------------------------------

HEBREW_TEXT = "חוק הגנת הפרטיות"  # the Protection of Privacy Law
HEBREW_PAGE = f"<html><body><p>{HEBREW_TEXT}</p></body></html>"

CP1252_DRIVER = """\
import sys

from open_lgrc import cli, watch


def fetch(url, *, timeout, accept):
    return watch.FetchResult(url=url, final_url=url, status=200, content_type="text/html; charset=utf-8", body={body})


watch.https_fetch = fetch
sys.exit(cli.main({argv}))
"""


def escaped(text: str) -> str:
    """``text`` as printed on a cp1252 stream: each character that cp1252 lacks as a \\uXXXX escape."""
    return "".join(char if char.encode("cp1252", errors="ignore") else f"\\u{ord(char):04x}" for char in text)


def run_lgrc_on_cp1252(tmp_path: Path, argv: list[str], body: bytes) -> tuple[int, bytes, str]:
    """Run ``lgrc`` in a subprocess whose stdout is cp1252 with strict errors, as on Windows with redirected output.

    Every fetch returns ``body``. Returns the exit code, the stdout bytes and stderr as text.
    """
    code = CP1252_DRIVER.format(body=ascii(body), argv=ascii(argv))
    env = {**os.environ, "PYTHONIOENCODING": "cp1252", "SOURCE_DATE_EPOCH": TODAY_EPOCH}
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(ROOT / "src"), os.environ.get("PYTHONPATH")]))
    proc = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True, timeout=120, check=False)
    return proc.returncode, proc.stdout, proc.stderr.decode("cp1252", errors="replace")


def test_a_drift_on_a_hebrew_page_exits_1_with_its_json_report_when_stdout_is_cp1252(tmp_path):
    """Regression: printing the report raised UnicodeEncodeError after the source file was written, so a confirmed
    drift exited with 2 and the report was lost."""
    path = write_source(tmp_path)
    argv = ["watch", "--root", str(tmp_path), "--update", "--confirm-delay", "0", "--json"]
    code, out, err = run_lgrc_on_cp1252(tmp_path, argv, HEBREW_PAGE.encode())
    assert code == 1, err
    assert out.isascii()
    report = json.loads(out)
    (result,) = report["results"]
    assert (report["exit_code"], result["outcome"], result["updated_fields"]) == (1, "drift", ["watch_status"])
    assert [fetch["canonical_excerpt"] for fetch in result["fetches"]] == [HEBREW_TEXT, HEBREW_TEXT]
    assert read_yaml(path)["watch_feed"]["watch_status"] == "drift"


def test_a_drift_on_a_hebrew_url_exits_1_with_its_text_report_when_stdout_is_cp1252(tmp_path):
    path = write_source(tmp_path, url=HEBREW_URL)
    argv = ["watch", "--root", str(tmp_path), "--update", "--confirm-delay", "0"]
    code, out, err = run_lgrc_on_cp1252(tmp_path, argv, HEBREW_PAGE.encode())
    assert code == 1, err
    text = out.decode("cp1252")
    assert f"drift       test.law.2024  html_hash {escaped(HEBREW_URL)}: recorded {HASH_A}, observed {html_hash(HEBREW_PAGE)}" in text
    assert "Updated library/sources/test.law.2024.yaml: watch_status." in text
    assert read_yaml(path)["watch_feed"]["watch_status"] == "drift"


def test_accept_prints_the_hebrew_excerpt_as_escapes_when_stdout_is_cp1252(tmp_path):
    path = write_source(tmp_path)
    argv = ["watch", "--root", str(tmp_path), "--source", "test.law.2024", "--accept", "--confirm-delay", "0"]
    code, out, err = run_lgrc_on_cp1252(tmp_path, argv, HEBREW_PAGE.encode())
    assert code == 0, err
    assert f'canonical text, {len(HEBREW_TEXT.encode())} bytes: "{escaped(HEBREW_TEXT)}"' in out.decode("cp1252")
    assert read_yaml(path)["watch_feed"]["content_hash"] == html_hash(HEBREW_PAGE)


@pytest.mark.parametrize("as_json", [False, True], ids=["text", "json"])
def test_probe_of_a_hebrew_url_and_page_succeeds_when_stdout_is_cp1252(tmp_path, as_json):
    argv = ["watch", "--probe", HEBREW_URL, "--confirm-delay", "0"] + (["--json"] if as_json else [])
    code, out, err = run_lgrc_on_cp1252(tmp_path, argv, HEBREW_PAGE.encode())
    assert code == 0, err
    if as_json:
        assert out.isascii()
        report = json.loads(out)
        assert (report["url"], report["canonical_excerpt"]) == (HEBREW_URL, HEBREW_TEXT)
    else:
        text = out.decode("cp1252")
        assert f"probe {escaped(HEBREW_URL)} as html_hash" in text
        assert text.count(f'"{escaped(HEBREW_TEXT)}"') == 2


def probe_text(markup: str, stream: io.TextIOWrapper) -> str:
    """The text output of a stable probe of ``markup``, written to ``stream`` and decoded with its encoding."""
    fetcher = FakeFetcher(page(markup), page(markup))
    assert watch.run_probe(PAGE_URL, fetcher=fetcher, sleep=Sleep(), stdout=stream, stderr=io.StringIO()) == 0
    stream.flush()
    return stream.buffer.getvalue().decode(stream.encoding)


def test_a_lenient_stream_gets_escapes_not_question_marks():
    """A stream with errors='replace' prints '?' for every character it lacks: the text would be lost unseen."""
    text = probe_text(HEBREW_PAGE, io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="replace"))
    assert "?" not in text
    assert text.count(f'"{escaped(HEBREW_TEXT)}"') == 2


def test_the_printed_excerpt_decodes_as_json_to_the_exact_text():
    canonical = "חוק \U0001d504 \x1b[2J‮ end"  # Hebrew, a character above U+FFFF, an escape sequence, an override
    text = probe_text(f"<p>{canonical}</p>", io.TextIOWrapper(io.BytesIO(), encoding="cp1252", errors="strict"))
    assert text.isascii()
    (line, _) = [line for line in text.splitlines() if "canonical text," in line]
    assert "\\ud835\\udd04" in line
    assert json.loads(line.split(" bytes: ", 1)[1]) == canonical


def test_control_characters_from_the_server_are_escaped_in_every_line(tmp_path, fake_network, capsys):
    """Regression: only the excerpt was escaped, so an HTTP reason phrase or a Content-Type from the server reached
    the terminal unchanged."""
    write_source(tmp_path)
    code, out, _ = run(tmp_path, watch.FetchError("HTTP 403 Forbidden\x1b]0;owned\x07\rok", status=403))
    assert code == 3
    assert "\x1b" not in out and "\x07" not in out and "\r" not in out
    assert "HTTP 403 Forbidden\\u001b]0;owned\\u0007\\u000dok" in out
    odd = page(PAGE_V1, content_type="text/html; charset=utf-8\x1b[31m")
    fake_network(odd, odd)
    assert cli.main(["watch", "--probe", PAGE_URL, "--confirm-delay", "0"]) == 0
    printed = capsys.readouterr().out
    assert "\x1b" not in printed and "text/html; charset=utf-8\\u001b[31m" in printed
