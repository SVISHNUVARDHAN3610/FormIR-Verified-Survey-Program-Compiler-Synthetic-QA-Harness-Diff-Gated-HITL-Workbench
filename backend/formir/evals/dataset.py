"""Read versioned golden specs and replay explicit offline fixtures."""

from __future__ import annotations

import json
import re
from hashlib import sha256
from pathlib import Path

import yaml

from formir.dsl.ast_models import Question
from formir.dsl.parser import ParseError, parse
from formir.harness.findings import build_offline_findings
from formir.harness.gates import MARKER, QUESTION_HEADING
from formir.harness.providers import Fixture, FixtureProvider
from formir.linter.symbols import walk

from .models import GoldenCase

BANNER = re.compile(r"^\s*(?:Reporting\s+)?Banner\b", re.IGNORECASE)
QUESTION = re.compile(r"\bQ[0-9]+\b")


def load_dataset(folder: Path, *, require_full: bool = True) -> tuple[tuple[GoldenCase, ...], str]:
    files = sorted(folder.rglob("*.yaml"))
    cases = []
    digest = sha256()
    for path in files:
        content = path.read_bytes()
        digest.update(path.relative_to(folder).as_posix().encode() + b"\0" + content + b"\0")
        cases.append(GoldenCase.model_validate_json(json.dumps(yaml.safe_load(content))))
    ids = {case.id for case in cases}
    if not cases or len(ids) != len(cases):
        raise ValueError("Golden dataset is empty or contains duplicate IDs")
    if require_full:
        expected = {f"T{tier}_{index:02}" for tier in range(1, 5) for index in range(1, 11)}
        if ids != expected:
            raise ValueError("Expected exactly 10 approved golden cases in each of tiers 1–4")
    return tuple(cases), digest.hexdigest()


def _nodes(source: str) -> list[dict]:
    nodes = []
    offset = 0
    for line in source.splitlines(keepends=True):
        verbatim = line.strip()
        start = offset + len(line) - len(line.lstrip())
        offset += len(line)
        if not verbatim:
            continue
        heading = QUESTION_HEADING.match(verbatim)
        markers = [item for item in MARKER.finditer(verbatim) if item[1]]
        if heading:
            nodes.append({
                "id": heading[1], "kind": "question", "verbatim": verbatim,
                "start_offset": start, "question_id": heading[1],
            })
        for marker in markers:
            nodes.append({
                "id": f"s{start}-{marker.start()}",
                "kind": marker[1].lower(), "verbatim": verbatim, "start_offset": start,
            })
        if not heading and not markers:
            kind = "banner" if BANNER.match(verbatim) else "note"
            if kind == "note" and QUESTION.search(verbatim):
                # This is a source continuation mentioning another question. It
                # belongs to the nearest preceding typed section of the fixture.
                if nodes and nodes[-1]["kind"] != "note":
                    prior = nodes[-1]
                    prior["verbatim"] = source[prior["start_offset"]:start + len(verbatim)]
                    continue
            nodes.append({
                "id": f"s{start}", "kind": kind, "verbatim": verbatim, "start_offset": start,
            })
    return nodes


def _anchors(candidate: str, spec_nodes: list[dict]) -> list[dict]:
    try:
        statements = [node for node, _ in walk(parse(candidate).statements)]
    except ParseError:
        return []
    result = []
    paired = set()
    for source in spec_nodes:
        kind = source["kind"]
        if kind == "question":
            node_id = source.get("question_id")
            found = next((node for node in statements if node.kind == kind and node.node_id == node_id), None)
        elif kind == "pipe":
            questions = [node for node in statements if isinstance(node, Question) and (node.pipes or node.options_from)]
            mentioned = QUESTION.findall(source["verbatim"])
            found = next((node for key in mentioned for node in questions if node.node_id == key), None)
            if found is None and len(questions) == 1:
                found = questions[0]
        else:
            found = next((node for node in statements if node.kind == kind and node.node_id not in paired), None)
        if found is not None:
            result.append({"node_id": found.node_id, "spec_node_id": source["id"]})
            if kind != "pipe":
                paired.add(found.node_id)
    return result


def fixture_provider(
    case: GoldenCase, *, repairs: tuple[Fixture, ...] = (), candidate_ir: str | None = None,
) -> FixtureProvider:
    nodes = _nodes(case.raw_spec)
    candidate = candidate_ir if candidate_ir is not None else case.reference_ir

    def compile_fixture(payload: dict) -> dict:
        return {
            "formir": candidate or None,
            "node_anchors": _anchors(candidate, payload["spec_ast"]["nodes"]),
        }

    ambiguities = []
    for ambiguity in case.expected.ambiguity_assertions:
        kind = ambiguity.marker.strip("[]").lower()
        candidates = [node for node in nodes if ambiguity.marker in node["verbatim"]]
        anchor = next((node for node in candidates if node["kind"] == kind), None)
        anchor = anchor or next((node for node in candidates if node["kind"] != "note"), None)
        if anchor is None:
            raise ValueError(f"{case.id} has an ambiguity assertion without a fixture source anchor")
        ambiguities.append({
            "node_id": anchor["id"], "message": ambiguity.message,
            "interpretations": ambiguity.interpretations,
        })
    return FixtureProvider({
        "decompose": [{"nodes": nodes, "ambiguities": ambiguities}],
        "compile": [compile_fixture],
        "repair": repairs,
        "synthesize": [build_offline_findings],
    })
