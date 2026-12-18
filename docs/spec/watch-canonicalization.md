# Source watch: fetch policy and canonical forms (lgrc-canon-v1)

Status: normative for Open LGRC 0.1. Reference implementation: `src/open_lgrc/watch.py`.
Tests: `tests/test_watch.py`, which also checks the test vectors in section 9.

## 1. Purpose

`lgrc watch` checks whether the official text behind a source record has changed since a person
verified it. For every source whose `watch_feed.feed_type` is not `manual`, it fetches
`watch_feed.url`, reduces the response to a canonical form and compares the SHA-256 of that form
with the recorded `watch_feed.content_hash`.

The canonical forms are built so that the hash moves when the content moves, and stays put when
only presentation changes: markup, scripts, styles, whitespace, the order of entries in a feed or
of keys in a JSON object. The watcher cannot tell a legal change from an editorial one. A person
decides that.

This document fixes the rules behind the identifier `lgrc-canon-v1`. A change to these rules that
can give a different hash for the same response needs a new identifier and a new baseline for every
source that uses the changed rule.

## 2. Hash format

`sha256:` followed by the 64 lowercase hexadecimal digits of SHA-256 over the canonical byte
string. This is the `$defs/sha256` format of `schemas/source.schema.json`.

## 3. Retrieval

### 3.1 URL policy

A URL is fetched only if all of the following hold:

- the scheme is `https`;
- it carries no user name or password;
- the host is not an IPv4 or IPv6 literal;
- the last label of the host is not one of `alt`, `arpa`, `corp`, `example`, `home`, `internal`,
  `invalid`, `lan`, `local`, `localdomain`, `localhost`, `onion`, `test`;
- the host, lowercased and IDNA-encoded, is a DNS name of at most 253 characters with at least two
  labels and no trailing dot, made of labels of letters, digits and hyphens, and its last label is
  either 2 to 63 letters or an `xn--` label. A single-label host such as `intranet` is refused
  because resolvers complete it with local search domains. This also refuses numeric host forms
  such as `2130706433` or `0x7f.1`, which some resolvers read as IP addresses;
- the URL is at most 2048 characters long, contains no whitespace or control characters, is valid
  Unicode (no unpaired surrogate), and does not name port 0.

Non-ASCII characters are allowed; section 3.3 says how such a URL is requested.

### 3.2 Addresses

The host name is resolved before connecting. If any of the resolved addresses is not globally
routable (private, loopback, link-local, shared, reserved, multicast or unspecified), the fetch
fails. An IPv4-mapped IPv6 address is judged by its IPv4 address. The connection is then opened to
an address that passed this check, not to the name again, so a second DNS answer cannot send it
elsewhere. Proxy settings from the environment are not used.

### 3.3 Request

Every request is a `GET` over TLS 1.2 or later, with certificate and host name verification, and
with these headers:

| Header | Value |
|---|---|
| `User-Agent` | `open-lgrc-watch/0.1 (+https://github.com/open-lgrc/open-lgrc)` |
| `Accept` | depends on the feed type, see below |
| `Accept-Encoding` | `identity` |

| Feed type | `Accept` |
|---|---|
| `html_hash`, `index_page` | `text/html,application/xhtml+xml;q=0.9,*/*;q=0.1` |
| `pdf_sha256` | `application/pdf,*/*;q=0.1` |
| `eli_atom` | `application/atom+xml,application/rss+xml;q=0.9,application/xml;q=0.8,*/*;q=0.1` |
| `rss` | `application/rss+xml,application/atom+xml;q=0.9,application/xml;q=0.8,*/*;q=0.1` |
| `api` | `application/json,*/*;q=0.1` |

No cookie is stored or sent, and no credentials or `Authorization` header are sent.

