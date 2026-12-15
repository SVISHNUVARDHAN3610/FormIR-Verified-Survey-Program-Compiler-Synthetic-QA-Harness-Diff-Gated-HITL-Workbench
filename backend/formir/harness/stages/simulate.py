"""Project deterministic VM output onto the run's aggregate evidence."""

from collections import Counter

from formir.vm.models import SimulationResult

from ..models import SimulationSummary


def summarize(sample: SimulationResult) -> SimulationSummary:
    return SimulationSummary(
        config=sample.config, quotas=sample.quotas, coverage=sample.coverage,
        conservation=sample.conservation, crosstab=sample.crosstab,
        outcomes=dict(Counter(record.status for record in sample.records)),
    )
