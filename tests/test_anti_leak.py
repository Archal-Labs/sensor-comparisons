"""Automated repository-wide leak-hygiene, allowlist, and documentation link gate."""

from __future__ import annotations

import json
import re
import subprocess
import unittest
from pathlib import Path
from typing import Dict, List, Set

from sensor_comparisons.schema import (
    DIFF_HEADER_RE,
    EMAIL_RE,
    FORBIDDEN_KEYS,
    LOCAL_HOME_PATH_RE,
)

REPO_ROOT = Path(__file__).resolve().parent.parent

ALLOWED_DATASETS: Set[str] = {
    "coderabbit",
    "cubic",
    "cursor-bugbot",
    "devin-review",
    "github-copilot",
    "greptile",
    "openai-codex",
    "qodo",
}
ALLOWED_RESULT_STEMS: Set[str] = ALLOWED_DATASETS | {"blended-240"}

REQUIRED_ROOT_FILES: Set[str] = {
    "LICENSE",
    "DATA_LICENSE",
    "NOTICE.md",
    "SECURITY.md",
    "METHODOLOGY.md",
    "README.md",
    "pyproject.toml",
    ".gitignore",
    ".github/workflows/verify.yml",
}

IGNORED_DIRS: Set[str] = {
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "hydrated",
    "repos",
    "cache",
    "build",
    "dist",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
}
IGNORED_FILENAMES: Set[str] = {".DS_Store", "Thumbs.db", "uv.lock"}

SECRET_RE = re.compile(
    r"(?:"
    + r"gh"
    + r"[pousr]_[A-Za-z0-9]{20,}|"
    + r"github_"
    + r"pat_[A-Za-z0-9_]{20,}|"
    + r"sk-"
    + r"[A-Za-z0-9_-]{20,}|"
    + r"AK"
    + r"IA[0-9A-Z]{16}|"
    + r"AI"
    + r"za[0-9A-Za-z_-]{35}|"
    + r"-----BEGIN (?:RSA |EC |OPENSSH )?"
    + r"PRIVATE KEY-----"
    + r")"
)

MD_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")

ALLOWED_EMAILS_BY_RELPATH: Dict[str, Set[str]] = {
    "SECURITY.md": {"security" + "@" + "sensor.dev"},
}


def scan_text_for_leaks(text: str, relpath: str) -> List[str]:
    """Return a list of generic leak/hygiene violations detected in a text file."""
    violations: List[str] = []

    if LOCAL_HOME_PATH_RE.search(text):
        violations.append(f"{relpath}: local filesystem home path detected")
    if SECRET_RE.search(text):
        violations.append(f"{relpath}: potential secret or credential token detected")
    if DIFF_HEADER_RE.search(text):
        violations.append(f"{relpath}: raw unified diff header or hunk detected")

    allowed_emails = ALLOWED_EMAILS_BY_RELPATH.get(relpath, set())
    for email in sorted(set(EMAIL_RE.findall(text))):
        if email not in allowed_emails:
            violations.append(f"{relpath}: disallowed email address {email!r}")

    return violations


