"""100% offline temporary Git repository tests for sensor_comparisons.hydrate."""

from __future__ import annotations

import contextlib
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from typing import Iterator

from sensor_comparisons.hydrate import (
    HydrationVerificationError,
    _rmtree_force,
    compute_canonical_diff_and_trees,
    hydrate_pr,
    main as hydrate_main,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


@contextlib.contextmanager
def _temp_dir() -> Iterator[Path]:
    path = Path(tempfile.mkdtemp())
    try:
        yield path
    finally:
        _rmtree_force(path)


def _git(repo: Path, *args: str) -> str:
    env = dict(os.environ)
    env["LC_ALL"] = "C"
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_AUTHOR_NAME"] = "Synthetic Tester"
    env["GIT_AUTHOR_EMAIL"] = "tester" + "@" + "example.invalid"
    env["GIT_COMMITTER_NAME"] = "Synthetic Tester"
    env["GIT_COMMITTER_EMAIL"] = "tester" + "@" + "example.invalid"
    return subprocess.check_output(
        ["git", "-C", str(repo), *args], env=env, text=True
    ).strip()


class TestOfflineHydrate(unittest.TestCase):
    def _build_synthetic_upstream(self, root: Path, *, with_pr_ref_only: bool = False) -> dict:
        work = root / "upstream_work"
        bare = root / "upstream.git"
        work.mkdir()
        _git(work, "init", "--quiet", "-b", "main")
        (work / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        _git(work, "add", "calc.py")
        _git(work, "commit", "--quiet", "-m", "base")
        base_sha = _git(work, "rev-parse", "HEAD")

        (work / "calc.py").write_text(
            "def add(a, b):\n    return a + b\n\ndef mul(a, b):\n    return a * b\n",
            encoding="utf-8",
        )
        _git(work, "add", "calc.py")
        _git(work, "commit", "--quiet", "-m", "head")
        head_sha = _git(work, "rev-parse", "HEAD")

        if with_pr_ref_only:
            # Add a follow-up commit and expose the PR chain under refs/pull/7/head while resetting main.
            (work / "calc.py").write_text(
                "def add(a, b):\n    return a + b\n\ndef mul(a, b):\n    return a * b\n\n# followup\n",
                encoding="utf-8",
            )
            _git(work, "add", "calc.py")
            _git(work, "commit", "--quiet", "-m", "followup")
            followup_sha = _git(work, "rev-parse", "HEAD")
            _git(work, "update-ref", "refs/pull/7/head", followup_sha)
            _git(work, "reset", "--hard", base_sha)

        _git(work, "clone", "--bare", "--quiet", str(work), str(bare))
        if with_pr_ref_only:
            # Ensure bare repo contains refs/pull/7/head and disables uploadpack.allowAnySHA1InWant
            # so direct SHA fetch fails and refs/pull/7/head fallback must succeed.
            _git(work, "push", "--quiet", str(bare), "refs/pull/7/head:refs/pull/7/head")
            _git(bare, "config", "uploadpack.allowAnySHA1InWant", "false")
            _git(bare, "config", "uploadpack.allowReachableSHA1InWant", "false")

        base_tree, head_tree, diff_bytes, diff_sha = compute_canonical_diff_and_trees(
            bare, base_sha, head_sha
        )
        return {
            "bare_url": bare.as_uri(),
            "pr": {
                "pr_id": "synthetic_org_calc_7",
                "repo": "synthetic-org/calc",
                "pr_number": 7,
                "base_sha": base_sha,
                "head_sha": head_sha,
                "base_tree_sha": base_tree,
                "head_tree_sha": head_tree,
                "diff_sha256": diff_sha,
            },
            "diff_bytes": diff_bytes,
        }

    def test_offline_hydrate_verifies_trees_and_canonical_diff(self) -> None:
        with _temp_dir() as root:
            fixture = self._build_synthetic_upstream(root)
            out_dir = root / "hydrated"

            info = hydrate_pr(
                fixture["pr"],
                out_dir,
                remote_template=fixture["bare_url"],
                keep_bare_repo=True,
            )
            self.assertTrue(info["verified"])
            self.assertEqual(info["diff_sha256"], fixture["pr"]["diff_sha256"])
            self.assertEqual(Path(info["diff_path"]).read_bytes(), fixture["diff_bytes"])

            bare_dir = out_dir / fixture["pr"]["pr_id"] / "repo.git"
            expected_hooks = str((bare_dir / "empty-hooks").resolve())
            self.assertEqual(
                str(Path(_git(bare_dir, "config", "--get", "core.hooksPath")).resolve()),
                expected_hooks,
            )
            self.assertEqual(_git(bare_dir, "config", "--get", "protocol.allow"), "never")

    def test_offline_hydrate_pr_ref_fallback_recovers_pre_followup_commit(self) -> None:
        with _temp_dir() as root:
            fixture = self._build_synthetic_upstream(root, with_pr_ref_only=True)
            out_dir = root / "hydrated"

            info = hydrate_pr(fixture["pr"], out_dir, remote_template=fixture["bare_url"])
            self.assertTrue(info["verified"])
            self.assertEqual(info["diff_sha256"], fixture["pr"]["diff_sha256"])

    def test_offline_hydrate_fails_closed_on_hash_or_tree_mismatch(self) -> None:
        with _temp_dir() as root:
            fixture = self._build_synthetic_upstream(root)
            out_dir = root / "hydrated"

            for field, bad_val in (
                ("diff_sha256", "0" * 64),
                ("base_tree_sha", "0" * 40),
                ("head_tree_sha", "0" * 40),
            ):
                bad_pr = dict(fixture["pr"])
                bad_pr[field] = bad_val
                with self.assertRaises(HydrationVerificationError):
                    hydrate_pr(bad_pr, out_dir, remote_template=fixture["bare_url"])
                self.assertFalse((out_dir / bad_pr["pr_id"]).exists())

    def test_hydrate_blocks_path_traversal_and_unsafe_remotes(self) -> None:
        # M9: pr_id path traversal & absolute path must NEVER delete outside directories!
        with _temp_dir() as root:
            fixture = self._build_synthetic_upstream(root)
            canary = root / "canary_victim"
            canary.mkdir()
            sentinel = canary / "sentinel.txt"
            sentinel.write_text("do-not-delete", encoding="utf-8")
            out_dir = root / "nested" / "hydrated"
            out_dir.mkdir(parents=True)

            for bad_pid in ("../../canary_victim", str(canary), "a/b", "..", "."):
                bad_pr = dict(fixture["pr"], pr_id=bad_pid)
                with self.assertRaises(HydrationVerificationError):
                    hydrate_pr(bad_pr, out_dir, remote_template=fixture["bare_url"])
                self.assertTrue(sentinel.is_file(), f"Canary deleted for pr_id={bad_pid!r}")

            # Unsafe remote schemes and git option injection
            for bad_remote in (
                "ext::sh -c true",
                "--upload-pack=evil",
                "ssh://example.invalid/{repo}.git",
                "file:///{bad_placeholder}",
            ):
                with self.assertRaises(HydrationVerificationError):
                    hydrate_pr(fixture["pr"], out_dir, remote_template=bad_remote)

    def test_hydrate_cli_guards_and_dry_run(self) -> None:
        # M10: --dataset traversal rejected cleanly with exit 2
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = hydrate_main(["--repo-root", str(REPO_ROOT), "--dataset", "../../etc"])
        self.assertEqual(rc, 2)
        self.assertIn("Invalid dataset ID", err.getvalue())

        # --list-prs and --dry-run work cleanly offline with zero filesystem writes
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = hydrate_main(["--repo-root", str(REPO_ROOT), "--dataset", "github-copilot", "--list-prs"])
        self.assertEqual(rc, 0)
        self.assertIn("https://github.com/", out.getvalue())

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = hydrate_main(["--repo-root", str(REPO_ROOT), "--dataset", "github-copilot", "--dry-run"])
        self.assertEqual(rc, 0)
        self.assertIn("Dry-run validated 30 PR(s)", out.getvalue())


if __name__ == "__main__":
    unittest.main()
