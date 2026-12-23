"""Optional local user-invoked PR diff hydrator with cryptographic verification.

Strictly opt-in (never invoked by offline `--verify` or CI). Fetches public commit
objects directly from upstream Git repositories, verifies `base_tree_sha`,
`head_tree_sha`, and canonical `diff_sha256`, and fails closed on any mismatch.
Historical force-pushed `head_sha` commits may eventually be GC'd upstream.
Upstream source code hydrated locally remains governed by its own license.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from sensor_comparisons import __version__
from sensor_comparisons.schema import (
    DATASET_ID_RE,
    HEX40_RE,
    HEX64_RE,
    PR_ID_RE,
    REPO_RE,
    SchemaValidationError,
    default_repo_root,
    validate_manifest,
)

CANONICAL_DIFF_SPEC = (
    "sha256(LC_ALL=C git -c core.autocrlf=false -c core.quotePath=false "
    "-c diff.algorithm=myers diff --no-ext-diff --no-color --no-renames "
    "--full-index --unified=3 <base_sha> <head_sha>)"
)
ALLOWED_REMOTE_SCHEMES = ("https://", "http://", "file://")
DEFAULT_FETCH_TIMEOUT_S = 120
DEFAULT_LOCAL_TIMEOUT_S = 30


class HydrationVerificationError(RuntimeError):
    """Raised when hydrated Git tree SHAs, canonical diff SHA-256, or inputs fail verification."""


def _rmtree_force(path: Path, *, ignore_errors: bool = False) -> None:
    """Remove a directory tree, clearing read-only bits (e.g. Git objects on Windows)."""
    if not path.exists():
        return

    def _on_error(func: Any, p: str, _exc_info: Any) -> None:
        try:
            if not os.path.exists(p):
                return
            os.chmod(p, stat.S_IRWXU)
            func(p)
        except OSError:
            if not ignore_errors:
                raise

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_on_error)
    else:
        shutil.rmtree(path, onerror=_on_error)


def _isolated_git_env() -> Dict[str, str]:
    env = dict(os.environ)
    env.update(
        {
            "LC_ALL": "C",
            "GIT_TERMINAL_PROMPT": "0",
            "GCM_INTERACTIVE": "never",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
        }
    )
    env.pop("GIT_ASKPASS", None)
    env.pop("SSH_ASKPASS", None)
    return env


def _run_git(
    repo_dir: Path,
    args: Sequence[str],
    *,
    env: Mapping[str, str],
    allowed_scheme: Optional[str] = None,
    timeout_s: int = DEFAULT_LOCAL_TIMEOUT_S,
) -> bytes:
    cmd = ["git", "-C", str(repo_dir), "-c", "credential.helper="]
    if allowed_scheme is not None:
        cmd.extend(["-c", "protocol.allow=never", "-c", f"protocol.{allowed_scheme}.allow=always"])
    cmd.extend(args)
    try:
        proc = subprocess.run(
            cmd, env=dict(env), stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, timeout=timeout_s
        )
    except FileNotFoundError as exc:
        raise HydrationVerificationError("git executable not found on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise HydrationVerificationError(f"git {shlex.join(args)} timed out after {timeout_s}s") from exc
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise HydrationVerificationError(f"git {shlex.join(args)} failed (exit {proc.returncode}): {err}")
    return proc.stdout


def _format_and_validate_remote(remote_template: str, *, repo: str, pr_id: str) -> Tuple[str, str]:
    if not isinstance(remote_template, str) or not remote_template.strip():
        raise HydrationVerificationError("remote_template must be a non-empty string")
    try:
        remote_url = (
            remote_template.format(repo=repo, pr_id=pr_id)
            if ("{" in remote_template or "}" in remote_template)
            else remote_template
        )
    except (KeyError, ValueError, IndexError) as exc:
        raise HydrationVerificationError(
            f"Invalid --remote-template {remote_template!r} (placeholders: {{repo}}, {{pr_id}}): {exc}"
        ) from exc
    if remote_url.startswith("-"):
        raise HydrationVerificationError(f"Unsafe remote URL starting with '-': {remote_url!r}")
    for prefix in ALLOWED_REMOTE_SCHEMES:
        if remote_url.startswith(prefix):
            return remote_url, prefix[:-3]
    raise HydrationVerificationError(
        f"Disallowed remote URL scheme {remote_url!r}; only https://, http://, and file:// are allowed"
    )


def _has_commit(bare_dir: Path, sha: str, *, env: Mapping[str, str]) -> bool:
    try:
        _run_git(bare_dir, ["cat-file", "-e", f"{sha}^{{commit}}"], env=env)
        return True
    except HydrationVerificationError:
        return False


def compute_canonical_diff_and_trees(
    repo_dir: Path, base_ref: str, head_ref: str
) -> Tuple[str, str, bytes, str]:
    """Compute (base_tree_sha, head_tree_sha, diff_bytes, diff_sha256) deterministically."""
    if base_ref.startswith("-") or head_ref.startswith("-"):
        raise HydrationVerificationError("Git refs must not start with '-'")
    env = _isolated_git_env()
    base_tree = _run_git(repo_dir, ["rev-parse", f"{base_ref}^{{tree}}"], env=env).decode("ascii").strip()
    head_tree = _run_git(repo_dir, ["rev-parse", f"{head_ref}^{{tree}}"], env=env).decode("ascii").strip()
    diff_bytes = _run_git(
        repo_dir,
        [
            "-c", "core.autocrlf=false", "-c", "core.quotePath=false", "-c", "diff.algorithm=myers",
            "diff", "--no-ext-diff", "--no-color", "--no-renames", "--full-index", "--unified=3",
            base_ref, head_ref, "--",
        ],
        env=env,
    )
    return base_tree, head_tree, diff_bytes, hashlib.sha256(diff_bytes).hexdigest()


def _validate_pr_inputs(pr: Mapping[str, Any]) -> Dict[str, Any]:
    pr_id = str(pr.get("pr_id", ""))
    if not PR_ID_RE.match(pr_id) or ".." in pr_id:
        raise HydrationVerificationError(f"Unsafe pr_id rejected: {pr_id!r}")
    repo = str(pr.get("repo", ""))
    if not REPO_RE.match(repo) or ".." in repo or repo.startswith("-"):
        raise HydrationVerificationError(f"Invalid repo coordinate rejected: {repo!r}")
    shas = {}
    for key in ("base_sha", "head_sha", "base_tree_sha", "head_tree_sha"):
        val = str(pr.get(key, ""))
        if not HEX40_RE.match(val):
            raise HydrationVerificationError(f"{pr_id}: invalid 40-hex {key}: {val!r}")
        shas[key] = val
    diff_sha = str(pr.get("diff_sha256", ""))
    if not HEX64_RE.match(diff_sha):
        raise HydrationVerificationError(f"{pr_id}: invalid 64-hex diff_sha256: {diff_sha!r}")
    raw_num = pr.get("pr_number")
    pr_number = int(raw_num) if isinstance(raw_num, int) and not isinstance(raw_num, bool) and raw_num > 0 else None
    return {"pr_id": pr_id, "repo": repo, "pr_number": pr_number, "diff_sha256": diff_sha, **shas}


def _fetch_pr_commits(
    bare_dir: Path, *, pr_id: str, remote_url: str, scheme: str,
    base_sha: str, head_sha: str, pr_number: Optional[int], env: Mapping[str, str], timeout_s: int,
) -> None:
    """Fetch base_sha and head_sha separately with refs/pull/{n}/head fallback."""
    last_err = ""

    def _try_fetch(fetch_args: Sequence[str]) -> None:
        nonlocal last_err
        try:
            _run_git(bare_dir, fetch_args, env=env, allowed_scheme=scheme, timeout_s=timeout_s)
        except HydrationVerificationError as exc:
            last_err = str(exc)

    for sha in (base_sha, head_sha):
        if not _has_commit(bare_dir, sha, env=env):
            _try_fetch(["fetch", "--depth=1", "--no-tags", "--", remote_url, sha])

    if pr_number is not None and (
        not _has_commit(bare_dir, base_sha, env=env) or not _has_commit(bare_dir, head_sha, env=env)
    ):
        _try_fetch(["fetch", "--no-tags", "--", remote_url, f"refs/pull/{pr_number}/head:refs/remotes/pr/head"])

    if not _has_commit(bare_dir, base_sha, env=env):
        _try_fetch(["fetch", "--no-tags", "--", remote_url, base_sha])

    for label, sha in (("base_sha", base_sha), ("head_sha", head_sha)):
        if not _has_commit(bare_dir, sha, env=env):
            detail = f" ({last_err})" if last_err else ""
            raise HydrationVerificationError(
                f"{pr_id}: upstream {label} {sha[:12]} unreachable (possibly force-pushed/GC'd){detail}"
            )


def hydrate_pr(
    pr: Mapping[str, Any],
    out_dir: Path,
    *,
    remote_template: str = "https://github.com/{repo}.git",
    keep_bare_repo: bool = False,
    timeout_s: int = DEFAULT_FETCH_TIMEOUT_S,
) -> Dict[str, Any]:
    """Fetch public PR commits, verify tree SHAs + diff_sha256, and write canonical diff."""
    info = _validate_pr_inputs(pr)
    pr_id, repo = info["pr_id"], info["repo"]
    remote_url, scheme = _format_and_validate_remote(remote_template, repo=repo, pr_id=pr_id)

    out_root = out_dir.resolve()
    target_dir = (out_root / pr_id).resolve()
    if target_dir.parent != out_root or target_dir == out_root:
        raise HydrationVerificationError(f"Unsafe pr_id path traversal rejected: {pr_id!r}")

    bare_dir = target_dir / "repo.git"
    hooks_dir = bare_dir / "empty-hooks"
    if target_dir.exists():
        _rmtree_force(target_dir)
    bare_dir.mkdir(parents=True, exist_ok=True)

    env = _isolated_git_env()
    try:
        _run_git(bare_dir, ["init", "--bare", "--quiet"], env=env)
        hooks_dir.mkdir(exist_ok=True)
        _run_git(bare_dir, ["config", "core.hooksPath", str(hooks_dir)], env=env)
        _fetch_pr_commits(
            bare_dir, pr_id=pr_id, remote_url=remote_url, scheme=scheme,
            base_sha=info["base_sha"], head_sha=info["head_sha"],
            pr_number=info["pr_number"], env=env, timeout_s=timeout_s,
        )
        _run_git(bare_dir, ["config", "protocol.allow", "never"], env=env)

        base_tree, head_tree, diff_bytes, diff_sha256 = compute_canonical_diff_and_trees(
            bare_dir, info["base_sha"], info["head_sha"]
        )
        for label, got, exp in (
            ("base_tree_sha", base_tree, info["base_tree_sha"]),
            ("head_tree_sha", head_tree, info["head_tree_sha"]),
            ("diff_sha256", diff_sha256, info["diff_sha256"]),
        ):
            if got != exp:
                raise HydrationVerificationError(f"{pr_id}: {label} mismatch: expected {exp}, got {got}")

        diff_path = target_dir / "canonical.diff"
        diff_path.write_bytes(diff_bytes)
        if not keep_bare_repo:
            _rmtree_force(bare_dir)
        return {
            "pr_id": pr_id, "repo": repo, "base_tree_sha": base_tree, "head_tree_sha": head_tree,
            "diff_sha256": diff_sha256, "diff_bytes": len(diff_bytes), "diff_path": str(diff_path), "verified": True,
        }
    except Exception:
        _rmtree_force(target_dir, ignore_errors=True)
        raise


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Opt-in local PR diff hydrator with cryptographic tree-SHA and diff-SHA-256 verification.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--repo-root", type=Path, default=default_repo_root(), help="Repository root containing manifests/.")
    parser.add_argument("--dataset", type=str, required=True, help="Dataset ID (e.g. github-copilot).")
    parser.add_argument("--out-dir", type=Path, default=Path("./hydrated"), help="Local output directory (gitignored).")
    parser.add_argument("--pr-id", type=str, default=None, help="Optional single pr_id to hydrate.")
    parser.add_argument(
        "--remote-template", type=str, default="https://github.com/{repo}.git",
        help="Git remote URL template supporting {repo} and {pr_id} (https/http/file only).",
    )
    parser.add_argument("--keep-bare-repo", action="store_true", help="Retain isolated bare Git repo alongside diff.")
    parser.add_argument("--list-prs", action="store_true", help="List PR IDs, strata, LOC, and GitHub URLs offline.")
    parser.add_argument("--dry-run", action="store_true", help="Validate manifest and print planned fetches offline.")

    args = parser.parse_args(argv)
    if not DATASET_ID_RE.match(args.dataset):
        print(f"ERROR: Invalid dataset ID {args.dataset!r}", file=sys.stderr)
        return 2

    manifests_dir = (args.repo_root.resolve() / "manifests").resolve()
    mpath = (manifests_dir / f"{args.dataset}.json").resolve()
    if mpath.parent != manifests_dir:
        print(f"ERROR: Invalid dataset path {args.dataset!r}", file=sys.stderr)
        return 2
    if not mpath.is_file():
        avail = sorted(p.stem for p in manifests_dir.glob("*.json")) if manifests_dir.is_dir() else []
        print(f"ERROR: Manifest not found: {mpath}" + (f" (available: {', '.join(avail)})" if avail else ""), file=sys.stderr)
        return 1

    try:
        manifest = json.loads(mpath.read_text(encoding="utf-8"))
        validate_manifest(manifest)
    except (SchemaValidationError, json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
        print(f"ERROR: Invalid manifest {mpath.name}: {exc}", file=sys.stderr)
        return 1

    prs = manifest["prs"]
    if args.pr_id is not None:
        if not PR_ID_RE.match(args.pr_id) or ".." in args.pr_id:
            print(f"ERROR: Invalid --pr-id {args.pr_id!r}", file=sys.stderr)
            return 2
        prs = [p for p in prs if p["pr_id"] == args.pr_id]
        if not prs:
            print(f"ERROR: pr_id {args.pr_id!r} not found in {args.dataset}", file=sys.stderr)
            return 1

    if args.list_prs:
        for pr in prs:
            print(f"{pr['pr_id']:<48} {pr['stratum']:<6} {pr['code_loc']:>5} LOC  https://github.com/{pr['repo']}/pull/{pr['pr_number']}")
        return 0

    if args.dry_run:
        try:
            for pr in prs:
                url, _ = _format_and_validate_remote(args.remote_template, repo=pr["repo"], pr_id=pr["pr_id"])
                print(f"DRY-RUN {pr['pr_id']}: {url} {pr['base_sha'][:12]}..{pr['head_sha'][:12]} diff_sha256={pr['diff_sha256'][:16]}")
        except HydrationVerificationError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        print(f"Dry-run validated {len(prs)} PR(s); zero files written and zero network calls made.")
        return 0

    out_base = args.out_dir.resolve()
    out_dir = (out_base / args.dataset).resolve()
    if out_dir.parent != out_base:
        print(f"ERROR: Unsafe output path for dataset {args.dataset!r}", file=sys.stderr)
        return 2
    existed_before = out_dir.exists()
    out_dir.mkdir(parents=True, exist_ok=True)

    succeeded = failures = 0
    for pr in prs:
        try:
            info = hydrate_pr(pr, out_dir, remote_template=args.remote_template, keep_bare_repo=args.keep_bare_repo)
            succeeded += 1
            print(f"VERIFIED {info['pr_id']}: tree={info['head_tree_sha'][:12]} diff_sha256={info['diff_sha256'][:16]} ({info['diff_bytes']} B)")
        except HydrationVerificationError as exc:
            failures += 1
            print(f"FAIL {pr['pr_id']}: {exc}", file=sys.stderr)

    if not existed_before and succeeded == 0 and out_dir.exists():
        try:
            out_dir.rmdir()
        except OSError:
            pass

    print(f"Hydrated {succeeded}/{len(prs)} PR(s) ({failures} failed)")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