A URL with non-ASCII characters is requested in its ASCII form, as browsers do: a non-ASCII host
in its IDNA form, and every other non-ASCII character as the percent-encoded bytes of its UTF-8
encoding. ASCII characters, existing percent-escapes included, are sent as written, so an ASCII URL
is requested exactly as it appears in the source record. For example, `https://www.gov.il/he/חוק`
is requested as `https://www.gov.il/he/%D7%97%D7%95%D7%A7`.

### 3.4 Redirects

Responses with status 301, 302, 303, 307 or 308 are followed by the watcher itself, at most 5
times. Each target, resolved against the current URL, must pass the URL policy of 3.1 and must be
the registrable domain of the original host or one of its subdomains. A redirect that fails either
test ends the fetch.

The registrable domain is approximated without the Public Suffix List: it is the last two labels of
the host, or the last three when the last label has two letters and the label before it is one of
`ac`, `co`, `com`, `edu`, `go`, `gob`, `gouv`, `gov`, `govt`, `gv`, `idf`, `k12`, `ltd`, `mil`,
`muni`, `net`, `nhs`, `nic`, `org`, `plc`, `police`, `sch`.

| Original host | Registrable domain | Redirects allowed to |
|---|---|---|
| `eur-lex.europa.eu` | `europa.eu` | `europa.eu` and `*.europa.eu` |
| `www.legislation.gov.uk` | `legislation.gov.uk` | `legislation.gov.uk` and `*.legislation.gov.uk` |
| `main.knesset.gov.il` | `knesset.gov.il` | `knesset.gov.il` and `*.knesset.gov.il` |
| `ofac.treasury.gov` | `treasury.gov` | `treasury.gov` and `*.treasury.gov` |

### 3.5 Response

Only HTTP 200 is a usable response. Every other status fails the fetch, including 2xx statuses
that bot-protection services use for challenge pages. A `Content-Encoding` other than `identity`
fails the fetch.

The size limit is 5 MiB (5,242,880 bytes). A response that declares a larger `Content-Length` fails
before its body is read. The body is read in chunks of at most 64 KiB, and the fetch fails as soon
as more than 5,242,880 bytes have arrived.

A body cut off before its declared `Content-Length` fails the fetch. So does a chunked body cut off
inside a chunk, or anywhere before its last, zero-length chunk. Such a response is never hashed. A
body delimited only by the connection closing, with neither `Content-Length` nor chunked encoding,
cannot be checked for truncation: if the server closes the connection early, the part that arrived
is hashed.

The timeout (`--timeout`, default 20 seconds) sets one deadline for the whole fetch, redirects
included. It is checked before each request. Every read of a response, from the status line to the
end of the body, waits at most until the deadline: before each read from the socket, the socket
timeout is set to the time left, and a read that would start after the deadline fails at once. A
server that sends its headers or its body a byte at a time therefore cannot hold a fetch past the
deadline, whether the body has a `Content-Length`, is chunked or ends when the connection closes.

The steps before the response are bounded differently. Name resolution follows the system
resolver's own timeouts. Each attempt to connect to one of the host's addresses may take up to the
time left when the request started, and so may the TLS handshake and the sending of the request;
the addresses are tried one at a time. Run scheduled watches under a job-level time limit, such as
`timeout-minutes` in GitHub Actions.

## 4. Canonical forms

### 4.1 Text normalization

Several rules normalize text in three steps:

1. Apply Unicode Normalization Form C (NFC).
2. Replace every run of whitespace with a single U+0020 SPACE. Whitespace is exactly this set of
   29 characters: U+0009 to U+000D, U+001C to U+0020, U+0085, U+00A0, U+1680, U+2000 to U+200A,
   U+2028, U+2029, U+202F, U+205F and U+3000. These are the characters for which Python's
   `str.isspace()` is true; the set is written out so that the result does not depend on the
   interpreter. Zero-width characters such as U+200B and U+FEFF are not whitespace.
3. Remove the space at the start and at the end, if any.

### 4.2 Decoding text

The body of a text response is decoded with the first encoding found by these steps:

1. a byte-order mark: `EF BB BF` is UTF-8, `FF FE` is UTF-16LE, `FE FF` is UTF-16BE. The mark is
   not part of the text;
