"""Source-change watcher: ``lgrc watch``.

Every source record has a ``watch_feed``. For each feed that is not ``manual``, the watcher fetches
the official text, reduces it to the canonical form ``lgrc-canon-v1`` and compares the SHA-256 of
that form with the recorded ``watch_feed.content_hash``. A different hash is reported as drift only
when a confirmation fetch, taken ``--confirm-delay`` seconds later, yields the same new hash.

The fetch policy, the canonical forms, the outcomes and the update rules are specified in
docs/spec/watch-canonicalization.md. Network access uses the standard library only. beautifulsoup4
(the optional ``watch`` extra) is imported only when a feed uses a CSS selector.

Exit codes: 0 when every checked feed matches its recorded hash or only manual feeds exist,
1 on confirmed drift, 2 on a usage or configuration error, 3 when nothing drifted but at least one
feed could not be checked (fetch failure, unusable response, or unstable content). A failure of one
feed never ends the run, and an unexpected internal error exits with 2, so 1 always means drift.
"""

from __future__ import annotations

import argparse
import codecs
import copy
import dataclasses
import datetime as dt
import functools
import hashlib
import http.client
import io
import ipaddress
import json
import os
import re
import socket
import ssl
import stat
import string
import sys
import tempfile
import time
import traceback
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import warnings
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable, Mapping, Sequence
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, TextIO
from xml.parsers import expat

import yaml

from .constants import Layout
from .io import DuplicateKeyError, load_yaml, load_yaml_text

CANONICALIZATION = "lgrc-canon-v1"
USER_AGENT = "open-lgrc-watch/0.1 (+https://github.com/open-lgrc/open-lgrc)"
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
MAX_REDIRECTS = 5
DEFAULT_TIMEOUT = 20.0
DEFAULT_CONFIRM_DELAY = 5.0
EXCERPT_CHARS = 200

EXIT_OK = 0
EXIT_DRIFT = 1
EXIT_CONFIG = 2
EXIT_UNCHECKED = 3

FEED_TYPES = ("eli_atom", "rss", "api", "html_hash", "index_page", "pdf_sha256", "manual")
FETCHED_FEED_TYPES = tuple(t for t in FEED_TYPES if t != "manual")
SELECTOR_FEED_TYPES = frozenset({"html_hash", "index_page"})
WATCH_FIELDS = ("content_hash", "last_checked", "watch_status")

OK = "ok"
DRIFT = "drift"
ACCEPTED = "accepted"
UNSTABLE = "unstable"
WATCH_ERROR = "watch_error"
MANUAL = "manual"
OUTCOMES = (OK, DRIFT, ACCEPTED, UNSTABLE, WATCH_ERROR, MANUAL)

ACCEPT_HEADERS = {
    "html_hash": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1",
    "index_page": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.1",
    "pdf_sha256": "application/pdf,*/*;q=0.1",
    "eli_atom": "application/atom+xml,application/rss+xml;q=0.9,application/xml;q=0.8,*/*;q=0.1",
    "rss": "application/rss+xml,application/atom+xml;q=0.9,application/xml;q=0.8,*/*;q=0.1",
    "api": "application/json,*/*;q=0.1",
}

_HASH_RE = re.compile(r"sha256:[0-9a-f]{64}\Z")
_FIELD_VALUE_RES = {
    "content_hash": _HASH_RE,
    "last_checked": re.compile(r"\d{4}-\d{2}-\d{2}\Z"),
    "watch_status": re.compile(r"(?:ok|drift|watch_error)\Z"),
}


# --------------------------------------------------------------------------------------------
# Errors and records
# --------------------------------------------------------------------------------------------


class WatchConfigError(ValueError):
    """Invalid watch configuration or command-line usage (exit code 2)."""


class SelectorUnavailableError(WatchConfigError):
    """A CSS selector is configured but beautifulsoup4 is not installed."""


class UnsafeURLError(ValueError):
    """A URL that the fetch policy refuses."""


class FetchError(Exception):
    """A fetch that did not produce an acceptable HTTP 200 response."""

    def __init__(self, message: str, *, url: str | None = None, status: int | None = None, content_type: str | None = None) -> None:
        super().__init__(message)
        self.url = url
        self.status = status
        self.content_type = content_type


class CanonicalizationError(Exception):
    """A response that cannot be reduced to the canonical form of its feed type."""


@dataclasses.dataclass(frozen=True)
class FetchResult:
    """A successful (HTTP 200) response, after redirects."""

    url: str
    final_url: str
    status: int
    content_type: str
    body: bytes


Fetcher = Callable[..., FetchResult]
"""``fetcher(url, *, timeout, accept) -> FetchResult``; raises :class:`FetchError`."""


@dataclasses.dataclass(frozen=True)
class Feed:
    """The watch configuration of one source record."""

    source_id: str
    path: Path | None
    feed_type: str
    url: str | None
    selector: str | None
    recorded_hash: str | None
    recorded_status: str | None = None


@dataclasses.dataclass
class Observation:
    """One fetch of a feed: either a canonical hash or an error.

    ``canonical_length`` is the size in bytes of the canonical form that was hashed.
    ``canonical_excerpt`` is its first :data:`EXCERPT_CHARS` characters, so that a person can see
    what was hashed before recording it as a baseline; it is ``None`` for ``pdf_sha256``, whose
    canonical form is the binary file.
    """

    final_url: str | None = None
    status: int | None = None
    content_type: str | None = None
    size: int | None = None
    hash: str | None = None
    canonical_length: int | None = None
    canonical_excerpt: str | None = None
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "final_url": self.final_url,
            "status": self.status,
            "content_type": self.content_type,
            "bytes": self.size,
            "hash": self.hash,
            "canonical_length": self.canonical_length,
            "canonical_excerpt": self.canonical_excerpt,
            "error": self.error,
        }


@dataclasses.dataclass
class CheckResult:
    """The outcome of checking one feed."""

    feed: Feed
    outcome: str
    observed_hash: str | None
    observations: list[Observation]
    detail: str
    updated_fields: list[str] = dataclasses.field(default_factory=list)

    def as_dict(self, root: Path | None = None) -> dict[str, Any]:
        path = self.feed.path
        if path is not None and root is not None:
            try:
                path = path.relative_to(root)
            except ValueError:
                pass
        return {
            "source_id": self.feed.source_id,
            "path": path.as_posix() if path is not None else None,
            "feed_type": self.feed.feed_type,
            "url": self.feed.url,
            "selector": self.feed.selector,
            "outcome": self.outcome,
            "recorded_hash": self.feed.recorded_hash,
            "observed_hash": self.observed_hash,
            "fetches": [obs.as_dict() for obs in self.observations],
            "detail": self.detail,
            "updated_fields": list(self.updated_fields),
        }


# --------------------------------------------------------------------------------------------
# Fetch policy
# --------------------------------------------------------------------------------------------

_HOSTNAME_RE = re.compile(r"(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})\Z")
_SPECIAL_USE_TLDS = frozenset(
    {"alt", "arpa", "corp", "example", "home", "internal", "invalid", "lan", "local", "localdomain", "localhost", "onion", "test"}
)
# Second-level labels that country-code registries use as public suffixes (gov.uk, gov.il, co.uk ...).
_CCTLD_SECOND_LEVEL = frozenset(
    {"ac", "co", "com", "edu", "go", "gob", "gouv", "gov", "govt", "gv", "idf", "k12", "ltd", "mil", "muni", "net", "nhs", "nic", "org"}
    | {"plc", "police", "sch"}
)
_REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})
_CHUNK_SIZE = 64 * 1024


def validate_url(url: object) -> str:
    """Check a URL against the fetch policy and return its host in lowercase ASCII form.

    Refused: any scheme other than https, credentials, IP-literal hosts, ``localhost`` and other
    special-use names, single-label hosts, hosts with a trailing dot or without an alphabetic
    top-level label, whitespace, control characters and text that is not valid Unicode.
    Non-ASCII characters are allowed; :func:`ascii_url` gives the form that is sent.
    """
    if not isinstance(url, str) or not url:
        raise UnsafeURLError("the URL is empty")
    if len(url) > 2048:
        raise UnsafeURLError("the URL is longer than 2048 characters")
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in url):
        raise UnsafeURLError("the URL contains whitespace or control characters")
    try:
        url.encode("utf-8")
    except UnicodeEncodeError:
        raise UnsafeURLError("the URL is not valid Unicode (it contains a lone surrogate)") from None
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise UnsafeURLError(f"the URL cannot be parsed: {exc}") from None
    if parts.scheme.lower() != "https":
        raise UnsafeURLError("only https:// URLs are fetched")
    if "@" in parts.netloc:
        raise UnsafeURLError("credentials in URLs are refused")
    host = parts.hostname or ""
    if not host:
        raise UnsafeURLError("the URL has no host")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise UnsafeURLError(f"IP-literal hosts are refused ({host})")
    try:
        ascii_host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise UnsafeURLError(f"{host!r} is not a valid host name") from None
    if ascii_host.rstrip(".").rsplit(".", 1)[-1] in _SPECIAL_USE_TLDS:
        raise UnsafeURLError(f"localhost and other special-use host names are refused ({ascii_host})")
    if not _HOSTNAME_RE.match(ascii_host):
        raise UnsafeURLError(f"{ascii_host!r} is not a public DNS host name")
    if port is not None and port == 0:
        raise UnsafeURLError("port 0 is refused")
    return ascii_host


