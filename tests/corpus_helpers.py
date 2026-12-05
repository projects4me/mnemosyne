"""The frozen Gaia corpus (tests/corpus): its manifest check and expected-fact loaders, shared by the parser tests."""

import hashlib
import json
from pathlib import Path

from app.domain.conventions import Convention
from app.domain.facts import Fact
from app.serialisation.contract_json import convention_from_json, fact_from_json

CORPUS = Path(__file__).resolve().parent / "corpus"
SOURCES = CORPUS / "gaia"
EXPECTED = CORPUS / "expected"
MANIFEST = CORPUS / "MANIFEST.json"


def read_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def load_manifest() -> tuple[str, dict[str, str]]:
    """The Gaia commit the corpus was copied at, and the sha256 of each file by its path under tests/corpus/gaia."""
    data = read_json(MANIFEST)
    assert isinstance(data, dict)
    commit, files = data["commit"], data["files"]
    assert isinstance(commit, str) and isinstance(files, list)
    return commit, {entry["path"]: entry["sha256"] for entry in files}


def manifest_problems(sources: Path, hashes: dict[str, str]) -> list[str]:
    """What differs between the files under `sources` and the manifest: changed, missing and unlisted files."""
    problems = []
    for path, expected_hash in hashes.items():
        file = sources / path
        if not file.is_file():
            problems.append(f"missing: {path}")
        elif hashlib.sha256(file.read_bytes()).hexdigest() != expected_hash:
            problems.append(f"changed: {path}")
    on_disk = {p.relative_to(sources).as_posix() for p in sources.rglob("*") if p.is_file()}
    problems.extend(f"unlisted: {path}" for path in sorted(on_disk - hashes.keys()))
    return problems


def load_facts(path: Path) -> list[Fact]:
    data = read_json(path)
    assert isinstance(data, list)
    return [fact_from_json(item) for item in data]


def load_conventions(path: Path) -> list[Convention]:
    data = read_json(path)
    assert isinstance(data, list)
    return [convention_from_json(item) for item in data]