2. the `charset` parameter of `Content-Type`, if it names a usable text encoding;
3. the first match of `<meta[^>]*?charset\s*=\s*["']?\s*([A-Za-z0-9._:-]+)` (case-insensitive) in
   the first 1024 bytes, if it names a usable text encoding. A UTF-16 label found this way is read
   as UTF-8, since the bytes it was found in are ASCII;
4. UTF-8.

Bytes that cannot be decoded become U+FFFD.

A label names a usable text encoding when Python's codec registry knows it and decoding the body
with it, with U+FFFD for undecodable bytes, succeeds. Any other label is skipped as if it were
absent: an unknown name, a binary transform that the registry also holds (`base64`, `hex`, `zlib`,
`bz2`, `rot13`, `uu`, `quopri`), or a codec that refuses replacement or always fails (`idna`,
`undefined`). The labels of the Windows-only codecs `mbcs` and `oem` (`mbcs`, `ansi`, `dbcs`, `oem`)
are always skipped, so the result does not depend on the operating system. Since the label comes
from the server, an unusable label never fails the check. A usable label can still be wrong:
`utf-32` applied to an ASCII page decodes without error into replacement characters, which the
excerpt of section 8 shows.

### 4.3 `html_hash` and `index_page`

1. If the response declares a media type, it must be `text/html` or `application/xhtml+xml`.
   Otherwise the check fails.
2. Decode the body as in 4.2.
3. Without a selector, take the visible text of the whole document (step 4). With a selector
   (`watch_feed.selector`, a CSS selector):
   - parse the document with BeautifulSoup 4 using Python's `html.parser` backend. lxml and
     html5lib are never used, because they build different trees;
   - apply the selector with soupsieve and drop every match that lies inside another match;
   - serialize each remaining match back to HTML, take its visible text (step 4), and join the
     texts in document order with one space.

   If the selector matches nothing, the check fails. If beautifulsoup4 is not installed, a feed with
   a selector is a configuration error: the watcher never falls back to hashing the whole page.
4. Visible text: tokenize the markup with Python's `html.parser`, with character references
   decoded. Keep the character data, except:
   - text inside `script`, `style`, `noscript` and `template` elements;
   - comments, CDATA sections, processing instructions and declarations.

   Every start or end tag of the following elements adds one space: `address`, `article`, `aside`,
   `blockquote`, `body`, `br`, `caption`, `center`, `dd`, `details`, `dialog`, `div`, `dl`, `dt`,
   `fieldset`, `figcaption`, `figure`, `footer`, `form`, `h1` to `h6`, `head`, `header`, `hgroup`,
   `hr`, `html`, `legend`, `li`, `main`, `menu`, `nav`, `ol`, `option`, `p`, `pre`, `search`,
   `section`, `summary`, `table`, `tbody`, `td`, `tfoot`, `th`, `thead`, `title`, `tr`, `ul`. Other
   tags add nothing, so markup inside a word (`<b>Art</b>icle`) does not split it. Tags inside the
   four dropped elements add nothing either, and an element of those four that is never closed
   hides the rest of the document.
5. Normalize as in 4.1. If the result is empty, the check fails: a page that renders its text with
   JavaScript would otherwise hash to the same constant forever.
6. The canonical bytes are the UTF-8 encoding of the result.

### 4.4 `pdf_sha256`

The canonical bytes are the response body, unchanged. The first 1024 bytes must contain `%PDF-`;
otherwise the check fails, so that an HTML block page served in place of a PDF is reported as an
error and not as drift.

### 4.5 `eli_atom` and `rss`

The two feed types share one rule. Both accept Atom 1.0, RSS 2.0 and RSS 1.0; the format is taken
from the root element.

