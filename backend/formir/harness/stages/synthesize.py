"""Synthesize a bounded set of claims from verified aggregate cells."""

from formir.vm.models import CrossTab

from ..findings import build_offline_findings, verify_findings
from ..models import Finding, SynthesisResponse
from ..prompts import SYNTHESIZE
from ..providers import FixtureProvider, GenerationProvider


def synthesize(crosstab: CrossTab, provider: GenerationProvider | None) -> tuple[Finding, ...]:
    provider = provider if provider is not None else FixtureProvider({"synthesize": [build_offline_findings]})
    response = provider.generate(
        "synthesize", system=SYNTHESIZE, response_model=SynthesisResponse,
        payload={
            "mode": "synthetic_qa",
            "cells": [cell.model_dump(mode="json") for cell in crosstab.cells],
        },
    )
    return verify_findings(response, crosstab)
