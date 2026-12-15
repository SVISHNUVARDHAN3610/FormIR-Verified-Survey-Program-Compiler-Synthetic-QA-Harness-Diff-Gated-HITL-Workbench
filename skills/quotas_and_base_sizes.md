# Quotas and reporting bases

Version 1.0

- Express each enforceable quota with its distinct name, eligibility predicate, explicit positive target, and `on_full terminate`.
- Eligibility must be satisfiable at the quota's declaration point. Compare the predicate with answer domains and earlier screeners. `E08_QUOTA_UNSAT` means Z3 found no legal path into the quota cohort. A satisfiable cohort can still be sparse in a finite sample.
- Do not silently change a target or override an upstream stop to fill a quota. Raise the conflict with both source spans and the competing readings.
- Synthetic quota occupancy counts completed respondents. Excluded attempts remain in the flow audit. A filled quota stops later matching respondents even though nonmatching respondents can continue.
- A crosstab base contains completed respondents eligible for the question and cut. Loop bases count observed iterations, including a single respondent in each applicable iteration. A multi-select question can contribute to multiple option cells.
- For `E10_BASE_DRIFT`, follow the cut through prior skips, termination, and quota eligibility. Flag the unsupported cut before reporting percentages.

For example, `quota Adults { match Q1 == 2 target 80 on_full terminate }` caps completed respondents in code 2. It has no feasible matches if an earlier `terminate_if Q1 == 2` stops all those respondents. Preserve and escalate the conflict if the source mandates both rules.