1. Parse the body as XML with expat. A document with a DOCTYPE declaration is refused, which rules
   out entity expansion and external entities. The encoding comes from the byte-order mark or the
   XML declaration; the HTTP `charset` parameter is ignored. The parser reads UTF-8, UTF-16,
   ISO-8859-1 and US-ASCII itself, and any other encoding through Python's codec registry, one byte
   per character. An XML declaration that names an encoding it cannot read fails the check: an
   unknown name, a binary transform such as `base64`, or a multi-byte encoding such as `Shift_JIS`
   or `UTF-32`.
2. Entries:
   - Atom: the `entry` children of the root `feed` (namespace `http://www.w3.org/2005/Atom`);
   - RSS 2.0: the `item` elements under `channel` in the root `rss`;
   - RSS 1.0: the `item` children of the root `rdf:RDF` (namespace `http://purl.org/rss/1.0/`).

   Any other root element fails the check, and so does a feed without entries.
3. For each entry, take:
   - identifier: the first non-empty of the Atom `id`, the RSS `guid`, the `rdf:about` attribute,
     the `href` of the first Atom `link` whose `rel` is absent or `alternate`, and the RSS `link`;
   - timestamp: the first non-empty of the Atom `updated`, the Atom `published`, the RSS `pubDate`
     and the Dublin Core `date` (namespace `http://purl.org/dc/elements/1.1/`).

   Each value is the text of the element, or the attribute value, normalized as in 4.1.

   An entry without an identifier fails the check, and so does a feed in which no entry has a
   timestamp. Without them the lines would record little more than the number of entries, and a
   replaced or amended entry would keep the hash. In a feed where some entries have a timestamp,
   the timestamp of an entry without one is the empty string. For a feed without identifiers or
   dates, consider the `api` feed type, which hashes all of the document's text, feed-level dates
   included (4.6).
4. Write one line per entry: identifier, `|`, timestamp. Nothing is escaped.
5. Sort the lines by code point, join them with U+000A (no newline at the end) and encode as UTF-8.

Feed-level metadata such as the feed's own `updated` or `lastBuildDate`, and the bodies of the
entries, are not part of the canonical form. A feed that regenerates its timestamp on every request
therefore keeps its hash.

### 4.6 `api`

1. Decode the body as in 4.2.
2. The response is JSON if its media type is `application/json` or ends in `+json`, or if its first
   non-whitespace character is `{` or `[`. JSON is parsed strictly: duplicate object keys and the
   constants `NaN`, `Infinity` and `-Infinity` are refused, and a JSON response that does not parse
   fails the check. The canonical form is the output of Python's
   `json.dumps(value, sort_keys=True, separators=(",", ":"))`: keys sorted by code point, no
   whitespace between tokens, every non-ASCII character written as a `\uXXXX` escape with lowercase
   hexadecimal digits, and floating-point numbers in Python's shortest round-trip form.
3. Otherwise, unless the media type is `text/html` or `application/xhtml+xml`, the response is XML
   if its media type is `application/xml` or `text/xml` or ends in `+xml`, or if the decoded body
   begins with `<?xml`. The body bytes are parsed as in 4.5, step 1: expat, no DOCTYPE, the encoding
   from the byte-order mark or the XML declaration. The result is the text of every text node in
   document order, CDATA sections included, joined with one space and normalized as in 4.1.
   Attributes, comments and processing instructions are not part of it. Every element boundary
   separates words, so markup inside a word (`Art<b>icle</b>`) splits it. XML that does not parse,
   and a document without text, fail the check.
4. Any other response is reduced with the visible-text rule of 4.3 (without a selector).
5. The canonical bytes are the UTF-8 encoding of the result.

XML never goes through `html.parser`. That parser applies HTML parsing modes by element name and
drops CDATA sections, so an XML `Title` or `Script` element can keep its child markup as text,
depending on the Python version, and a change inside CDATA would not move the hash.

The JSON form is close to RFC 8785 (JCS) but not identical: JCS sorts keys by UTF-16 code units,
writes non-ASCII characters directly and formats numbers by the ECMAScript rules.

### 4.7 `manual`