def ascii_url(url: str) -> str:
    """The URL as it is sent: an ASCII URL unchanged; otherwise a non-ASCII host in its IDNA form
    and every other non-ASCII character as the percent-encoded bytes of its UTF-8 encoding.

    ``%`` and the other ASCII punctuation are kept, so escapes already in the URL are not encoded
    twice. Raises :class:`UnsafeURLError` when the URL fails :func:`validate_url`.
    """
    ascii_host = validate_url(url)
    if url.isascii():
        return url
    start = url.index("//") + 2  # validate_url guarantees an https://host URL
    end = next((i for i in range(start, len(url)) if url[i] in "/?#"), len(url))
    host, colon, port = url[start:end].partition(":")
    if not host.isascii():
        host = ascii_host
    return url[:start] + host + colon + port + urllib.parse.quote(url[end:], safe=string.punctuation)


def registrable_domain(host: str) -> str:
    """Approximate the registrable domain of a host name without the Public Suffix List.

    The last two labels, or the last three when the top-level label has two letters and the
    second-level label is a common registry suffix (``legislation.gov.uk``, ``knesset.gov.il``).
    """
    labels = host.lower().rstrip(".").split(".")
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _CCTLD_SECOND_LEVEL:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def check_redirect(original_url: str, target_url: str) -> None:
    """Refuse a redirect target that fails the URL policy or leaves the original registrable domain."""
    target_host = validate_url(target_url)
    domain = registrable_domain(validate_url(original_url))
    if target_host != domain and not target_host.endswith("." + domain):
        raise UnsafeURLError(f"the redirect leaves {domain} (target host {target_host})")


def _require_public_address(address: str) -> None:
    ip = ipaddress.ip_address(address.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local or ip.is_unspecified:
        raise UnsafeURLError(f"the host resolves to a non-public address ({ip})")


def _guarded_create_connection(address: tuple[str, int], *args: Any, **kwargs: Any) -> socket.socket:
    """Resolve the host, refuse it if any address is not public, then connect to a checked address.

    Connecting to the address that was checked (not to the name again) closes the gap in which
    a second DNS answer could point somewhere else.
    """
    host, port = address
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not infos:
        raise OSError(f"no address found for {host}")
    for info in infos:
        _require_public_address(info[4][0])
    last_error: OSError | None = None
    for info in infos:
        try:
            return socket.create_connection((info[4][0], port), *args, **kwargs)
        except OSError as exc:
            last_error = exc
    assert last_error is not None
    raise last_error


class _DeadlineReader(io.RawIOBase):
    """The raw stream under an HTTP response, with every read of the socket ending by ``deadline``.

    Before each read, the socket timeout is set to the time left, and a read that would start after the
    deadline fails at once. A server that sends a byte just before each timeout therefore cannot hold a
    fetch past the deadline, however many socket reads a status line, a header, a chunk size line or the
    body takes.
    """

    def __init__(self, raw: Any, sock: socket.socket, deadline: float) -> None:
        super().__init__()
        self._raw = raw
        self._sock = sock
        self._deadline = deadline

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int | None:
        remaining = self._deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("timed out")
        self._sock.settimeout(remaining)
        return self._raw.readinto(buffer)

    def fileno(self) -> int:
        return self._raw.fileno()

    def close(self) -> None:
        try:
            if not self.closed:
                self._raw.close()
        finally:
            super().close()


class _DeadlineHTTPResponse(http.client.HTTPResponse):
    """An HTTP response whose reads, from the status line to the end of the body, all end by ``deadline``."""

    def __init__(self, sock: socket.socket, *args: Any, deadline: float, **kwargs: Any) -> None:
        super().__init__(sock, *args, **kwargs)
        # Nothing has been read yet, so the buffered reader can be rebuilt over the same raw socket stream.
        # The raw stream keeps the socket open after urllib closes the connection's own reference to it.
        self.fp = io.BufferedReader(_DeadlineReader(self.fp.detach(), sock, deadline))


class _GuardedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, *args: Any, deadline: float | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._create_connection = _guarded_create_connection
        if deadline is not None:
            self.response_class = functools.partial(_DeadlineHTTPResponse, deadline=deadline)


class _DeadlineRequest(urllib.request.Request):
    """A request that carries the monotonic deadline of its fetch to the connection that sends it."""

    def __init__(self, url: str, *, deadline: float, **kwargs: Any) -> None:
        super().__init__(url, **kwargs)
        self.deadline = deadline


class _GuardedHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
        return self.do_open(_GuardedHTTPSConnection, req, context=self._context, deadline=getattr(req, "deadline", None))


def build_opener() -> urllib.request.OpenerDirector:
    """An opener that speaks https only: no redirects, cookies, proxies or credentials handlers."""
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    opener = urllib.request.OpenerDirector()
    opener.addheaders = []
    for handler in (_GuardedHTTPSHandler(context=context), urllib.request.HTTPDefaultErrorHandler(), urllib.request.HTTPErrorProcessor()):
        opener.add_handler(handler)
    return opener


def _read_capped(response: Any, max_bytes: int, deadline: float, url: str, timeout: float) -> bytes:
    """Read the body in chunks, checking the size cap and the deadline after every read.

    ``read1`` returns what has arrived instead of waiting for a whole chunk. With the default opener,
    every read of the socket also ends by the deadline (:class:`_DeadlineReader`); the check after
    each read covers responses from any other opener.
    """
    chunks: list[bytes] = []
    total = 0
    while True:
        try:
            chunk = response.read1(_CHUNK_SIZE)
        except TimeoutError:
            raise FetchError(f"timed out after {timeout:g}s while reading the response", url=url) from None
        except (OSError, ValueError, http.client.HTTPException) as exc:
            raise FetchError(f"reading the response failed: {exc}", url=url) from None
        if not chunk:
            missing = getattr(response, "length", None)
            if isinstance(missing, int) and missing > 0:
                raise FetchError(f"the response ended {missing} bytes short of its Content-Length", url=url)
            return b"".join(chunks)
        total += len(chunk)
        if total > max_bytes:
            raise FetchError(f"the response exceeds the {max_bytes}-byte limit", url=url)
        chunks.append(chunk)
        if time.monotonic() > deadline:
            raise FetchError(f"timed out after {timeout:g}s while reading the response", url=url)


def https_fetch(
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    accept: str = "*/*",
    opener: Any = None,
    max_bytes: int = MAX_RESPONSE_BYTES,
    max_redirects: int = MAX_REDIRECTS,
) -> FetchResult:
    """Fetch an https URL under the watch fetch policy.

    Redirects are followed by hand, at most ``max_redirects`` times, and only to https URLs within
    the registrable domain of ``url``. Only HTTP 200 is accepted. The body is read in chunks and
    the fetch fails as soon as it exceeds ``max_bytes``. ``timeout`` sets a deadline for the whole
    fetch: it is checked before every request, and with the default opener every read of a
    response, headers and body, ends by it. See docs/spec/watch-canonicalization.md, section 3.5,
    for what it does not bound. A URL with non-ASCII characters is sent in its :func:`ascii_url`
    form. Every failure is raised as :class:`FetchError`.
    """
    try:
        current = ascii_url(url)
    except UnsafeURLError as exc:
        raise FetchError(f"refused URL: {exc}", url=url) from None
    opener = opener if opener is not None else build_opener()
    deadline = time.monotonic() + timeout
    for hop in range(max_redirects + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise FetchError(f"timed out after {timeout:g}s", url=current)
        headers = {"User-Agent": USER_AGENT, "Accept": accept, "Accept-Encoding": "identity"}
        # https only: ascii_url and check_redirect apply validate_url to every URL requested.
        request = _DeadlineRequest(current, headers=headers, method="GET", deadline=deadline)
        try:
            response = opener.open(request, timeout=remaining)
        except urllib.error.HTTPError as exc:
            exc_headers = exc.headers if exc.headers is not None else {}
            location = exc_headers.get("Location")
            content_type = exc_headers.get("Content-Type")
            if exc.fp is not None:
                exc.close()
            if exc.code not in _REDIRECT_CODES:
                raise FetchError(f"HTTP {exc.code} {exc.reason}".rstrip(), url=current, status=exc.code, content_type=content_type) from None
            if not location:
                raise FetchError(f"HTTP {exc.code} redirect without a Location header", url=current, status=exc.code) from None
            if hop == max_redirects:
                raise FetchError(f"more than {max_redirects} redirects", url=current, status=exc.code) from None
            target = urllib.parse.quote(urllib.parse.urljoin(current, location), encoding="iso-8859-1", safe=string.punctuation)
            try:
                check_redirect(url, target)
            except UnsafeURLError as refused:
                raise FetchError(f"refused redirect to {target}: {refused}", url=current, status=exc.code) from None
            current = target
            continue
        except UnsafeURLError as exc:
            raise FetchError(f"refused connection: {exc}", url=current) from None
        except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as exc:
            reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
            raise FetchError(f"request failed: {reason}", url=current) from None
        with response:
            status = int(response.status)
            content_type = response.headers.get("Content-Type", "") or ""
            if status != 200:
                raise FetchError(f"HTTP {status}: only 200 responses are accepted", url=current, status=status, content_type=content_type)
            coding = (response.headers.get("Content-Encoding") or "").strip().lower()
            if coding not in ("", "identity"):
                raise FetchError(f"the server applied content coding {coding!r} despite Accept-Encoding: identity", url=current, status=status)
            declared = (response.headers.get("Content-Length") or "").strip()
            if declared.isdigit() and int(declared) > max_bytes:
                raise FetchError(f"the response declares {int(declared)} bytes; the limit is {max_bytes}", url=current, status=status)
            body = _read_capped(response, max_bytes, deadline, current, timeout)
        return FetchResult(url=url, final_url=current, status=status, content_type=content_type, body=body)
    raise AssertionError("unreachable")  # pragma: no cover


# --------------------------------------------------------------------------------------------
# Canonicalization (lgrc-canon-v1)
# --------------------------------------------------------------------------------------------

# Every character for which Python's str.isspace() is true, written out so the canonical form does
# not depend on the Unicode database of the running interpreter.
_WHITESPACE_CLASS = "\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000"
_WHITESPACE_RUN = re.compile(f"[{_WHITESPACE_CLASS}]+")

_DROPPED_ELEMENTS = frozenset({"script", "style", "noscript", "template"})
_BLOCK_ELEMENTS = frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "body",
        "br",
        "caption",
        "center",
        "dd",
        "details",
        "dialog",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "head",
        "header",
        "hgroup",
        "hr",
        "html",
        "legend",
        "li",
        "main",
        "menu",
        "nav",
        "ol",
        "option",
        "p",
        "pre",
        "search",
        "section",
        "summary",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "title",
        "tr",
        "ul",
    }
)
_HTML_MEDIA_TYPES = frozenset({"text/html", "application/xhtml+xml"})
_BOMS = ((b"\xef\xbb\xbf", "utf-8"), (b"\xff\xfe", "utf-16-le"), (b"\xfe\xff", "utf-16-be"))
_CHARSET_PARAM_RE = re.compile(r"""charset\s*=\s*["']?\s*([A-Za-z0-9._:-]+)""", re.IGNORECASE)
_META_CHARSET_RE = re.compile(rb"""<meta[^>]*?charset\s*=\s*["']?\s*([A-Za-z0-9._:-]+)""", re.IGNORECASE)