def _iter_repo_files(root: Path) -> List[Path]:
    """Enumerate repository files via git ls-files when available, else fallback ignoring runtime dirs."""
    if (root / ".git").exists():
        try:
            out = subprocess.check_output(
                ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                stderr=subprocess.DEVNULL,
            )
            paths = []
            for raw in out.split(b"\x00"):
                if not raw:
                    continue
                p = root / raw.decode("utf-8")
                if p.is_file():
                    paths.append(p)
            return sorted(paths)
        except (FileNotFoundError, subprocess.CalledProcessError):
            pass

    files: List[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(root).parts
        if any(part in IGNORED_DIRS or part.endswith(".egg-info") for part in rel_parts[:-1]):
            continue
        if path.name in IGNORED_FILENAMES or path.suffix in (".pyc", ".pyo"):
            continue
        files.append(path)
    return files


class TestAntiLeakGate(unittest.TestCase):
    def test_dataset_file_allowlist(self) -> None:
        self.assertEqual(
            {p.stem for p in (REPO_ROOT / "manifests").glob("*.json")},
            ALLOWED_DATASETS,
        )
        self.assertEqual(
            {p.stem for p in (REPO_ROOT / "labels").glob("*.json")},
            ALLOWED_DATASETS,
        )
        self.assertEqual(
            {p.stem for p in (REPO_ROOT / "results").glob("*.json")},
            ALLOWED_RESULT_STEMS,
        )

    def test_required_files_and_relative_markdown_links(self) -> None:
        repo_resolved = REPO_ROOT.resolve()
        for rel in sorted(REQUIRED_ROOT_FILES):
            self.assertTrue((REPO_ROOT / rel).is_file(), f"Missing required repository file: {rel}")

        broken: List[str] = []
        for md_path in sorted(REPO_ROOT.glob("*.md")):
            text = md_path.read_text(encoding="utf-8")
            for target in MD_LINK_RE.findall(text):
                clean = target.strip().split()[0]
                if clean.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                rel_target = clean.split("#", 1)[0]
                if not rel_target:
                    continue
                resolved = (md_path.parent / rel_target).resolve()
                try:
                    resolved.relative_to(repo_resolved)
                except ValueError:
                    broken.append(f"{md_path.name}: link escapes repo root: {target!r}")
                    continue
                if not resolved.exists():
                    broken.append(f"{md_path.name}: broken relative link: {target!r}")
        self.assertEqual(broken, [], "Broken Markdown links:\n" + "\n".join(broken))

    def test_zero_leaks_across_entire_repository(self) -> None:
        all_violations: List[str] = []
        repo_files = _iter_repo_files(REPO_ROOT)
        self.assertGreater(len(repo_files), 10)

        for path in repo_files:
            relpath = path.relative_to(REPO_ROOT).as_posix()
            raw = path.read_bytes()
            self.assertFalse(b"\x00" in raw, f"Binary blob disallowed in repository: {relpath}")
            text = raw.decode("utf-8")
            all_violations.extend(scan_text_for_leaks(text, relpath))

        self.assertEqual(all_violations, [], "Anti-leak violations:\n" + "\n".join(all_violations))

    def test_zero_forbidden_keys_in_all_data_json_files(self) -> None:
        def _walk(obj: object, path: str) -> None:
            if isinstance(obj, dict):
                for k, v in obj.items():
                    self.assertNotIn(
                        k.lower(),
                        FORBIDDEN_KEYS,
                        f"Forbidden JSON key {k!r} at {path}",
                    )
                    _walk(v, f"{path}.{k}")
            elif isinstance(obj, list):
                for i, item in enumerate(obj):
                    _walk(item, f"{path}[{i}]")

        for folder in ("manifests", "labels", "results"):
            for jpath in sorted((REPO_ROOT / folder).glob("*.json")):
                data = json.loads(jpath.read_text(encoding="utf-8"))
                _walk(data, jpath.relative_to(REPO_ROOT).as_posix())

    def test_scanner_catches_synthetic_leaks(self) -> None:
        self.assertTrue(
            scan_text_for_leaks("path = /" + "Users" + "/someone/file.txt", "synthetic.txt")
        )
        self.assertTrue(
            scan_text_for_leaks("uri = file:///" + "Users" + "/someone/file.txt", "synthetic.txt")
        )
        self.assertTrue(
            scan_text_for_leaks("token = " + "gh" + "p_" + "A" * 36, "synthetic.txt")
        )
        self.assertTrue(
            scan_text_for_leaks("contact: " + "person" + "@" + "private.example", "synthetic.txt")
        )
        self.assertTrue(
            scan_text_for_leaks("diff " + "--git a/x b/x\n", "synthetic.txt")
        )
        self.assertTrue(
            scan_text_for_leaks('{"caveat": "' + "diff " + '--git a/x b/x"}', "synthetic.json")
        )
        self.assertTrue(
            scan_text_for_leaks("@" + "@ -1,3 +1,4 @" + "@\n", "synthetic.txt")
        )


if __name__ == "__main__":
    unittest.main()
