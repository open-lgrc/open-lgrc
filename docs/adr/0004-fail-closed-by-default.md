# 4. Fail closed by default

- Status: accepted
- Date: 2026-12-18

## Context

In compliance, a false "nothing applies" is worse than a false alarm. Silent skips (a file not loaded, an unknown term ignored, a missing number treated as zero) are the typical way such errors enter a system.

## Decision

When the compiler or the engine cannot establish something, it reports it instead of assuming. In particular:

- schema-invalid, empty, unparsable or duplicate-key YAML is an error;
- content files with an unexpected extension, and unfinished `TODO` scaffolds, are errors;
- unknown triggers, metrics or ids are errors, with suggestions;
- a missing threshold metric makes a principle *unknown*, not inapplicable;
- a principle whose required nexus (establishment, customer markets, compute regions) cannot be established because the context omits that nexus data is *undetermined*, not inapplicable (the design package dropped it silently; corrected in 0.1);
- an active conflict with no matching resolution path requires escalation;
- exceptions cannot waive statutory floors, and an exception approved for an older version of a principle is void;
- policy-hook rules are statically scanned and may not use network or host builtins.

## Consequences

Contributors meet strict validation early. Each guard has a red-team test in `tests/test_adversarial.py`, so weakening one fails CI.
