# Piping, masks, and loops

Version 1.0

- A question or option-mask reference needs an earlier definition on every execution route that uses it. Read `E03_FORWARD_PIPE` and `E05_PIPE_EMPTY_RISK` together when checking conditional sources.
- Confirm that the source will have a selection. A multi-select minimum of zero permits an empty selection even when the question was asked. Guard a required dependent response or pipe using a condition that guarantees a selected value.
- Use `options_from Q2.selected` when the question's answer domain is the actual selection. Keep codes and labels from that selection. Retain `@exclusive` semantics and avoid a choice minimum that cannot coexist with an exclusive response.
- Use a bounded loop such as `loop b over top(2, Q2.selected) { ... }`. When the source specifies a bound on a direct iteration, `max_iter` is also available. Escalate missing bounds for a multi-select loop under `E07_UNBOUNDED_LOOP`.
- The loop item exists only in its body. Refer to `${b.label}` for display or `b.code` in a predicate within the loop. `E06_LOOP_SCOPE_LEAK` means a reference escaped its lexical scope.

For example, after asking which brands a respondent uses, "rate up to the first two brands used" maps to `loop b over top(2, Q2.selected) { q Q3 numeric(1..5) "Rate ${b.label}" }`. Apply a source-backed guard to exclude an exclusive none response from the loop when instructed.
