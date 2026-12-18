# Contributing to Open LGRC

Thank you for helping. The most useful contributions, in order:

1. **Report a legal inaccuracy** with a link to the official text. Use the *Legal inaccuracy or outdated source* issue form.
2. **Add or update a source**: an official legal text, with article-level anchors.
3. **Add a principle**: an obligation, prohibition, permission or right, grounded in sources, with controls and a golden eval.
4. **Add a golden eval**: a realistic scenario with the exact outcome you expect.
5. **Improve the engine, schemas or tooling.**

Read the [disclaimer](DISCLAIMER.md) and the [governance](GOVERNANCE.md) rules on review and AI assistance before contributing content.

## Set up

```bash
git clone https://github.com/open-lgrc/open-lgrc.git
cd open-lgrc
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
python -m pytest -q        # red-team guards, engine, schemas, CLI
lgrc validate              # validate the knowledge base and run the golden evals
```

## Add content

```bash
lgrc new source    --id il.data-security-regs.2017 --jurisdiction IL --type regulation --maintainer @your-handle
lgrc new principle --id priv.il-breach-notification  --jurisdiction IL --maintainer @your-handle
lgrc new eval      --id eval.il-breach-notification  --jurisdiction IL
```

Scaffolds are full of `TODO` markers, and the compiler rejects any library file that still contains one. Replace every marker, then:

```bash
lgrc validate
lgrc build --reference-date YYYY-MM-DD   # the date you verified the content
git add library/ evals/ dist/lgrc-graph.json
git commit -s -m "content: add Israeli breach notification principle"
```

`dist/lgrc-graph.json` is committed on purpose. CI fails if it does not match the YAML sources byte for byte.

## Content rules

- **Cite the official text.** Every source links to the official publication (official journal, legislature, regulator or court). Every principle cites the exact provisions through `anchor_ids`.
- **Summarize; do not copy.** Write short, faithful summaries. Never paste the text of copyrighted standards (for example ISO or IEC); refer to them by identifier and clause number only.
- **Authoritative language.** Mark which language versions are legally authoritative. Flag unofficial translations with `is_authoritative: false`.
- **Thresholds come from the text.** A numeric threshold (headcount, turnover, users, percentage) must appear in a cited provision.
- **Non-waivable means statutory.** Use `waivable: false` only for controls that the law itself requires. Organizations cannot waive those through their overlays.
- **Be honest about review.** Set `verification.method` and `review.method` to what actually happened. Disclose AI assistance with `provenance.ai_assisted: true`.
- **Write plainly.** State who must do what, and when. Use "must" for obligations and "must not" for prohibitions. Do not phrase content as advice to a reader.
- **Use the vocabularies.** Jurisdictions are ISO 3166 codes (quoted in YAML, so `"NO"` stays Norway), and triggers and metrics come from `taxonomy/`. Propose new vocabulary in the same pull request.

## Change the specification

Open a *Specification change* issue first. See [GOVERNANCE.md](GOVERNANCE.md#decisions) for the comment period and versioning rules.

## Developer Certificate of Origin

Contributions are accepted under the [Developer Certificate of Origin 1.1](https://developercertificate.org/). Sign off every commit:

```bash
git commit -s -m "your message"
```

The sign-off certifies that you wrote the contribution or otherwise have the right to submit it under the license of the files you change.

## AI assistance

You may use AI tools. You stay accountable for what you submit:

- Sign off the commit yourself, and name the tool in a commit trailer, for example `Assisted-by: <tool and model>`.
- Check that the tool's terms let you contribute its output under this project's licenses.
- Do not submit text the tool reproduced from third-party works.
- Check every legal statement by hand against the authentic text before you set `verification.method` or `review.method` to anything other than `ai_assisted_draft`.

AI agents that work in the repository read [AGENTS.md](AGENTS.md), which repeats these rules for them.

## Third-party material

- Legislation, regulations and judgments can be cited and summarized. Link to the official text instead of copying it.
- Do not paste text from ISO or IEC standards, the Secure Controls Framework, CC BY-SA lists such as the OWASP Top 10, or AGPL-licensed libraries such as CISO Assistant's. Refer to them by identifier only.
- Regulator guidance can carry its own copyright. Summarize it and link to it.
- Never submit confidential or privileged information, including client matters. Examples must be synthetic.

See [landscape.md](docs/landscape.md#licensing-boundaries) for the reasons.

## License

Your contribution is licensed under the license of the path it changes, as recorded in [REUSE.toml](REUSE.toml) and explained in [ADR 6](docs/adr/0006-separate-licenses-for-code-and-content.md):

| Paths | License |
|---|---|
| `library/principles/`, `library/conflicts/`, `evals/`, `dist/` | [CC BY 4.0](LICENSES/CC-BY-4.0.txt) |
| `library/sources/`, `taxonomy/`, `examples/` | [CC0 1.0](LICENSES/CC0-1.0.txt) |
| Everything else: code, schemas, tests, documentation | [Apache License 2.0](LICENSE) |