Not fetched.

### 4.8 Selectors

A selector is allowed only with `html_hash` and `index_page`. A selector on any other feed type is
a configuration error rather than being ignored.

## 5. Checking a feed

1. Fetch and canonicalize once. If that fails, the outcome is `watch_error`. If the hash equals
   `content_hash`, the outcome is `ok`.
2. Otherwise wait `--confirm-delay` seconds (default 5) and fetch and canonicalize again.
3. If the second attempt fails, the outcome is `watch_error`. If the two new hashes are equal, the
   outcome is `drift`. If they differ, it is `unstable`.

A page that changes between the two fetches is `unstable` even when the second fetch matches the
recorded hash. Such a page does not suit this canonical form as configured; a narrower selector
usually helps.

Any failure to fetch or reduce a response, an unforeseen error included, gives `watch_error` for
that feed alone. The other feeds are still checked, reported and, with `--update`, recorded.

| Outcome | Meaning |
|---|---|
| `ok` | the canonical hash matches `content_hash` |
| `drift` | the hash differs, and a second fetch after the delay agrees with the first |
| `accepted` | a drift that `--accept` recorded as the new baseline |
| `unstable` | the two new fetches disagree |
| `watch_error` | a fetch failed, or the response could not be reduced to its canonical form |
| `manual` | `feed_type: manual`; nothing is fetched |

## 6. Recording results

`--update` rewrites only `watch_feed.content_hash`, `watch_feed.last_checked` and
`watch_feed.watch_status`, and only for feeds that are not `manual`:

| Outcome | `content_hash` | `last_checked` | `watch_status` |
|---|---|---|---|
| `ok` | unchanged | today | `ok` |
| `drift` | unchanged | unchanged | `drift` |
| `unstable`, `watch_error` | unchanged | unchanged | `watch_error`; a recorded `drift` stays |
| `accepted` | the confirmed new hash | today | `ok` |

The recorded `content_hash` is the baseline that a person verified, and the watcher never moves it
on its own. A drift therefore stays visible until someone acts on it:

- `watch_status: drift` compiles to `drift_status: drift`, and `watch_status: watch_error` to
  `drift_status: watch_error`. `lgrc evaluate` then warns that the source needs re-verification,
  and every golden eval with `max_source_drift_allowed: clean_only` that uses the source fails
  `lgrc validate`.
- A check that could not be completed does not replace a recorded `drift` with `watch_error`: it
  says nothing about the text, and the confirmed change still needs review. The status returns to
  `ok` through `--accept`, or through a check whose hash matches the recorded baseline again.
- `last_checked` is the date the watcher last confirmed the baseline. A feed that keeps failing
  stops moving it, and `lgrc freshness` reports the source as overdue once `check_cadence_days`
  have passed.

`--accept`, which requires one or more `--source` IDs and implies `--update`, records the confirmed
new hash of a drifted feed as its baseline. Use it after re-verifying the source's anchors against
the official text. It also records the first baseline of a feed whose `content_hash` is missing. It
never records the hash of an unstable page. For each hash it records, it prints the length of the
canonical form and its first 200 characters; read them before committing the change (section 8).

Today is the local date, or the UTC date of `SOURCE_DATE_EPOCH` when that variable is set.

The source file is edited line by line. Only the value of an affected line changes: the key,
trailing comments, line endings and every other line stay byte for byte the same. The quoting style
stays too, except that a plain value is written in double quotes when the new value would not read
back as a string: a plain `2026-12-15` is a date in YAML, so `last_checked` is written as
`"2026-12-18"`. A field missing from the block is added after the block's last line, except
`watch_status: ok`, which is the schema default. Flow mappings, anchors, aliases, tags, block
scalars and multi-line values are refused, and so are symlinked files. The new text is parsed with
the loader that rejects duplicate keys and compared with the expected document; it is then written
to a temporary file next to the source, which must read back byte for byte before it replaces the
original. Before any fetch, the same rewrite, parse and comparison run in memory on every file that
`--update` or `--accept` may change, so a file the watcher cannot update is reported before the
network is used.

