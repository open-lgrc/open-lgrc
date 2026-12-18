# Official OSCAL catalog schema

`oscal_catalog_schema.json` is the official OSCAL catalog JSON schema published by NIST, copied
byte for byte. `tests/test_export_oscal.py` validates the output of `lgrc export oscal-catalog`
against it.

| | |
|---|---|
| Release | OSCAL v1.2.3, published 2026-08-07: https://github.com/usnistgov/OSCAL/releases/tag/v1.2.3 |
| Source URL | https://github.com/usnistgov/OSCAL/releases/download/v1.2.3/oscal_catalog_schema.json |
| Retrieved | 2026-12-18 |
| Size | 55199 bytes |
| SHA-256 | `ab95836e9e8dfeb6fde80007f6cc76fa3192f595d427c751a3f3923c3f474fc2` |
| Changes | None. The SHA-256 equals the digest GitHub publishes for the release asset. |

The schema is JSON Schema draft-07 and uses Unicode property escapes such as `\p{L}`, which
Python's `re` module cannot compile. The test module therefore validates with a `pattern`
keyword built on the `regex` package; its docstring explains the details.

## License

The OSCAL project states that its work is in the public domain in the United States, because works
of NIST employees are not subject to copyright protection there (17 U.S.C. 105), and that it is
also dedicated to the public domain worldwide under CC0 1.0 Universal. NIST provides it "as is",
without warranty, and asks users to acknowledge NIST as the source. This schema was created by the
National Institute of Standards and Technology. Full terms:
https://github.com/usnistgov/OSCAL/blob/v1.2.3/LICENSE.md

## Updating to a newer OSCAL release

1. Download `oscal_catalog_schema.json` from the release assets and check that its SHA-256 equals
   the digest GitHub shows for the asset.
2. Replace the file here and update the table above.
3. Update `OSCAL_VERSION` in `src/open_lgrc/export/oscal.py` and `SCHEMA_SHA256` in
   `tests/test_export_oscal.py`.
4. Run `python -m pytest -q`. The export must validate against the new schema before the change
   is merged.
