"""Recompute quantitative claims and render evidence-backed findings."""

from decimal import Decimal, ROUND_HALF_UP

from formir.vm.models import CrossTab, CrossTabCell

from .models import Finding, FindingClaim, SynthesisResponse
from .providers import Payload


class NumericGroundingError(ValueError):
    """A proposed finding cannot be verified against its claimed cells."""


def _percentage(count: int, base: int) -> Decimal:
    if base == 0:
        raise NumericGroundingError("A percentage claim uses a zero base")
    return Decimal(count) * 100 / Decimal(base)


def _value(claim: FindingClaim, first: CrossTabCell, second: CrossTabCell | None) -> Decimal:
    if claim.metric in {"count", "base", "count_difference"} and claim.decimals != 0:
        raise NumericGroundingError("Count and base claims require integer precision")
    is_difference = claim.metric in {"count_difference", "percentage_point_difference"}
    if is_difference != (second is not None):
        raise NumericGroundingError("The finding supplies the wrong number of cells for its metric")
    if second is not None:
        if (
            first.cell_id == second.cell_id or first.question_id != second.question_id
            or first.grid_row != second.grid_row
            or (first.cut_id != second.cut_id and first.option_code != second.option_code)
        ):
            raise NumericGroundingError("The finding compares different question or response bases")
    if claim.metric == "count":
        actual = Decimal(first.count)
    elif claim.metric == "base":
        actual = Decimal(first.base)
    elif claim.metric == "percentage":
        actual = _percentage(first.count, first.base)
    elif claim.metric == "count_difference":
        actual = Decimal(first.count - second.count)
    else:
        actual = _percentage(first.count, first.base) - _percentage(second.count, second.base)
    return actual.quantize(Decimal(1).scaleb(-claim.decimals), rounding=ROUND_HALF_UP)


def _describe(cell: CrossTabCell) -> str:
    row = f", row {cell.grid_row}" if cell.grid_row is not None else ""
    return f"{cell.question_id}, cut {cell.cut_id}, response {cell.option_code}{row}"


def verify_findings(response: SynthesisResponse, crosstab: CrossTab) -> tuple[Finding, ...]:
    cells = {cell.cell_id: cell for cell in crosstab.cells}
    if not response.findings and any(cell.base > 0 for cell in cells.values()):
        raise NumericGroundingError("The findings omitted all available cross-tab evidence")
    verified = []
    used = set()
    for claim in response.findings:
        first = cells.get(claim.cell_id)
        second = cells.get(claim.comparison_cell_id) if claim.comparison_cell_id is not None else None
        if first is None or claim.comparison_cell_id is not None and second is None:
            raise NumericGroundingError("A finding cites an unknown cell")
        metric_key = (claim.metric, claim.cell_id, claim.comparison_cell_id)
        if metric_key in used:
            raise NumericGroundingError("A finding repeats a previously reported metric")
        used.add(metric_key)
        actual = _value(claim, first, second)
        if actual != Decimal(str(claim.value)):
            raise NumericGroundingError("A claimed number does not match the verified cross-tab")

        description = _describe(first)
        if second is not None:
            unit = "percentage points" if claim.metric == "percentage_point_difference" else "responses"
            text = f"{description} minus {_describe(second)} was {actual:+f} {unit} in the synthetic sample."
        elif claim.metric == "percentage":
            text = f"{description} accounted for {actual:f}% of its synthetic base ({first.count}/{first.base})."
        elif claim.metric == "base":
            text = f"{description} had a synthetic base of {actual:f}."
        else:
            text = f"{description} had {actual:f} synthetic responses."
        ids = (first.cell_id,) if second is None else (first.cell_id, second.cell_id)
        verified.append(Finding(text=text, cell_ids=ids, claim=claim))
    return tuple(verified)


def build_offline_findings(payload: Payload) -> dict[str, object]:
    """Choose a real synthetic table cell in demos and deterministic fixtures."""
    positives = [cell for cell in payload["cells"] if cell["base"] > 0]
    if not positives:
        return {"findings": []}
    cell = max(positives, key=lambda row: (row["count"], row["base"], row["cell_id"]))
    value = _percentage(cell["count"], cell["base"]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    return {"findings": [{
        "metric": "percentage", "cell_id": cell["cell_id"], "value": float(value), "decimals": 2,
    }]}
