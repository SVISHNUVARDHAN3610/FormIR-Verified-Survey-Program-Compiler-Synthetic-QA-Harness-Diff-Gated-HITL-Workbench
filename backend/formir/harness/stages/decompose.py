"""Build source anchors without trusting model-generated coordinates."""

import re

from formir.dsl.parser import SourceLocations

from ..gates import attach_ambiguities
from ..models import SpecAST, SpecDraft, SpecNode
from ..prompts import DECOMPOSE
from ..providers import GenerationProvider


def decompose(source: str, provider: GenerationProvider) -> SpecAST:
    source = source.replace("\r\n", "\n")
    draft = provider.generate("decompose", system=DECOMPOSE, payload={"source": source}, response_model=SpecDraft)
    locations = SourceLocations(source)
    nodes = []
    for item in draft.nodes:
        verbatim = item.verbatim.replace("\r\n", "\n")
        hint = item.start_offset
        start: int | None = None
        if verbatim:
            if hint is not None and 0 <= hint and source[hint : hint + len(verbatim)] == verbatim:
                start = hint
            else:
                matches = [match.start() for match in re.finditer(f"(?={re.escape(verbatim)})", source)]
                if len(matches) == 1:
                    start = matches[0]
                elif len(matches) > 1 and hint is not None:
                    start = min(matches, key=lambda pos: (abs(pos - hint), pos))
        span = locations.range(start, start + len(verbatim)) if start is not None else None
        nodes.append(SpecNode(
            id=item.id, kind=item.kind, verbatim=verbatim, span=span,
            question_id=item.question_id, intent=item.intent,
        ))
    spec = SpecAST(nodes=tuple(nodes))
    return spec.model_copy(update={"ambiguities": attach_ambiguities(spec, draft.ambiguities)})