After an update, run `lgrc build` to refresh `dist/lgrc-graph.json`. Commit recorded drift through a
pull request, since it is meant to fail validation until it is resolved.

## 7. Exit codes

| Code | Meaning |
|---|---|
| 0 | every fetched feed is `ok` or `accepted`, or only `manual` feeds were selected |
| 1 | at least one feed drifted |
| 2 | usage or configuration error, found before any fetch where possible; a source file that could not be written; an unexpected internal error, printed with its traceback |
| 3 | nothing drifted, but at least one feed was `unstable` or `watch_error` |

Exit code 1 means drift and nothing else. A failure of one feed never ends the run, and an internal
error exits with 2, not with Python's default of 1, so a scheduled job cannot mistake a crash for
drift. The encoding of the output stream cannot change the exit code either: text output is escaped
for that encoding and the `--json` reports are ASCII (section 8), so a page whose text the stream
cannot encode, such as a Hebrew page on a cp1252 stream, is still reported in full.

## 8. Probing a URL

`lgrc watch --probe URL [--feed-type TYPE] [--selector CSS]` fetches the URL twice,
`--confirm-delay` seconds apart, and writes no file. For each fetch it prints the HTTP status, the
media type, the size of the response, the hash, and the length in bytes of the canonical form with
its first 200 characters; then it says whether the two hashes agree. The default feed type is
`html_hash`. It exits with 0 when both fetches succeed and agree, 3 otherwise, and 2 on a usage
error. Use it to choose a selector and to obtain the first `content_hash`. `--json` reports the
same facts: for each fetch `status`, `content_type`, `bytes`, `hash`, `canonical_length` and
`canonical_excerpt`, and at the top level the agreed `content_hash` with its `canonical_length` and
`canonical_excerpt`. The `--json` report of a watch run carries the same fields for every fetch. For
`pdf_sha256` the canonical form is the file itself, so there is no excerpt.

Read the excerpt before recording a baseline. Two agreeing hashes show that the page is stable,
not that it holds the legal text: a cookie wall, a bot check or an error page served with HTTP 200
is just as stable. If the excerpt is not the text you mean to watch, choose a selector or another
URL. `--accept` prints the excerpt of each hash it records; read it again before committing.

The excerpt is printed as a JSON string. In every line of the text report, of the probe output and
of the messages about configuration problems and failed writes, characters that could act on a
terminal or reorder the line (C0 and C1 controls, DEL, and the bidirectional embedding, override and
isolate controls) appear as `\uXXXX` escapes. So do characters that the encoding of the output
stream cannot represent, such as Hebrew letters on a cp1252 stream; a character above U+FFFF
becomes a pair of escapes. The printed excerpt therefore still decodes, as JSON, to the exact text.
A problem message that spans lines, such as a YAML parser error, keeps its line breaks. The `--json`
reports are ASCII: every non-ASCII character in them is a `\uXXXX` escape, and they hold the exact
text.

## 9. Test vectors

`tests/test_watch.py` checks these vectors. The hashes were also computed independently from the
canonical strings with `shasum -a 256`.

### Vector 1: `html_hash`, no selector

Media type `text/html; charset=utf-8`. Body (UTF-8, newlines as shown):

```html
<!DOCTYPE html>
<html><head><title>Data Act</title><style>p { color: red }</style><script>var note = "<p>not text</p>";</script></head>
<body><p>Article&nbsp;5</p>
<p>Cafe&#x301;   rules<!-- reviewer note --></p><noscript>Enable JavaScript</noscript><template><p>hidden</p></template></body></html>
```

Canonical text: `Data Act Article 5 Café rules` (the `é` is the single code point U+00E9 after NFC).

Hash: `sha256:4c47a074680794c3d897107800ec0f6948ce5302a1fc745f6a8e603080a0103c`

