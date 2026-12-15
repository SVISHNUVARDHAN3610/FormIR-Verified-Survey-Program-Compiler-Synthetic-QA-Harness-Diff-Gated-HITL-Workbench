"""Load the project-owned survey rules and identify their exact content."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from formir.paths import project_root

SKILL_FILES = ("skip_logic.md", "piping_and_loops.md", "quotas_and_base_sizes.md")


@dataclass(frozen=True)
class Skill:
    filename: str
    text: str
    sha256: str


def load_skills(root: Path | None = None) -> tuple[Skill, ...]:
    root = project_root() / "skills" if root is None else root
    skills = []
    for name in SKILL_FILES:
        content = (root / name).read_bytes()
        skills.append(Skill(name, content.decode("utf-8"), sha256(content).hexdigest()))
    return tuple(skills)
