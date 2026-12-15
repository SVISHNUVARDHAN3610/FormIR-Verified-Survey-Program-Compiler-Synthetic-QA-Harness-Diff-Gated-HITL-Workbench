"""Request a source-anchored FormIR draft."""

from ..models import CompileResponse, SpecAST
from ..prompts import compiler_prompt
from ..providers import GenerationProvider
from ..skills_loader import Skill


def compile_candidate(spec: SpecAST, provider: GenerationProvider, skills: tuple[Skill, ...]) -> CompileResponse:
    return provider.generate(
        "compile", system=compiler_prompt(skills), response_model=CompileResponse,
        payload={"spec_ast": spec.model_dump(mode="json")},
    )