### Vector 2: `html_hash` with selector `#law`

Media type `text/html; charset=utf-8`. Body:

```html
<html><body><nav>Menu</nav><div id="law"><h1>Art. 5</h1><p>Personal data shall be processed lawfully.</p></div><footer>Page generated 2026-12-18 10:00</footer></body></html>
```

Canonical text: `Art. 5 Personal data shall be processed lawfully.`

Hash: `sha256:8f53f822cf2dba502e956386ac3d4adbee6d8b70ebc0ba82fc1359d575823288`

### Vector 3: `rss`

Body:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Amendments</title><lastBuildDate>Fri, 18 Dec 2026 06:00:00 GMT</lastBuildDate>
<item><guid>urn:amendment:2</guid><pubDate>Tue, 02 Jun 2026 00:00:00 GMT</pubDate></item>
<item><link>https://example.org/amendment/1</link><pubDate>Mon, 05 Jan 2026 00:00:00 GMT</pubDate></item>
</channel></rss>
```

Canonical text (two lines joined by U+000A):

```text
https://example.org/amendment/1|Mon, 05 Jan 2026 00:00:00 GMT
urn:amendment:2|Tue, 02 Jun 2026 00:00:00 GMT
```

Hash: `sha256:8a01a2800a8bfab9de6b7a328930ab1f93a1cfb5b88dfae48c854e64ea601d88`

### Vector 4: `api`

Media type `application/json`. Body (UTF-8; the value of `a` is U+00E9):

```json
{"b": [1, 2.5], "a": "é"}
```

Canonical text: `{"a":"\u00e9","b":[1,2.5]}`

Hash: `sha256:1d5aa48ef9cd2b6be14efd77e6aa32fc7767713b66a7abf3c772a7863e7c199a`

### Vector 5: `pdf_sha256`

Body: the 23 bytes `%PDF-1.7`, LF, `% test vector`, LF. The canonical bytes are the same 23 bytes.

Hash: `sha256:b1f48a19d6f97cd463b545695a7443edaecc5c6638693b4b3281b842f73e8d92`

### Vector 6: `api`, XML

Media type `application/xml`. Body (UTF-8, newlines as shown):

```xml
<?xml version="1.0" encoding="UTF-8"?>
<Legislation xmlns="http://www.legislation.gov.uk/namespaces/legislation"><Title>Principles<CommentaryRef Ref="c1"/> of processing</Title>
<P1 id="article-5"><Pnumber>5</Pnumber><Text><![CDATA[Personal data shall be processed <lawfully>.]]></Text></P1><!-- editorial note --></Legislation>
```

Canonical text: `Principles of processing 5 Personal data shall be processed <lawfully>.`
The attributes and the comment are dropped, the text inside CDATA is kept as text, and the empty
`CommentaryRef` element leaves no trace.

Hash: `sha256:786ac07e3cf25a4f143eeb13fe9c02c52543f1452301a99ba29fcd700e8f282c`

## 10. Choosing a feed

- Prefer a machine-readable endpoint (`api`, `eli_atom`, `rss`) when the publisher offers one. It
  changes only when its data changes and is less often behind bot protection.
- For an HTML page, set a selector on the element that holds the legal text. Exclude navigation,
  banners and anything with a date or time of generation, or the page will drift every day.
- Use `pdf_sha256` only for a static file. A PDF that is regenerated on each request, with a new
  creation date or document ID, changes hash every time.
- An XML endpoint that keeps its data in attributes does not suit `api`: attribute values are not
  part of the canonical form (4.6).
- Probe a new feed with `--probe` before recording its baseline: check that both hashes agree, and
  read the excerpt to confirm that it is the text you mean to watch. Section 11 gives the steps.

On 2026-12-18 the sources in `library/sources` behaved as follows:

| Publisher | Result | Suitable feed |
|---|---|---|
| EUR-Lex (`eur-lex.europa.eu`) | HTTP 202 with `x-amzn-waf-action: challenge`: refused | `api` on the Publications Office SPARQL endpoint (`https://publications.europa.eu/webapi/rdf/sparql`), for example a query listing the consolidated versions of the act |
| Knesset (`main.knesset.gov.il`) | HTTP 247 JavaScript challenge: refused | `api` on the Knesset OData service, `https://knesset.gov.il/Odata/ParliamentInfo.svc/KNS_IsraelLaw(ID)?$select=IsraelLawID,Name,LatestPublicationDate,LawValidityDesc&$format=json` |
| gov.il (`www.gov.il`, BlobFolder PDF) | HTTP 200, stable | `pdf_sha256` |
| legislation.gov.uk | HTTP 200, stable | `html_hash` with `#statusWarning, #viewLegContents`; `eli_atom` on `/changes/affected/<type>/<year>/<number>/data.feed`; `api` on `data.xml` |
| NIST (`www.nist.gov`) | HTTP 200, stable | `html_hash` with `#block-nist-www-content` |
| OFAC (`ofac.treasury.gov`) | HTTP 200, stable | `html_hash` with `#block-ofac-content` |

