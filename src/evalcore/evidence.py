"""Host-side attempt inventory. No imports from the study or candidate."""

import hashlib
import json
import re
import stat
from pathlib import Path

from evalcore.config import sha256_file
from evalcore.schemas import RunManifest

TREES = ("capture", "deliverables", "workspace_final")


def regular_tree(root: Path) -> list[Path]:
    """Reject redirects and special files before host-side collection."""
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"Invalid evidence directory: {root.name}")
    files = []
    for path in root.rglob("*"):
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"Unsafe file: {path.relative_to(root)}")
        files.append(path)
    return files


def inventory(attempt: Path) -> dict[str, str]:
    return {
        str(path.relative_to(attempt)): sha256_file(path)
        for tree in TREES
        for path in regular_tree(attempt / tree)
    }


def fingerprint(manifest: RunManifest) -> str:
    # Timing of subsequent grading is not part of the original observation.
    data = manifest.model_dump(mode="json", exclude={"grader_seconds", "evidence_sha256"})
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def seal(attempt: Path, manifest: RunManifest) -> None:
    manifest.evidence_hashes = inventory(attempt)
    manifest.evidence_sha256 = fingerprint(manifest)


def verify(slot: Path, manifest: RunManifest) -> None:
    if (
        not re.fullmatch(r"[\w.-]+", manifest.attempt_id)
        or manifest.attempt_id in (".", "..")
        or slot.name != manifest.run_id
        or slot.is_symlink()
        or manifest.row.run_id != manifest.run_id
        or manifest.row.study_id != manifest.study_id
    ):
        raise ValueError("Invalid attempt identity")
    attempt = slot.resolve() / "attempts" / manifest.attempt_id
    if attempt.resolve() != attempt or any((slot / t).resolve() != attempt / t for t in TREES):
        raise ValueError("Attempt links changed")
    if (
        manifest.evidence_sha256 != fingerprint(manifest)
        or inventory(attempt) != manifest.evidence_hashes
    ):
        raise ValueError("Missing or changed evidence seal")
    session = attempt / "capture/session.jsonl"
    if manifest.status != "infra_error" and (not session.is_file() or not session.stat().st_size):
        raise ValueError("Missing session evidence")


def result_proof(slot: Path, name: str, data: bytes, manifest: RunManifest) -> str:
    parts = [str(manifest.evidence_sha256), hashlib.sha256(data).hexdigest()]
    if name == "judge":
        judge = json.loads(data)
        code = judge["blind_code"]
        blind = slot.parent.parent / "blind"
        mapping = blind / "blind-key.json"
        if (
            not re.fullmatch("[a-f0-9]{8}", code)
            or sha256_file(mapping) != (blind / "blind-key.sha256").read_text().strip()
            or json.loads(mapping.read_text())[manifest.run_id] != code
        ):
            raise ValueError("Invalid blind mapping")
        if judge["items"]:
            for n in (1, 2):
                for suffix in ("request.json", "response.json", "sha256"):
                    parts.append(sha256_file(blind / "jev_raw" / f"{code}.pass{n}.{suffix}"))
    if name == "scorecard":
        if json.loads(data).get("human_passed") is not None:
            folder = slot.parent.parent
            for rel in ("review/human-decisions.json", "blind/blind-key.json"):
                parts.append(sha256_file(folder / rel))
        for stage in ("grade", "trace", "judge"):
            if (slot / f"{stage}.json").exists():
                parts.append(sha256_file(slot / f"{stage}.json"))
    return " ".join(parts)


def save_result(slot: Path, name: str, content: str) -> None:
    """Bind derived results to the selected evidence, separately from the raw seal."""
    manifest = RunManifest.model_validate_json((slot / "manifest.json").read_bytes())
    path = slot / f"{name}.json"
    proof = slot / f"{name}.sha256"
    if path.is_symlink() or proof.is_symlink():
        raise ValueError("Unsafe evaluation target")
    from evalcore.scheduler.provider import atomic_write_json

    verify(slot, manifest)
    digest = result_proof(slot, name, content.encode(), manifest)
    atomic_write_json(path, content)
    atomic_write_json(proof, digest + "\n")


def load_result(slot: Path, name: str, manifest: RunManifest) -> bytes:
    path = slot / f"{name}.json"
    proof = slot / f"{name}.sha256"
    if path.is_symlink() or proof.is_symlink():
        raise ValueError("Unsafe evaluation target")
    data = path.read_bytes()
    expected = result_proof(slot, name, data, manifest)
    if proof.read_text(encoding="ascii").strip() != expected:
        raise ValueError(f"{name} does not match the selected attempt")
    return data
