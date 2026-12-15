# Skip logic and screeners

Version 1.0

Identify every question heading and explicit termination or visibility instruction. Copy the controlling question ID, option code, and condition from the source. Keep termination in source order and before any downstream question or quota it controls.

- Express visibility with `show_if` and an immediate stop with `terminate_if`.
- Keep polarity literal. "Ask only adults" and "stop interviewing adults" affect different cohorts.
- Use `answered(Q1)` when skipped answers need an explicit presence check. A skipped response has no code.
- If two instructions give different precedence or split the population differently, keep both verbatim and raise an ambiguity. Ask for the decision the operator must make.
- When lint reports `E02_UNDEF_REF` or `E04_UNREACHABLE_NODE`, inspect the original code list and the upstream termination conditions before proposing a localized correction.

For example, if `Q1` contains `1 "Under 18"` and `2 "Adult"` and the specification screens out minors, emit `terminate_if Q1 == 1`. A later `show_if Q1 == 1` is then unreachable. If the source explicitly labels that question adult-only, replace its guard with `show_if Q1 == 2`. If the source gives both policies, route the conflict to human review.
