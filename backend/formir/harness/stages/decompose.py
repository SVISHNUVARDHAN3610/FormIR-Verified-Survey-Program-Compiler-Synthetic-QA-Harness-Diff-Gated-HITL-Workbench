"""Build source anchors without trusting model-generated coordinates."""

import re

from formir.dsl.parser import SourceLocations

from ..gates import attach_ambiguities
from ..models import SpecAST, SpecDraft, SpecNode
from ..prompts import DECOMPOSE
from ..providers import GenerationProvider


def decompose(source: str, provider: GenerationProvider) -> SpecAST:
    draft = provider.generate("decompose", system=DECOMPOSE, payload={"source": source}, response_model=SpecDraft)
    locations = SourceLocations(source)
    nodes = []
    for item in draft.nodes:
        start = item.start_offset
        if start is None:
            matches = list(re.finditer(f"(?={re.escape(item.verbatim)})", source))
            if len(matches) == 1:
                start = matches[0].start()
        span = locations.range(start, start + len(item.verbatim)) if start is not None else None
        nodes.append(SpecNode(
            id=item.id, kind=item.kind, verbatim=item.verbatim, span=span,
            question_id=item.question_id, intent=item.intent,
        ))
    spec = SpecAST(nodes=tuple(nodes))
    return spec.model_copy(update={"ambiguities": attach_ambiguities(spec, draft.ambiguities)})
