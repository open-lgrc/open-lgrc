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

The sign-off certifies that you wrote the contribution or otherwise have the right to submit it under the project's license.

## License

By contributing, you agree that your contribution is licensed under the [Apache License 2.0](LICENSE).