_ATOM = "{http://www.w3.org/2005/Atom}"
_RSS1 = "{http://purl.org/rss/1.0/}"
_RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
_DC = "{http://purl.org/dc/elements/1.1/}"


def normalize_text(text: str) -> str:
    """Unicode NFC, then every run of whitespace becomes one space, then leading and trailing spaces go."""
    return _WHITESPACE_RUN.sub(" ", unicodedata.normalize("NFC", text)).strip(" ")


def _media_type(content_type: str | None) -> str:
    return (content_type or "").split(";", 1)[0].strip().lower()


# Codecs that exist only on Windows. Their labels (mbcs, ansi, dbcs, oem) are ignored everywhere, so
# the canonical form does not depend on the operating system.
_PLATFORM_CODECS = frozenset({"mbcs", "oem"})


def _codec_name(label: str | None) -> str | None:
    if not label:
        return None
    try:
        name = codecs.lookup(label.strip().lower()).name
    except LookupError:
        return None
    return None if name in _PLATFORM_CODECS else name


def _decode_as(body: bytes, encoding: str | None) -> str | None:
    """``body`` decoded with replacement characters, or None when ``encoding`` cannot decode text.

    The label comes from the server. Python's codec registry also holds binary transforms such as
    base64 and zlib (LookupError) and codecs such as idna and undefined that refuse replacement or
    always fail (UnicodeError); a label naming one of them is treated as if it were absent.
    """
    if encoding is None:
        return None
    try:
        return body.decode(encoding, errors="replace")
    except (LookupError, UnicodeError):
        return None


def decode_text(body: bytes, content_type: str | None = None) -> str:
    """Decode a text response: byte-order mark, then the charset parameter, then a ``<meta>`` charset
    in the first 1024 bytes, then UTF-8. Undecodable bytes become U+FFFD. A charset label that does
    not name a usable text encoding is skipped, so this never raises."""
    for bom, encoding in _BOMS:
        if body.startswith(bom):
            return body[len(bom) :].decode(encoding, errors="replace")
    match = _CHARSET_PARAM_RE.search(content_type or "")
    text = _decode_as(body, _codec_name(match.group(1) if match else None))
    if text is None:
        meta = _META_CHARSET_RE.search(body[:1024])
        encoding = _codec_name(meta.group(1).decode("ascii") if meta else None)
        if encoding in ("utf-16-le", "utf-16-be", "utf-16"):
            encoding = "utf-8"  # a charset found by an ASCII prescan cannot be UTF-16
        text = _decode_as(body, encoding)
    return text if text is not None else body.decode("utf-8", errors="replace")