## 11. Recording a baseline

A baseline is the `content_hash` of a feed, recorded after a person has read the text it stands
for.

1. In the source record, set `watch_feed.feed_type`, `watch_feed.url` and, for an HTML page,
   `watch_feed.selector`. For a new feed, leave out `content_hash`.
2. Run `lgrc watch --probe URL [--feed-type TYPE] [--selector CSS]` and read the canonical text it
   prints. If the two fetches disagree, or the text is not the text you mean to watch, change the
   selector or the URL and probe again (section 10).
3. Run `lgrc watch --source ID --accept`. It records the confirmed hash, today's date in
   `last_checked` and `watch_status: ok`, and prints the canonical text again. Read it again: the
   page may have changed since the probe.
4. Run `lgrc build --reference-date YYYY-MM-DD` with the date you verified the text, then commit
   the source record and `dist/lgrc-graph.json` through a pull request.

After a confirmed drift, re-verify the anchors of the source against the official text (section 6),
then record the new baseline with steps 3 and 4.

`--update` records `watch_status` (`ok`, `drift` or `watch_error`) and, after an `ok` check,
`last_checked`, but it never moves `content_hash`. Only `--accept` does, and only for the sources
named with `--source`. A scheduled job that runs `lgrc watch --update` should open a pull request
with the files it changed, never push to `main`, so that a person reviews every recorded drift.

## 12. Limits and reproducibility

- The HTML rule depends on Python's `html.parser`, which does not tokenize all markup the same way
  in every Python release. For example, Python 3.12.14 reads everything inside `title` as text,
  while Python 3.9.6 parses tags there. Pages that follow the HTML parsing rules give the same hash;
  pages that rely on such edge cases may not. Run scheduled watches on one Python version. The XML
  rule of 4.6 uses expat and does not depend on `html.parser`.
- Attribute values are not part of the HTML or the XML text rule. A change that only touches an
  attribute, such as a status flag kept in one, does not move the hash.
- NFC follows the Unicode version of the interpreter. Unicode versions differ only for newly
  assigned characters.
- The registrable-domain rule of 3.4 is an approximation. It is broader than the Public Suffix List
  for private suffixes such as `github.io`, and treats an unlisted country registry as a two-label
  domain.
- Proxies are not supported, and compressed responses are refused rather than decoded.
- `--timeout` bounds every read of a response, but not name resolution. Each connection attempt,
  the TLS handshake and the sending of the request may take up to the time left when the request
  started (3.5).
- A body that ends only when the connection closes cannot be checked for truncation (3.5).
- Two fetches a few seconds apart show that a page is stable over seconds, not over days. Text that
  changes daily inside the selected element produces a drift every day.
- The recorded `watch_status` holds one state per source. While a drift is on record, later checks
  that fail leave it at `drift`; the output of `lgrc watch` and its `--json` report give the
  outcome of the latest check.