class _VisibleTextParser(HTMLParser):
    """Collects text nodes outside dropped elements, with a space at every block-element boundary."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._dropped_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _DROPPED_ELEMENTS:
            self._dropped_depth += 1
        elif tag in _BLOCK_ELEMENTS and not self._dropped_depth:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in _DROPPED_ELEMENTS:
            if self._dropped_depth:
                self._dropped_depth -= 1
        elif tag in _BLOCK_ELEMENTS and not self._dropped_depth:
            self.parts.append(" ")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _BLOCK_ELEMENTS and not self._dropped_depth:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if not self._dropped_depth:
            self.parts.append(data)


def _raw_visible_text(markup: str) -> str:
    parser = _VisibleTextParser()
    parser.feed(markup)
    parser.close()
    return "".join(parser.parts)


def _import_bs4() -> Any:
    try:
        import bs4
    except ImportError:
        raise SelectorUnavailableError("a CSS selector needs beautifulsoup4; install it with: pip install 'open-lgrc[watch]'") from None
    return bs4


def check_selector(selector: str) -> None:
    """Raise :class:`WatchConfigError` unless beautifulsoup4 is installed and the selector compiles."""
    _import_bs4()
    import soupsieve

    try:
        soupsieve.compile(selector)
    except soupsieve.SelectorSyntaxError as exc:
        raise WatchConfigError(f"invalid CSS selector {selector!r}: {exc}") from None


def _selected_fragments(markup: str, selector: str) -> list[str]:
    """Serialize every element the selector matches, skipping matches nested in another match."""
    bs4 = _import_bs4()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        soup = bs4.BeautifulSoup(markup, "html.parser")
    import soupsieve

    try:
        matches = soup.select(selector)
    except soupsieve.SelectorSyntaxError as exc:
        raise WatchConfigError(f"invalid CSS selector {selector!r}: {exc}") from None
    chosen = {id(match) for match in matches}
    outermost = [match for match in matches if not any(id(parent) in chosen for parent in match.parents)]
    return [str(match) for match in outermost]


def html_canonical_text(markup: str, selector: str | None = None) -> str:
    """Canonical text of an HTML document, or of the elements a CSS selector matches."""
    if selector is None:
        raw = _raw_visible_text(markup)
    else:
        fragments = _selected_fragments(markup, selector)
        if not fragments:
            raise CanonicalizationError(f"the CSS selector {selector!r} matched no element")
        raw = " ".join(_raw_visible_text(fragment) for fragment in fragments)
    text = normalize_text(raw)
    if not text:
        raise CanonicalizationError("the page has no visible text (it may need JavaScript to render)")
    return text


def _refuse_dtd(*_args: Any) -> None:
    raise CanonicalizationError("XML with a DOCTYPE or entity declaration is refused")


_XML_DECLARED_ENCODING_RE = re.compile(rb"""\A(?:\xef\xbb\xbf)?<\?xml\s[^>]*?\bencoding\s*=\s*(["'])([^"'>]{0,100})\1""")


def _codec_message(exc: BaseException) -> str:
    """Return the codec's own message, so the report is the same on every supported Python version.

    Before Python 3.12, an error raised inside a codec was replaced by a copy of the same type that
    reads "decoding with 'x' codec failed (Type: message)", with the original as its cause. From 3.12
    the original is kept and a note is added instead.
    """
    cause = exc.__cause__
    if cause is not None and type(cause) is type(exc) and str(exc).endswith(f" ({type(cause).__name__}: {cause})"):
        return str(cause)
    return str(exc)


def _unreadable_xml(body: bytes, exc: Exception) -> str:
    """Say why expat could not decode ``body``.

    expat reads UTF-8, UTF-16, ISO-8859-1 and US-ASCII itself. pyexpat reads any other encoding
    named in the XML declaration through Python's codec registry, one byte per character: an unknown
    name or a binary transform such as base64 raises LookupError, a multi-byte codec ValueError, and
    a codec that cannot decode (idna, undefined) UnicodeError.
    """
    match = _XML_DECLARED_ENCODING_RE.match(body)
    if match is None:
        return f"the XML cannot be read: {_codec_message(exc)}"
    label = ascii(match.group(2).decode("latin-1"))
    if isinstance(exc, LookupError):
        return f"the XML declaration names the encoding {label}, which is not a known text encoding"
    return f"the XML declaration names the encoding {label}, which cannot be read: {_codec_message(exc)}"


def _parse_xml(body: bytes) -> ElementTree.Element:
    """Parse XML with expat, refusing any DOCTYPE, so entity expansion and external entities cannot occur.

    The body comes from the server, so every failure to parse it is a :class:`CanonicalizationError`.
    """
    builder = ElementTree.TreeBuilder()

    def qualified(name: str) -> str:
        return "{" + name if "}" in name else name

    def start(name: str, attrs: dict[str, str]) -> None:
        builder.start(qualified(name), {qualified(key): value for key, value in attrs.items()})

    parser = expat.ParserCreate(namespace_separator="}")
    parser.buffer_text = True
    parser.StartElementHandler = start
    parser.EndElementHandler = lambda name: builder.end(qualified(name))
    parser.CharacterDataHandler = builder.data
    parser.StartDoctypeDeclHandler = _refuse_dtd
    parser.EntityDeclHandler = _refuse_dtd
    try:
        parser.Parse(body, True)
    except expat.ExpatError as exc:
        raise CanonicalizationError(f"invalid XML: {exc}") from None
    except (LookupError, ValueError) as exc:  # ValueError includes UnicodeError
        raise CanonicalizationError(_unreadable_xml(body, exc)) from None
    return builder.close()


def _first_child_text(entry: ElementTree.Element, tags: Sequence[str]) -> str:
    for tag in tags:
        for child in entry.findall(tag):
            text = normalize_text("".join(child.itertext()))
            if text:
                return text
    return ""


def _entry_identifier(entry: ElementTree.Element) -> str:
    identifier = _first_child_text(entry, (_ATOM + "id", "guid"))
    if identifier:
        return identifier
    about = normalize_text(entry.get(_RDF + "about", ""))
    if about:
        return about
    for link in entry.findall(_ATOM + "link"):
        if link.get("rel", "alternate") == "alternate":
            href = normalize_text(link.get("href", ""))
            if href:
                return href
    return _first_child_text(entry, ("link", _RSS1 + "link"))


def _entry_timestamp(entry: ElementTree.Element) -> str:
    return _first_child_text(entry, (_ATOM + "updated", _ATOM + "published", "pubDate", _DC + "date"))


def feed_canonical_lines(body: bytes) -> str:
    """Canonical form of an Atom or RSS feed: one ``identifier|timestamp`` line per entry, sorted.

    Every entry needs an identifier and at least one entry needs a timestamp. Without them the
    lines would record little more than the number of entries, and replaced or amended entries
    would keep the hash.
    """
    root = _parse_xml(body)
    if root.tag == _ATOM + "feed":
        entries = root.findall(_ATOM + "entry")
    elif root.tag == "rss":
        entries = root.findall("channel/item")
    elif root.tag == _RDF + "RDF":
        entries = root.findall(_RSS1 + "item")
    else:
        raise CanonicalizationError(f"the document is not an Atom or RSS feed (root element {root.tag!r})")
    if not entries:
        raise CanonicalizationError("the feed has no entries")
    lines: list[str] = []
    dated = False
    for number, entry in enumerate(entries, start=1):
        identifier = _entry_identifier(entry)
        if not identifier:
            raise CanonicalizationError(
                f"feed entry {number} has no identifier (no Atom id or link, RSS guid or link, or rdf:about), "
                "so the feed cannot show which entries changed; use the api feed type to hash its whole text"
            )
        timestamp = _entry_timestamp(entry)
        dated = dated or bool(timestamp)
        lines.append(f"{identifier}|{timestamp}")
    if not dated:
        raise CanonicalizationError(
            "no feed entry has a date (Atom updated or published, RSS pubDate, or dc:date), "
            "so the feed cannot show when entries change; use the api feed type to hash its whole text"
        )
    return "\n".join(sorted(lines))


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate key {key!r}")
        out[key] = value
    return out


def _refuse_constant(name: str) -> Any:
    raise ValueError(f"non-standard JSON constant {name}")


def xml_canonical_text(body: bytes) -> str:
    """Text content of an XML document: every text node, CDATA included, joined with a space and
    normalized. Attributes, comments and processing instructions are not part of it. The body is
    parsed as bytes, so its encoding comes from the byte-order mark or the XML declaration."""
    text = normalize_text(" ".join(_parse_xml(body).itertext()))
    if not text:
        raise CanonicalizationError("the XML document has no text content")
    return text


def _is_xml(media: str, text: str) -> bool:
    if media in _HTML_MEDIA_TYPES:
        return False
    return media in ("application/xml", "text/xml") or media.endswith("+xml") or text.startswith("<?xml")


def api_canonical(body: bytes, content_type: str | None = None) -> str:
    """Canonical form of an API response: canonical JSON for JSON, the text content for XML, else
    the HTML text rule."""
    text = decode_text(body, content_type)
    media = _media_type(content_type)
    if media == "application/json" or media.endswith("+json") or text.lstrip()[:1] in ("{", "["):
        try:
            value = json.loads(text, object_pairs_hook=_no_duplicate_keys, parse_constant=_refuse_constant)
            return json.dumps(value, sort_keys=True, separators=(",", ":"))
        except (ValueError, RecursionError) as exc:
            raise CanonicalizationError(f"invalid JSON: {exc}") from None
    if _is_xml(media, text):
        return xml_canonical_text(body)
    return html_canonical_text(text)


def canonical_form(feed_type: str, body: bytes, content_type: str | None = None, selector: str | None = None) -> bytes:
    """The ``lgrc-canon-v1`` canonical byte string of a response body for a feed type."""
    if selector is not None and feed_type not in SELECTOR_FEED_TYPES:
        raise WatchConfigError(f"a CSS selector is only supported for {' and '.join(sorted(SELECTOR_FEED_TYPES))} feeds")
    if feed_type == "pdf_sha256":
        if b"%PDF-" not in body[:1024]:
            raise CanonicalizationError("the response is not a PDF (no %PDF- header in its first 1024 bytes)")
        return body
    if feed_type in SELECTOR_FEED_TYPES:
        media = _media_type(content_type)
        if media and media not in _HTML_MEDIA_TYPES:
            raise CanonicalizationError(f"expected an HTML response, got {media}")
        return html_canonical_text(decode_text(body, content_type), selector).encode("utf-8")
    if feed_type in ("eli_atom", "rss"):
        return feed_canonical_lines(body).encode("utf-8")
    if feed_type == "api":
        return api_canonical(body, content_type).encode("utf-8")
    raise WatchConfigError(f"feed_type {feed_type!r} is not fetched")


def content_hash(feed_type: str, body: bytes, content_type: str | None = None, selector: str | None = None) -> str:
    """``sha256:<64 hex>`` of the canonical form."""
    return "sha256:" + hashlib.sha256(canonical_form(feed_type, body, content_type, selector)).hexdigest()


# --------------------------------------------------------------------------------------------
# Loading watch configuration
# --------------------------------------------------------------------------------------------


def _parse_watch_feed(sid: str, path: Path, watch_feed: Any, allow_missing_hash: bool) -> tuple[Feed | None, list[str]]:
    label = f"[{sid}] watch_feed"
    if not isinstance(watch_feed, dict):
        return None, [f"{label} is missing or is not a mapping"]
    feed_type = watch_feed.get("feed_type")
    if feed_type not in FEED_TYPES:
        return None, [f"{label}.feed_type {feed_type!r} is not one of: {', '.join(FEED_TYPES)}"]
    url = watch_feed.get("url")
    if feed_type == MANUAL:
        return Feed(sid, path, feed_type, url if isinstance(url, str) else None, None, None), []
    problems: list[str] = []
    if not isinstance(url, str):
        problems.append(f"{label}.url is required for feed_type {feed_type}")
    else:
        try:
            validate_url(url)
        except UnsafeURLError as exc:
            problems.append(f"{label}.url {url!r} is refused: {exc}")
    selector = watch_feed.get("selector")
    if selector is not None:
        if not isinstance(selector, str) or not selector.strip():
            problems.append(f"{label}.selector must be a non-empty string")
        elif feed_type not in SELECTOR_FEED_TYPES:
            problems.append(f"{label}.selector is only supported for html_hash and index_page feeds")
    recorded = watch_feed.get("content_hash")
    if recorded is None:
        if not allow_missing_hash:
            problems.append(
                f"{label}.content_hash is missing; check the page with `lgrc watch --probe URL` "
                f"and record a baseline with `lgrc watch --source {sid} --accept`"
            )
    elif not isinstance(recorded, str) or not _HASH_RE.match(recorded):
        problems.append(f"{label}.content_hash must have the form sha256:<64 lowercase hex digits>")
    if problems:
        return None, problems
    status = watch_feed.get("watch_status")
    return Feed(sid, path, feed_type, url, selector, recorded, status if isinstance(status, str) else None), []


def load_feeds(root: Path, source_ids: Sequence[str] | None = None, *, allow_missing_hash: bool = False) -> tuple[list[Feed], list[str]]:
    """Read the watch configuration of the sources under ``root``.

    Returns the selected feeds (all sources, sorted by id, when ``source_ids`` is empty) and a
    list of configuration problems. Unreadable source files are always reported.
    """
    directory = root / Layout.SOURCES
    if not directory.is_dir():
        return [], [f"no {Layout.SOURCES} directory under {root}"]
    problems: list[str] = []
    records: dict[str, tuple[Path, dict[str, Any]]] = {}
    try:
        paths = sorted(directory.iterdir())
    except OSError as exc:
        return [], [f"cannot list {Layout.SOURCES}: {exc}"]
    for path in paths:
        if path.name.startswith(".") or path.suffix != ".yaml":
            continue
        label = f"{Layout.SOURCES}/{path.name}"
        if path.is_symlink() or not path.is_file():
            problems.append(f"[{label}] is not a regular file (symlinks are refused)")
            continue
        try:
            doc = load_yaml(path)
        except (DuplicateKeyError, yaml.YAMLError, UnicodeDecodeError, OSError) as exc:
            problems.append(f"[{label}] cannot be read: {exc}")
            continue
        if not isinstance(doc, dict) or not isinstance(doc.get("id"), str):
            problems.append(f"[{label}] is not a source record with a string id")
            continue
        if doc["id"] in records:
            problems.append(f"[{label}] repeats source id {doc['id']!r}")
            continue
        records[doc["id"]] = (path, doc)
    wanted = list(dict.fromkeys(source_ids)) if source_ids else sorted(records)
    feeds: list[Feed] = []
    for sid in wanted:
        if sid not in records:
            problems.append(f"unknown source id {sid!r}")
            continue
        path, doc = records[sid]
        feed, feed_problems = _parse_watch_feed(sid, path, doc.get("watch_feed"), allow_missing_hash)
        problems.extend(feed_problems)
        if feed is not None:
            feeds.append(feed)
    return feeds, problems


# --------------------------------------------------------------------------------------------
# Checking with hysteresis
# --------------------------------------------------------------------------------------------


def observe(feed: Feed, fetcher: Fetcher, timeout: float) -> Observation:
    """Fetch a feed once and hash its canonical form; failures are recorded, not raised.

    The response is untrusted input. Any failure to fetch or canonicalize it becomes an error
    observation, which the caller reports as ``watch_error``, so one odd response can neither end
    the run nor be read as drift. Only :class:`WatchConfigError` propagates.
    """
    try:
        response = fetcher(feed.url, timeout=timeout, accept=ACCEPT_HEADERS[feed.feed_type])
    except FetchError as exc:
        return Observation(final_url=exc.url, status=exc.status, content_type=exc.content_type, error=str(exc))
    except WatchConfigError:
        raise
    except Exception as exc:
        return Observation(error=f"the fetch failed unexpectedly: {type(exc).__name__}: {exc}")
    observation = Observation(final_url=response.final_url, status=response.status, content_type=response.content_type, size=len(response.body))
    try:
        canonical = canonical_form(feed.feed_type, response.body, response.content_type, feed.selector)
    except CanonicalizationError as exc:
        observation.error = str(exc)
        return observation
    except WatchConfigError:
        raise
    except Exception as exc:
        observation.error = f"the response could not be canonicalized: {type(exc).__name__}: {exc}"
        return observation
    observation.hash = "sha256:" + hashlib.sha256(canonical).hexdigest()
    observation.canonical_length = len(canonical)
    if feed.feed_type != "pdf_sha256":
        observation.canonical_excerpt = canonical.decode("utf-8", errors="replace")[:EXCERPT_CHARS]
    return observation


def check_feed(
    feed: Feed,
    fetcher: Fetcher,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    confirm_delay: float = DEFAULT_CONFIRM_DELAY,
    sleep: Callable[[float], None] = time.sleep,
) -> CheckResult:
    """Check one feed.

    ok: the first fetch matches the recorded hash. Otherwise a confirmation fetch follows after
    ``confirm_delay`` seconds: drift if both new hashes agree, unstable if they differ.
    watch_error: a fetch failed or its response could not be canonicalized.
    """
    if feed.feed_type == MANUAL:
        return CheckResult(feed, MANUAL, None, [], "skipped: feed_type is manual")
    first = observe(feed, fetcher, timeout)
    if first.error is not None:
        return CheckResult(feed, WATCH_ERROR, None, [first], first.error)
    if first.hash == feed.recorded_hash:
        return CheckResult(feed, OK, first.hash, [first], f"{first.hash} matches the recorded hash")
    sleep(confirm_delay)
    second = observe(feed, fetcher, timeout)
    if second.error is not None:
        return CheckResult(feed, WATCH_ERROR, None, [first, second], f"confirmation fetch failed: {second.error}")
    if second.hash != first.hash:
        detail = f"fetches {confirm_delay:g}s apart disagree ({first.hash} then {second.hash}); the page is not stable under {CANONICALIZATION}"
        return CheckResult(feed, UNSTABLE, None, [first, second], detail)
    detail = f"recorded {feed.recorded_hash}, observed {first.hash} (confirmed by a second fetch {confirm_delay:g}s later)"
    return CheckResult(feed, DRIFT, first.hash, [first, second], detail)


def exit_code(results: Sequence[CheckResult]) -> int:
    """1 if any drift, else 3 if any feed could not be checked, else 0."""
    outcomes = {result.outcome for result in results}
    if DRIFT in outcomes:
        return EXIT_DRIFT
    if outcomes & {WATCH_ERROR, UNSTABLE}:
        return EXIT_UNCHECKED
    return EXIT_OK


# --------------------------------------------------------------------------------------------
# Surgical update of the source YAML
# --------------------------------------------------------------------------------------------

_WATCH_FEED_HEADER = re.compile(r"""(?:watch_feed|"watch_feed"|'watch_feed')[ \t]*:[ \t]*(?:#.*)?\Z""")
_KEY_LINE = re.compile(
    r"""(?P<indent>[ ]*)(?P<key>[A-Za-z_][A-Za-z0-9_]*|"[A-Za-z_][A-Za-z0-9_]*"|'[A-Za-z_][A-Za-z0-9_]*')"""
    r"""(?P<colon>[ \t]*:)(?P<rest>(?:[ \t].*)?)\Z"""
)
_DOUBLE_QUOTED = re.compile(r'"(?:[^"\\]|\\.)*"')
_SINGLE_QUOTED = re.compile(r"'(?:[^']|'')*'")
_AFTER_VALUE = re.compile(r"(?:[ \t]+#.*|[ \t]*)\Z")


def _is_content(line: str) -> bool:
    stripped = line.strip()
    return bool(stripped) and not stripped.startswith("#")


def _scalar_text(token: str) -> str | None:
    try:
        value = yaml.safe_load(token) if token else None
    except yaml.YAMLError:
        raise WatchConfigError(f"cannot parse the YAML value {token!r}; edit it by hand") from None
    if isinstance(value, dt.date):
        return value.isoformat()
    return value if isinstance(value, str) else None


def _format_scalar(value: str, style: str) -> str:
    if style == "'":
        return "'" + value.replace("'", "''") + "'"
    if style == "plain" and yaml.safe_load(value) == value:
        return value
    return json.dumps(value)


def rewrite_watch_feed(text: str, updates: Mapping[str, str]) -> tuple[str, list[str]]:
    """Rewrite only the value of ``watch_feed.<field>`` lines; every other byte is kept.

    ``updates`` maps fields of :data:`WATCH_FIELDS` to new values. A field that is absent from the
    block is appended to it, except ``watch_status: ok``, which is the schema default. Returns the new
    text and the fields whose value changed. Raises :class:`WatchConfigError` when the block is not a
    plain block mapping that can be edited line by line.
    """
    for key, value in updates.items():
        if key not in _FIELD_VALUE_RES or not isinstance(value, str) or not _FIELD_VALUE_RES[key].match(value):
            raise WatchConfigError(f"refusing to write watch_feed.{key} = {value!r}")
    contents: list[str] = []
    endings: list[str] = []
    pieces = text.split("\n")
    for number, piece in enumerate(pieces):
        is_last = number == len(pieces) - 1
        if is_last and not piece:
            break
        ending = "" if is_last else "\n"
        if piece.endswith("\r"):
            piece, ending = piece[:-1], "\r" + ending
        contents.append(piece)
        endings.append(ending)
    headers = [i for i, content in enumerate(contents) if _WATCH_FEED_HEADER.match(content)]
    if len(headers) != 1:
        raise WatchConfigError("expected exactly one block-style 'watch_feed:' line at column 0")
    start = headers[0] + 1
    end = start
    while end < len(contents) and (not _is_content(contents[end]) or contents[end][:1] in (" ", "\t")):
        end += 1
    block = [i for i in range(start, end) if _is_content(contents[i])]
    if not block:
        raise WatchConfigError("watch_feed is empty")
    indent = len(contents[block[0]]) - len(contents[block[0]].lstrip(" "))
    positions: dict[str, tuple[int, re.Match[str]]] = {}
    for i in block:
        match = _KEY_LINE.match(contents[i])
        if not match or len(match.group("indent")) != indent:
            continue
        key = match.group("key").strip("\"'")
        if key in WATCH_FIELDS:
            if key in positions:
                raise WatchConfigError(f"watch_feed.{key} appears twice")
            positions[key] = (i, match)

    changed: list[str] = []
    insertions: list[str] = []
    for key in WATCH_FIELDS:
        if key not in updates:
            continue
        value = updates[key]
        if key not in positions:
            if key == "watch_status" and value == OK:
                continue
            insertions.append(f"{' ' * indent}{key}: {json.dumps(value)}")
            changed.append(key)
            continue
        i, match = positions[key]
        rest = match.group("rest")
        stripped = rest.lstrip(" \t")
        lead = rest[: len(rest) - len(stripped)]
        if stripped.startswith('"') or stripped.startswith("'"):
            quoted = (_DOUBLE_QUOTED if stripped[0] == '"' else _SINGLE_QUOTED).match(stripped)
            if not quoted:
                raise WatchConfigError(f"watch_feed.{key} uses a multi-line quoted value; edit it by hand")
            token, style = quoted.group(0), stripped[0]
        elif not stripped or stripped.startswith("#"):
            # An empty (null) value, possibly followed by a comment: write the value before the comment.
            following = [j for j in block if j > i]
            if following and len(contents[following[0]]) - len(contents[following[0]].lstrip(" ")) > indent:
                raise WatchConfigError(f"watch_feed.{key} has a nested or multi-line value; edit it by hand")
            token, style, stripped, lead = "", '"', rest, " "
        elif stripped[0] in "&*!|>{[%@`":
            raise WatchConfigError(f"watch_feed.{key} uses an anchor, alias, tag, block scalar or flow value; edit it by hand")
        else:
            token, style = stripped.split()[0], "plain"
        after = stripped[len(token) :]
        if not _AFTER_VALUE.match(after):
            raise WatchConfigError(f"watch_feed.{key} has a value this tool cannot rewrite safely; edit it by hand")
        if _scalar_text(token) == value:
            continue
        contents[i] = match.group("indent") + match.group("key") + match.group("colon") + (lead or " ") + _format_scalar(value, style) + after
        changed.append(key)

    if insertions:
        last = block[-1]
        newline = "\r\n" if "\r\n" in text else "\n"
        if not endings[last]:
            endings[last] = newline
        for offset, line in enumerate(insertions, start=1):
            contents.insert(last + offset, line)
            endings.insert(last + offset, endings[last])
    return "".join(content + ending for content, ending in zip(contents, endings, strict=True)), changed


def planned_updates(result: CheckResult, today: dt.date) -> dict[str, str]:
    """The watch_feed fields that ``--update`` writes for a result.

    ok: last_checked and watch_status: ok. accepted: the new content_hash, last_checked and
    watch_status: ok. drift: watch_status: drift. unstable and watch_error: watch_status:
    watch_error, except that a recorded drift stays, because a check that could not be completed
    says nothing about the text and must not hide a confirmed change. In every case but ok and
    accepted, the recorded hash stays the last human-verified baseline and last_checked stays the
    date of the last successful check. Manual feeds are never written.
    """
    if result.feed.feed_type == MANUAL or result.outcome == MANUAL:
        return {}
    if result.outcome == OK:
        return {"last_checked": today.isoformat(), "watch_status": OK}
    if result.outcome == ACCEPTED and result.observed_hash:
        return {"content_hash": result.observed_hash, "last_checked": today.isoformat(), "watch_status": OK}
    if result.outcome == DRIFT:
        return {"watch_status": DRIFT}
    if result.feed.recorded_status == DRIFT:
        return {}
    return {"watch_status": WATCH_ERROR}


def _strict_source_document(text: str, what: str) -> dict[str, Any]:
    """Parse source text with the loader that rejects duplicate keys; WatchConfigError on any problem."""
    try:
        doc = load_yaml_text(text)
    except (DuplicateKeyError, yaml.YAMLError) as exc:
        raise WatchConfigError(f"{what} does not parse with the strict loader ({exc}); nothing was written") from None
    if not isinstance(doc, dict) or not isinstance(doc.get("watch_feed"), dict):
        raise WatchConfigError(f"{what} has no watch_feed mapping; nothing was written")
    return doc


def _verified_rewrite(original: str, updates: Mapping[str, str], what: str) -> tuple[str, list[str]]:
    """Rewrite ``original`` and check, in memory, that the result parses to the expected document.

    Returns the new text and the changed fields. Raises :class:`WatchConfigError` when the edit
    cannot be made line by line or would change anything but the intended values.
    """
    new_text, changed = rewrite_watch_feed(original, updates)
    if not changed:
        return new_text, changed
    expected = copy.deepcopy(_strict_source_document(original, what))
    for key in changed:
        expected["watch_feed"][key] = updates[key]
    if _strict_source_document(new_text, f"{what}, once rewritten,") != expected:
        raise WatchConfigError(f"{what}: the rewritten file does not parse to the expected document; nothing was written")
    return new_text, changed


def apply_updates(path: Path, updates: Mapping[str, str]) -> list[str]:
    """Rewrite the watch_feed fields of one source file in place and return the fields that changed.

    The file is read once. The rewritten text is parsed with the strict YAML loader and compared
    with the expected document in memory, then written to a temporary file next to the source,
    which must read back byte for byte before it replaces the original. Any failure leaves the
    source untouched and raises :class:`WatchConfigError`.
    """
    if not updates:
        return []
    if path.is_symlink():
        raise WatchConfigError(f"{path} is a symlink; refusing to write through it")
    original = path.read_bytes().decode("utf-8")
    new_text, changed = _verified_rewrite(original, updates, str(path))
    if not changed:
        return []
    data = new_text.encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp_path, stat.S_IMODE(path.stat().st_mode))
        if tmp_path.read_bytes() != data:
            raise WatchConfigError(f"{path}: the temporary file does not hold the verified text; nothing was written")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            tmp_path.unlink()
    return changed


# --------------------------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------------------------


def _today() -> dt.date:
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    if epoch and epoch.isdigit():
        return dt.datetime.fromtimestamp(int(epoch), tz=dt.timezone.utc).date()
    return dt.date.today()


# Output. Text lines carry remote text (excerpts, HTTP reason phrases, media types, error messages)
# to streams of any encoding: on Windows, output redirected to a file or a pipe is written in the
# ANSI code page, such as cp1252, with strict errors. Every line is escaped before it is printed, so
# printing never fails and never drops a character, and exit code 1 keeps meaning drift. JSON
# reports are written in ASCII.

# Characters that could act on a terminal or reorder what is shown: C0 and C1 controls, DEL, and the
# bidirectional embedding, override and isolate controls.
_TERMINAL_UNSAFE = re.compile("[\\x00-\\x1f\\x7f-\\x9f\\u202a-\\u202e\\u2066-\\u2069]")


def _escape(char: str) -> str:
    """A character as a JSON escape: ``\\uXXXX``, or a surrogate pair of two escapes above U+FFFF."""
    code = ord(char)
    if code < 0x10000:
        return f"\\u{code:04x}"
    code -= 0x10000
    return f"\\u{0xD800 + (code >> 10):04x}\\u{0xDC00 + (code & 0x3FF):04x}"


def _encodes(text: str, encoding: str | None) -> bool:
    if encoding is None:
        return True
    try:
        text.encode(encoding)
    except (LookupError, ValueError):  # ValueError includes UnicodeEncodeError
        return False
    return True


def _printable(text: str, encoding: str | None) -> str:
    """``text`` with every character that could act on a terminal, or that ``encoding`` cannot encode, escaped.

    ``encoding`` is the output stream's. None stands for a stream of str, such as io.StringIO, which
    takes any character; an encoding that Python does not know is treated as ASCII. Escaping, rather
    than the stream's error handler, keeps every character: a strict stream would raise, and a
    lenient one would print ``?``.
    """
    if encoding is not None:
        try:
            codecs.lookup(encoding)
        except LookupError:
            encoding = "ascii"
    if _TERMINAL_UNSAFE.search(text) is None and _encodes(text, encoding):
        return text
    return "".join(_escape(char) if _TERMINAL_UNSAFE.match(char) or not _encodes(char, encoding) else char for char in text)


def _say(stream: TextIO, text: str) -> None:
    """Print one line of text output, escaped by :func:`_printable` for the stream's encoding."""
    encoding = getattr(stream, "encoding", None)
    print(_printable(text, encoding if isinstance(encoding, str) else None), file=stream)


def _say_lines(stream: TextIO, text: str) -> None:
    """Print a message that may span lines, such as a YAML parser error, one escaped line at a time."""
    for line in text.split("\n"):
        _say(stream, line)


def _print_json(stream: TextIO, document: Any) -> None:
    """Print a JSON document in ASCII, with every non-ASCII character as a ``\\uXXXX`` escape, so any stream takes it."""
    print(json.dumps(document, indent=2, ensure_ascii=True), file=stream)


def _report_problems(problems: Sequence[str], as_json: bool, stderr: TextIO) -> int:
    if as_json:
        _print_json(stderr, {"error": "config", "problems": list(problems)})
    else:
        _say(stderr, f"FAILED with {len(problems)} configuration problem(s):")
        for problem in problems:
            _say_lines(stderr, f"  - {problem}")
    return EXIT_CONFIG


def _preflight(feeds: Sequence[Feed], will_write: bool) -> list[str]:
    """Problems that can be found before any network access: selectors and editable YAML.

    When results will be written, every field is rewritten in memory with placeholder values and the
    result is parsed and compared exactly as :func:`apply_updates` does, so a file the watcher could
    not update is reported before anything is fetched.
    """
    problems: list[str] = []
    placeholders = {"content_hash": "sha256:" + "0" * 64, "last_checked": "1970-01-01", "watch_status": WATCH_ERROR}
    for feed in feeds:
        if feed.feed_type == MANUAL:
            continue
        if feed.selector is not None:
            try:
                check_selector(feed.selector)
            except WatchConfigError as exc:
                problems.append(f"[{feed.source_id}] {exc}")
        if will_write and feed.path is not None:
            try:
                if feed.path.is_symlink():
                    raise WatchConfigError("the file is a symlink; refusing to write through it")
                _verified_rewrite(feed.path.read_bytes().decode("utf-8"), placeholders, "the source file")
            except (WatchConfigError, UnicodeDecodeError, OSError) as exc:
                problems.append(f"[{feed.source_id}] cannot be updated in place: {exc}")
    return problems


def _describe(result: CheckResult) -> str:
    feed = result.feed
    where = f"{feed.feed_type} {feed.url}" + (f" (selector {feed.selector!r})" if feed.selector else "")
    if result.outcome == MANUAL:
        return result.detail
    return f"{where}: {result.detail}"


def _quoted(text: str) -> str:
    """Remote text as a JSON string. :func:`_say` escapes what is unsafe to print with JSON escapes, so
    the printed string still decodes, as JSON, to the exact text."""
    return json.dumps(text, ensure_ascii=False)


def _canonical_summary(observation: Observation) -> str | None:
    """One line saying how much was hashed and how it begins, or None when nothing was hashed."""
    if observation.canonical_length is None:
        return None
    if observation.canonical_excerpt is None:
        return f"canonical form: the {observation.canonical_length}-byte file itself"
    excerpt = observation.canonical_excerpt
    if len(excerpt.encode("utf-8")) < observation.canonical_length:
        return f"canonical text, {observation.canonical_length} bytes, first {len(excerpt)} characters: {_quoted(excerpt)}"
    return f"canonical text, {observation.canonical_length} bytes: {_quoted(excerpt)}"


_NOT_THE_TEXT = "if it is not the text you mean to watch (a cookie wall, a bot check, an error page, or the wrong part of the page)"
_READ_BEFORE_RECORDING = f"Read the canonical text before recording this hash: {_NOT_THE_TEXT}, choose a selector or another URL instead."
_READ_BEFORE_COMMITTING = (
    f"Read the canonical text of each accepted source before committing: {_NOT_THE_TEXT}, revert the change and choose a selector or another URL."
)


def run_watch(
    root: Path,
    source_ids: Sequence[str] | None = None,
    *,
    update: bool = False,
    accept: bool = False,
    timeout: float = DEFAULT_TIMEOUT,
    confirm_delay: float = DEFAULT_CONFIRM_DELAY,
    as_json: bool = False,
    fetcher: Fetcher | None = None,
    sleep: Callable[[float], None] = time.sleep,
    today: dt.date | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Check the selected sources and print a report; returns the exit code.

    ``accept`` records a confirmed new hash as the baseline of the named sources; it requires
    ``source_ids`` and implies ``update``.
    """
    stdout = stdout if stdout is not None else sys.stdout
    stderr = stderr if stderr is not None else sys.stderr
    if accept and not source_ids:
        return _report_problems(["--accept requires at least one --source ID"], as_json, stderr)
    feeds, problems = load_feeds(root, source_ids, allow_missing_hash=accept)
    if not problems:
        problems = _preflight(feeds, update or accept)
    if problems:
        return _report_problems(problems, as_json, stderr)

    fetch = fetcher if fetcher is not None else https_fetch
    try:
        results = [check_feed(feed, fetch, timeout=timeout, confirm_delay=confirm_delay, sleep=sleep) for feed in feeds]
    except WatchConfigError as exc:
        return _report_problems([str(exc)], as_json, stderr)
    for result in results:
        if accept and result.outcome == DRIFT:
            result.outcome = ACCEPTED
            if result.feed.recorded_hash is None:
                result.detail = f"recorded {result.observed_hash} as the first baseline"
            else:
                result.detail = f"recorded {result.observed_hash} as the new baseline (was {result.feed.recorded_hash})"

    day = today or _today()
    written: list[CheckResult] = []
    if update or accept:
        for result in results:
            if result.feed.path is None:
                continue
            try:
                result.updated_fields = apply_updates(result.feed.path, planned_updates(result, day))
            except (WatchConfigError, OSError) as exc:
                problems.append(f"[{result.feed.source_id}] {exc}")
            if result.updated_fields:
                written.append(result)
    code = EXIT_CONFIG if problems else exit_code(results)

    counts = {outcome: sum(1 for r in results if r.outcome == outcome) for outcome in OUTCOMES}
    if as_json:
        report = {
            "canonicalization": CANONICALIZATION,
            "checked_on": day.isoformat(),
            "summary": counts,
            "exit_code": code,
            "results": [result.as_dict(root) for result in results],
        }
        if problems:
            report["problems"] = problems
        _print_json(stdout, report)
        return code

    width = max((len(r.feed.source_id) for r in results), default=0)
    for result in results:
        _say(stdout, f"{result.outcome:<11} {result.feed.source_id:<{width}}  {_describe(result)}")
        canonical = _canonical_summary(result.observations[0]) if result.outcome == ACCEPTED else None
        if canonical:
            _say(stdout, f"{'':<11} {'':<{width}}  {canonical}")
    if counts[ACCEPTED]:
        _say(stdout, _READ_BEFORE_COMMITTING)
    summary = ", ".join(f"{counts[o]} {o}" for o in OUTCOMES if counts[o])
    _say(stdout, f"Checked {len(results)} source(s) with {CANONICALIZATION}: {summary or 'nothing to check'}.")
    if counts[DRIFT]:
        drifted = " ".join(f"--source {r.feed.source_id}" for r in results if r.outcome == DRIFT)
        _say(
            stdout,
            "Drift means the watched text changed since its hash was recorded. Re-verify the anchors of each drifted "
            f"source against the official text, then record the new baseline with: lgrc watch {drifted} --accept",
        )
    for result in written:
        relative = result.feed.path.relative_to(root) if result.feed.path and result.feed.path.is_relative_to(root) else result.feed.path
        _say(stdout, f"Updated {relative}: {', '.join(result.updated_fields)}.")
    if written:
        _say(stdout, "Source files changed: run `lgrc build` to refresh dist/lgrc-graph.json.")
    for problem in problems:
        _say_lines(stderr, f"FAILED: {problem}")
    return code


def run_probe(
    url: str,
    feed_type: str = "html_hash",
    selector: str | None = None,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    confirm_delay: float = DEFAULT_CONFIRM_DELAY,
    as_json: bool = False,
    fetcher: Fetcher | None = None,
    sleep: Callable[[float], None] = time.sleep,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Fetch a URL twice, ``confirm_delay`` seconds apart, and report both hashes. Writes no file.

    Returns 0 when both fetches succeed and agree, 3 otherwise, 2 on a usage error.
    """
    stdout = stdout if stdout is not None else sys.stdout
    stderr = stderr if stderr is not None else sys.stderr
    problems: list[str] = []
    try:
        validate_url(url)
    except UnsafeURLError as exc:
        problems.append(f"--probe {url!r} is refused: {exc}")
    if feed_type not in FETCHED_FEED_TYPES:
        problems.append(f"--feed-type must be one of: {', '.join(FETCHED_FEED_TYPES)}")
    elif selector is not None:
        if feed_type not in SELECTOR_FEED_TYPES:
            problems.append("--selector is only supported with --feed-type html_hash or index_page")
        else:
            try:
                check_selector(selector)
            except WatchConfigError as exc:
                problems.append(str(exc))
    if problems:
        return _report_problems(problems, as_json, stderr)

    fetch = fetcher if fetcher is not None else https_fetch
    feed = Feed("(probe)", None, feed_type, url, selector, None)
    first = observe(feed, fetch, timeout)
    sleep(confirm_delay)
    second = observe(feed, fetch, timeout)
    stable = first.error is None and second.error is None and first.hash == second.hash
    code = EXIT_OK if stable else EXIT_UNCHECKED
    if as_json:
        report = {
            "canonicalization": CANONICALIZATION,
            "url": url,
            "feed_type": feed_type,
            "selector": selector,
            "confirm_delay": confirm_delay,
            "fetches": [first.as_dict(), second.as_dict()],
            "stable": stable,
            "content_hash": first.hash if stable else None,
            "canonical_length": first.canonical_length if stable else None,
            "canonical_excerpt": first.canonical_excerpt if stable else None,
        }
        _print_json(stdout, report)
        return code
    _say(stdout, f"probe {url} as {feed_type}" + (f" with selector {selector!r}" if selector else "") + f" ({CANONICALIZATION})")
    for number, obs in enumerate((first, second), start=1):
        status = f"HTTP {obs.status}" if obs.status is not None else "no response"
        facts = f"{status}, {obs.content_type or 'no content type'}" + (f", {obs.size} bytes" if obs.size is not None else "")
        _say(stdout, f"  fetch {number}: {facts}: {obs.hash or 'ERROR ' + str(obs.error)}")
        canonical = _canonical_summary(obs)
        if canonical:
            _say(stdout, f"           {canonical}")
    if stable:
        _say(stdout, f"stable: both fetches agree. To watch this page, record content_hash: {first.hash}")
        _say(stdout, _READ_BEFORE_RECORDING)
    elif first.error is None and second.error is None:
        _say(stdout, f"unstable: the hashes differ {confirm_delay:g}s apart; this page is not stable under {CANONICALIZATION}")
    else:
        _say(stdout, "error: at least one fetch failed or could not be canonicalized")
    return code


def _positive_seconds(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a number") from None
    if not 0 < seconds < float("inf"):
        raise argparse.ArgumentTypeError("must be a positive number of seconds")
    return seconds


def _non_negative_seconds(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a number") from None
    if not 0 <= seconds < float("inf"):
        raise argparse.ArgumentTypeError("must be zero or a positive number of seconds")
    return seconds


def cmd_watch(args: argparse.Namespace) -> int:
    """Entry point of ``lgrc watch``.

    Exit code 1 means confirmed drift and nothing else. An unexpected internal error is printed with
    its traceback and exits with 2, not with the interpreter's default 1, which automation would read
    as drift. Usage and configuration errors (ValueError) are left to ``lgrc``'s handler (exit 2).
    """
    try:
        return _watch_command(args)
    except ValueError:
        raise
    except Exception:
        traceback.print_exc(file=sys.stderr)
        print("FAILED: internal error in lgrc watch (traceback above); exiting with 2 so that it is not read as drift", file=sys.stderr)
        return EXIT_CONFIG


def _watch_command(args: argparse.Namespace) -> int:
    if args.probe is not None:
        conflicts = [flag for flag, value in (("--source", args.sources), ("--update", args.update), ("--accept", args.accept)) if value]
        if conflicts:
            return _report_problems([f"--probe cannot be combined with {', '.join(conflicts)}"], args.as_json, sys.stderr)
        return run_probe(
            args.probe,
            args.feed_type or "html_hash",
            args.selector,
            timeout=args.timeout,
            confirm_delay=args.confirm_delay,
            as_json=args.as_json,
        )
    if args.feed_type is not None or args.selector is not None:
        return _report_problems(["--feed-type and --selector are only valid with --probe"], args.as_json, sys.stderr)
    return run_watch(
        Path(args.root).resolve(),
        args.sources,
        update=args.update,
        accept=args.accept,
        timeout=args.timeout,
        confirm_delay=args.confirm_delay,
        as_json=args.as_json,
    )


_EPILOG = """\
outcomes:
  ok           the canonical hash matches watch_feed.content_hash
  drift        it differs, and a confirmation fetch --confirm-delay seconds later agrees
  unstable     the two new fetches disagree: the page does not suit this canonicalization
  watch_error  a fetch failed or the response could not be canonicalized
  manual       feed_type manual: not fetched

--update writes watch_status (ok, drift or watch_error) and, on ok, last_checked into the
source files; a drifted hash is never recorded automatically. After re-verifying a drifted
source against the official text, record its new baseline with --source ID --accept.
Before recording a baseline, read the canonical text that --probe and --accept print.

exit codes: 0 ok or manual only, 1 drift, 2 usage, configuration or internal error,
3 no drift but at least one feed could not be checked.
See docs/spec/watch-canonicalization.md."""


def register_cli(sub: argparse._SubParsersAction) -> None:
    """Add the ``watch`` sub-command to the ``lgrc`` parser."""
    p = sub.add_parser(
        "watch",
        help="check official sources for changes",
        description=f"Fetch each source's watch_feed and compare its {CANONICALIZATION} SHA-256 with the recorded hash.",
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--root", default=".", help="workspace root (default: current directory)")
    p.add_argument("--source", dest="sources", action="extend", nargs="+", metavar="ID", help="check only these source ids")
    p.add_argument("--update", action="store_true", help="write the results into the source files")
    p.add_argument("--accept", action="store_true", help="record the confirmed new hash of the --source ids as their baseline")
    p.add_argument("--timeout", type=_positive_seconds, default=DEFAULT_TIMEOUT, help="seconds per fetch (default: 20)")
    p.add_argument(
        "--confirm-delay",
        type=_non_negative_seconds,
        default=DEFAULT_CONFIRM_DELAY,
        help="seconds before the confirmation fetch (default: 5)",
    )
    p.add_argument("--json", dest="as_json", action="store_true", help="print a JSON report")
    p.add_argument("--probe", metavar="URL", help="fetch URL twice, print both hashes and whether they agree; writes nothing")
    p.add_argument("--feed-type", choices=FETCHED_FEED_TYPES, help="canonicalization for --probe (default: html_hash)")
    p.add_argument("--selector", help="CSS selector for --probe (html_hash and index_page only)")
    p.set_defaults(func=cmd_watch)
