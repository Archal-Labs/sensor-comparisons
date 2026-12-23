"""Strict zero-leak allowlist schema validation for manifests, labels, and results.

Every object is validated against an explicit allowlist of safe keys so that raw
third-party PR prose, source diffs, raw or blinded review comments, file paths,
line numbers, judge rationales, local filesystem paths, or PII can never enter
tracked comparison artifacts.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Optional, Pattern, Set, Tuple

from sensor_comparisons.strata import (
    STRATA_ORDER,
    bucket_code_loc,
    validate_stratum_quotas,
)

MANIFEST_SCHEMA_VERSION = "sensor_comparisons_manifest_v1"
LABELS_SCHEMA_VERSION = "sensor_comparisons_labels_v1"
RESULTS_SCHEMA_VERSION = "sensor_comparisons_results_v1"
ROLLUP_SCHEMA_VERSION = "sensor_comparisons_rollup_v1"

VIEW_NAMES: Tuple[str, ...] = (
    "all_posted",
    "severity_ge_medium",
    "judge_severity_ge_medium",
)
SIZE_BANDS: Tuple[str, ...] = ("lte_900_loc", "gt_900_loc")

HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$")
DATASET_ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
PR_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
LOCAL_HOME_PATH_RE = re.compile(
    r"(?:/" + r"(?:Users|home)" + r"/[A-Za-z0-9_.-]+/|[A-Za-z]:\\" + r"Users" + r"\\)"
)
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
DIFF_HEADER_RE = re.compile(
    r"(?:(?:^|[\s\"']|\\n)"
    + r"diff "
    + r"--git [^\s]+ [^\s]+|(?:^|[\s\"']|\\n)"
    + r"@"
    + r"@ -\d+(?:,\d+)? \+\d+(?:,\d+)? @"
    + r"@)",
    re.MULTILINE,
)

FORBIDDEN_KEYS: Set[str] = {
    "author", "author_email", "body", "body_source", "built_base_commit", "built_head_commit",
    "built_repo", "cache_dir", "comment", "comments", "compare_path", "diff", "diff_path",
    "email", "end_line", "evidence", "file", "filepath", "line", "manifest_path", "patch",
    "path", "paths", "pr_body", "pr_title", "prompt", "quote", "rationale", "raw_comment",
    "raw_text", "start_line", "suggested_fix", "text", "title", "trace",
}

MANIFEST_TOP_KEYS: Set[str] = {
    "schema_version", "dataset_id", "display_name", "default_mode_disclosed", "window_utc",
    "selection_seed", "stratum_quotas", "diff_hash_spec", "caveats", "prs",
}
MANIFEST_PR_KEYS: Set[str] = {
    "pr_id", "repo", "pr_number", "base_sha", "head_sha", "base_tree_sha", "head_tree_sha",
    "diff_sha256", "stratum", "code_loc", "added_lines", "removed_lines", "changed_files",
    "language", "merged_at", "review_start_at",
}

LABELS_TOP_KEYS: Set[str] = {
    "schema_version", "dataset_id", "sensor_engine_version",
    "judge_protocol_version", "scoring_config", "comparisons",
}
SCORING_CONFIG_KEYS: Set[str] = {
    "bootstrap_replicates", "bootstrap_seed", "high_precision_bootstrap_replicates",
    "high_precision_bootstrap_seed", "permutation_replicates", "permutation_seed_offset",
    "min_paired_support", "cluster_namespace",
}
COMPARISON_KEYS: Set[str] = {"comparison_id", "arm_a", "arm_b", "prs"}
LABEL_PR_KEYS: Set[str] = {"pr_id", "judged", "exclude_reason", "arms"}
ARM_RECORD_KEYS: Set[str] = {"arm_judged", "review_status", "latency_s", "findings"}
FINDING_KEYS: Set[str] = {
    "finding_id", "arm", "severity", "judge_severity", "verdict", "cluster_id",
}

VALID_VERDICTS: Set[str] = {"tp", "fp", "dup_tp", "judge_error", "excluded"}
VALID_SEVERITIES: Set[str] = {"critical", "high", "medium", "low", "unknown"}
VALID_REVIEW_STATUSES: Set[str] = {"complete", "partial", "failed"}
VALID_CLUSTER_NAMESPACES: Set[str] = {"pairwise"}

RESULTS_TOP_KEYS: Set[str] = {
    "schema_version", "dataset_id", "display_name", "sensor_engine_version",
    "manifest_sha256", "labels_sha256", "scoring_config", "comparisons",
}
ROLLUP_TOP_KEYS: Set[str] = {
    "schema_version", "datasets", "dataset_hashes", "total_manifest_prs",
    "sensor_engine_version", "sensor_engine_versions", "scoring_config", "modes",
}
RESULT_COMPARISON_KEYS: Set[str] = {
    "arm_a", "arm_b", "denominator_scope", "cohort", "views", "by_stratum", "by_size_band",
}
RESULT_COHORT_KEYS: Set[str] = {
    "manifest_prs", "judged_prs", "excluded_prs", "arm_a_status", "arm_b_status",
    "arm_a_finding_judge_errors", "arm_b_finding_judge_errors", "arm_a_latency", "arm_b_latency",
}
ROLLUP_MODE_KEYS: Set[str] = {"denominator_scope", "cohort", "views", "by_stratum", "by_size_band"}
ROLLUP_COHORT_KEYS: Set[str] = {
    "manifest_prs", "judged_prs", "excluded_prs_count", "arm_a_status", "arm_b_status",
    "arm_a_finding_judge_errors", "arm_b_finding_judge_errors", "arm_a_latency",
}
VIEW_KEYS: Set[str] = {
    "pr_count", "denominator_scope", "arm_a", "arm_b", "union", "delta_f1", "delta_f1_ci_95",
    "delta_precision", "delta_precision_ci_95", "delta_recall", "delta_recall_ci_95",
    "recall_p", "recall_p_method", "tp_ratio", "pareto", "quietness", "paired_support_prs",
    "winner", "high_precision_bootstrap", "repo_clustered_bootstrap",
}
ROLLUP_VIEW_KEYS: Set[str] = VIEW_KEYS | {"dataset_stat_record"}
VIEW_ARM_KEYS: Set[str] = {
    "name", "tp", "fp", "dup_tp", "posted", "precision", "precision_wilson_95",
    "precision_boot_95", "recall", "recall_wilson_95", "recall_boot_95", "f1", "f1_boot_95",
}
UNION_KEYS: Set[str] = {"total", "shared", "arm_a_only", "arm_b_only"}
PARETO_KEYS: Set[str] = {"win", "loss", "tie", "tie_equal", "tie_tradeoff", "sign_p"}
QUIETNESS_KEYS: Set[str] = {
    "mutual_zero_bug_prs", "arm_a_quiet", "arm_b_quiet", "arm_a_pct", "arm_b_pct",
}
HP_BOOT_KEYS: Set[str] = {
    "replicates", "seed", "delta_f1_ci_95", "delta_precision_ci_95", "delta_recall_ci_95",
    "arm_a_precision_boot_95", "arm_b_precision_boot_95", "winner",
}
REPO_BOOT_KEYS: Set[str] = HP_BOOT_KEYS | {"clusters"}
SLICE_KEYS: Set[str] = {"pr_count", "denominator_scope", "union_total", "arm_a", "arm_b", "delta_f1"}
SLICE_ARM_KEYS: Set[str] = {"name", "tp", "posted", "precision", "recall", "f1"}
LATENCY_KEYS: Set[str] = {"count", "median_s", "mean_s"}
STATUS_KEYS: Set[str] = {"complete", "partial", "failed"}
STAT_RECORD_KEYS: Set[str] = {"wins", "losses", "ties"}
DATASET_HASH_KEYS: Set[str] = {"manifest_sha256", "labels_sha256"}


class SchemaValidationError(ValueError):
    """Raised when a manifest, label, or result document fails strict validation."""


def default_repo_root() -> Path:
    """Locate the repository root containing manifests/ (cwd & parents first, then package parent)."""
    cwd = Path.cwd().resolve()
    for candidate in (cwd, *cwd.parents):
        if (candidate / "manifests").is_dir():
            return candidate
    pkg_parent = Path(__file__).resolve().parent.parent
    return pkg_parent if (pkg_parent / "manifests").is_dir() else cwd


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_no_forbidden_recursive(obj: Any, path: str = "$") -> None:
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if not isinstance(k, str):
                raise SchemaValidationError(f"{path}: non-string key {k!r}")
            if k.lower() in FORBIDDEN_KEYS:
                raise SchemaValidationError(f"{path}.{k}: forbidden key {k!r} is strictly disallowed")
            _check_no_forbidden_recursive(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            _check_no_forbidden_recursive(item, f"{path}[{idx}]")
    elif isinstance(obj, str):
        if LOCAL_HOME_PATH_RE.search(obj):
            raise SchemaValidationError(f"{path}: local filesystem home path is strictly disallowed")
        if EMAIL_RE.search(obj):
            raise SchemaValidationError(f"{path}: email address detected in structured comparison data")
        if DIFF_HEADER_RE.search(obj):
            raise SchemaValidationError(f"{path}: raw unified diff content is strictly disallowed")


def _assert_exact_keys(
    obj: Any, allowed: Set[str], *, required: Optional[Set[str]] = None, context: str
) -> None:
    if not isinstance(obj, Mapping):
        raise SchemaValidationError(f"{context}: expected JSON object")
    keys = set(obj.keys())
    extra = sorted(keys - allowed)
    if extra:
        raise SchemaValidationError(f"{context}: unexpected extra key(s) not in allowlist: {extra}")
    missing = sorted((allowed if required is None else required) - keys)
    if missing:
        raise SchemaValidationError(f"{context}: missing required key(s): {missing}")


def _assert_nonempty_str(value: Any, context: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SchemaValidationError(f"{context}: must be a non-empty string")
    return value


def _assert_regex(value: Any, pattern: Pattern[str], label: str, context: str) -> str:
    s = _assert_nonempty_str(value, context)
    if not pattern.match(s):
        raise SchemaValidationError(f"{context}: invalid {label} {s!r}")
    return s


def _assert_pr_id(value: Any, context: str) -> str:
    pr_id = _assert_regex(value, PR_ID_RE, "pr_id slug", context)
    if ".." in pr_id:
        raise SchemaValidationError(f"{context}: '..' disallowed in {pr_id!r}")
    return pr_id


def _assert_int_range(value: Any, context: str, *, minimum: int = 0) -> int:
    if not _is_int(value) or value < minimum:
        raise SchemaValidationError(f"{context}: must be int >= {minimum}")
    return int(value)


def _parse_iso_utc(value: Any, context: str) -> datetime:
    ts = _assert_regex(value, ISO_UTC_RE, "UTC ISO-8601 timestamp", context)
    body = ts[:-1]
    if "." in body:
        head, frac = body.split(".", 1)
        body = f"{head}.{(frac + '000000')[:6]}"
    try:
        return datetime.fromisoformat(f"{body}+00:00")
    except ValueError as exc:
        raise SchemaValidationError(f"{context}: invalid timestamp {ts!r}: {exc}") from exc


def validate_scoring_config(cfg: Any, context: str = "scoring_config") -> None:
    """Validate scoring_config structure and parameter bounds."""
    _assert_exact_keys(cfg, SCORING_CONFIG_KEYS, context=context)
    for k in ("bootstrap_replicates", "high_precision_bootstrap_replicates", "permutation_replicates"):
        _assert_int_range(cfg[k], f"{context}.{k}", minimum=1)
    for k in ("bootstrap_seed", "high_precision_bootstrap_seed", "permutation_seed_offset", "min_paired_support"):
        _assert_int_range(cfg[k], f"{context}.{k}", minimum=0)
    if cfg["cluster_namespace"] not in VALID_CLUSTER_NAMESPACES:
        raise SchemaValidationError(f"{context}.cluster_namespace: invalid value {cfg['cluster_namespace']!r}")


def validate_manifest(doc: Mapping[str, Any]) -> None:
    """Validate a sanitized PR coordinate manifest against the strict v1 allowlist."""
    _check_no_forbidden_recursive(doc, "manifest")
    _assert_exact_keys(doc, MANIFEST_TOP_KEYS, context="manifest")
    if doc["schema_version"] != MANIFEST_SCHEMA_VERSION:
        raise SchemaValidationError(
            f"manifest.schema_version: expected {MANIFEST_SCHEMA_VERSION!r}, got {doc['schema_version']!r}"
        )
    _assert_regex(doc["dataset_id"], DATASET_ID_RE, "dataset_id slug", "manifest.dataset_id")
    for key in ("display_name", "default_mode_disclosed", "selection_seed", "diff_hash_spec"):
        _assert_nonempty_str(doc[key], f"manifest.{key}")

    window = doc["window_utc"]
    _assert_exact_keys(window, {"start", "end"}, context="manifest.window_utc")
    win_start = _parse_iso_utc(window["start"], "manifest.window_utc.start")
    win_end = _parse_iso_utc(window["end"], "manifest.window_utc.end")
    if win_start > win_end:
        raise SchemaValidationError("manifest.window_utc: start must be <= end")

    quotas = doc["stratum_quotas"]
    _assert_exact_keys(quotas, set(STRATA_ORDER), context="manifest.stratum_quotas")
    for s in STRATA_ORDER:
        _assert_int_range(quotas[s], f"manifest.stratum_quotas.{s}", minimum=0)

    caveats = doc["caveats"]
    if not isinstance(caveats, list) or not all(isinstance(c, str) and c.strip() for c in caveats):
        raise SchemaValidationError("manifest.caveats: must be list of non-empty strings")

    prs = doc["prs"]
    if not isinstance(prs, list) or not prs:
        raise SchemaValidationError("manifest.prs: must be a non-empty list")

    seen_ids: Set[str] = set()
    for idx, pr in enumerate(prs):
        ctx = f"manifest.prs[{idx}]"
        _assert_exact_keys(pr, MANIFEST_PR_KEYS, context=ctx)
        pr_id = _assert_pr_id(pr["pr_id"], f"{ctx}.pr_id")
        if pr_id in seen_ids:
            raise SchemaValidationError(f"{ctx}.pr_id: duplicate pr_id {pr_id!r}")
        seen_ids.add(pr_id)

        repo = _assert_regex(pr["repo"], REPO_RE, "owner/repo", f"{ctx}.repo")
        if ".." in repo:
            raise SchemaValidationError(f"{ctx}.repo: '..' disallowed in {repo!r}")
        _assert_int_range(pr["pr_number"], f"{ctx}.pr_number", minimum=1)
        for sha_key in ("base_sha", "head_sha", "base_tree_sha", "head_tree_sha"):
            _assert_regex(pr[sha_key], HEX40_RE, "40-hex SHA", f"{ctx}.{sha_key}")
        _assert_regex(pr["diff_sha256"], HEX64_RE, "64-hex SHA-256", f"{ctx}.diff_sha256")

        stratum = _assert_nonempty_str(pr["stratum"], f"{ctx}.stratum")
        if stratum not in STRATA_ORDER:
            raise SchemaValidationError(f"{ctx}.stratum: invalid stratum {stratum!r}")
        for int_key in ("code_loc", "added_lines", "removed_lines", "changed_files"):
            _assert_int_range(pr[int_key], f"{ctx}.{int_key}", minimum=0)
        expected_stratum = bucket_code_loc(pr["code_loc"])
        if expected_stratum is None or expected_stratum != stratum:
            raise SchemaValidationError(
                f"{ctx}: code_loc {pr['code_loc']} does not match stratum {stratum!r} (expected {expected_stratum!r})"
            )

        _assert_nonempty_str(pr["language"], f"{ctx}.language")
        review_dt = _parse_iso_utc(pr["review_start_at"], f"{ctx}.review_start_at")
        merged_dt = _parse_iso_utc(pr["merged_at"], f"{ctx}.merged_at")
        if not (win_start <= review_dt <= merged_dt <= win_end):
            raise SchemaValidationError(
                f"{ctx}: timestamps must satisfy window.start <= review_start_at <= merged_at <= window.end"
            )

    ok_quotas, actual_quotas = validate_stratum_quotas(prs, quotas)
    if not ok_quotas:
        raise SchemaValidationError(
            f"manifest.stratum_quotas: actual counts {actual_quotas} != declared {dict(quotas)}"
        )


def _validate_finding(finding: Any, arm_name: str, seen_fids: Set[str], fctx: str) -> None:
    _assert_exact_keys(finding, FINDING_KEYS, context=fctx)
    fid = _assert_nonempty_str(finding["finding_id"], f"{fctx}.finding_id")
    if fid in seen_fids:
        raise SchemaValidationError(f"{fctx}.finding_id: duplicate finding_id {fid!r}")
    seen_fids.add(fid)
    if finding["arm"] != arm_name:
        raise SchemaValidationError(f"{fctx}.arm: {finding['arm']!r} != {arm_name!r}")
    for sev_k in ("severity", "judge_severity"):
        sev = finding[sev_k]
        if sev is not None and (not isinstance(sev, str) or sev.lower() not in VALID_SEVERITIES):
            raise SchemaValidationError(f"{fctx}.{sev_k}: invalid {sev_k} {sev!r}")
    verdict = finding["verdict"]
    if verdict not in VALID_VERDICTS:
        raise SchemaValidationError(f"{fctx}.verdict: invalid verdict {verdict!r}")
    cid = finding["cluster_id"]
    if verdict in ("tp", "dup_tp"):
        _assert_nonempty_str(cid, f"{fctx}.cluster_id")
    elif cid is not None:
        raise SchemaValidationError(
            f"{fctx}.cluster_id: must be null when verdict is {verdict!r}, got {cid!r}"
        )


def _validate_arm_record(arm_rec: Any, arm_name: str, actx: str) -> None:
    _assert_exact_keys(arm_rec, ARM_RECORD_KEYS, context=actx)
    if not isinstance(arm_rec["arm_judged"], bool):
        raise SchemaValidationError(f"{actx}.arm_judged: must be bool")
    if arm_rec["review_status"] not in VALID_REVIEW_STATUSES:
        raise SchemaValidationError(f"{actx}.review_status: invalid status {arm_rec['review_status']!r}")
    lat = arm_rec["latency_s"]
    if lat is not None and (not _is_number(lat) or lat < 0):
        raise SchemaValidationError(f"{actx}.latency_s: must be null or non-negative number")
    findings = arm_rec["findings"]
    if not isinstance(findings, list):
        raise SchemaValidationError(f"{actx}.findings: must be list")
    seen_fids: Set[str] = set()
    for f_idx, finding in enumerate(findings):
        _validate_finding(finding, arm_name, seen_fids, f"{actx}.findings[{f_idx}]")


def validate_labels(
    doc: Mapping[str, Any],
    manifest: Optional[Mapping[str, Any]] = None,
    *,
    require_complete_manifest: bool = True,
) -> None:
    """Validate opaque verdict labels against the strict zero-text v1 allowlist."""
    _check_no_forbidden_recursive(doc, "labels")
    _assert_exact_keys(doc, LABELS_TOP_KEYS, context="labels")
    if doc["schema_version"] != LABELS_SCHEMA_VERSION:
        raise SchemaValidationError(
            f"labels.schema_version: expected {LABELS_SCHEMA_VERSION!r}, got {doc['schema_version']!r}"
        )
    dataset_id = _assert_regex(doc["dataset_id"], DATASET_ID_RE, "dataset_id slug", "labels.dataset_id")
    _assert_nonempty_str(doc["sensor_engine_version"], "labels.sensor_engine_version")
    _assert_nonempty_str(doc["judge_protocol_version"], "labels.judge_protocol_version")
    validate_scoring_config(doc["scoring_config"], "labels.scoring_config")

    manifest_pr_ids: Optional[Set[str]] = None
    if manifest is not None:
        if manifest["dataset_id"] != dataset_id:
            raise SchemaValidationError(
                f"labels.dataset_id ({dataset_id!r}) != manifest.dataset_id ({manifest['dataset_id']!r})"
            )
        manifest_pr_ids = {pr["pr_id"] for pr in manifest["prs"]}

    comparisons = doc["comparisons"]
    if not isinstance(comparisons, list) or not comparisons:
        raise SchemaValidationError("labels.comparisons: must be a non-empty list")

    seen_comp_ids: Set[str] = set()
    for c_idx, comp in enumerate(comparisons):
        cctx = f"labels.comparisons[{c_idx}]"
        _assert_exact_keys(comp, COMPARISON_KEYS, context=cctx)
        comp_id = _assert_nonempty_str(comp["comparison_id"], f"{cctx}.comparison_id")
        if comp_id in seen_comp_ids:
            raise SchemaValidationError(f"{cctx}.comparison_id: duplicate comparison_id {comp_id!r}")
        seen_comp_ids.add(comp_id)

        arm_a = _assert_nonempty_str(comp["arm_a"], f"{cctx}.arm_a")
        arm_b = _assert_nonempty_str(comp["arm_b"], f"{cctx}.arm_b")
        if arm_a == arm_b:
            raise SchemaValidationError(f"{cctx}: arm_a and arm_b must differ")
        expected_arms = {arm_a, arm_b}

        prs = comp["prs"]
        if not isinstance(prs, list) or not prs:
            raise SchemaValidationError(f"{cctx}.prs: must be a non-empty list")

        seen_pr_ids: Set[str] = set()
        for p_idx, pr_rec in enumerate(prs):
            pctx = f"{cctx}.prs[{p_idx}]"
            _assert_exact_keys(pr_rec, LABEL_PR_KEYS, context=pctx)
            pr_id = _assert_pr_id(pr_rec["pr_id"], f"{pctx}.pr_id")
            if pr_id in seen_pr_ids:
                raise SchemaValidationError(f"{pctx}.pr_id: duplicate pr_id {pr_id!r}")
            seen_pr_ids.add(pr_id)
            if manifest_pr_ids is not None and pr_id not in manifest_pr_ids:
                raise SchemaValidationError(f"{pctx}.pr_id: {pr_id!r} not found in manifest")
            if not isinstance(pr_rec["judged"], bool):
                raise SchemaValidationError(f"{pctx}.judged: must be bool")
            if pr_rec["exclude_reason"] is not None:
                _assert_nonempty_str(pr_rec["exclude_reason"], f"{pctx}.exclude_reason")
            arms_map = pr_rec["arms"]
            if not isinstance(arms_map, Mapping):
                raise SchemaValidationError(f"{pctx}.arms: must be object")
            extra_arms = sorted(set(arms_map.keys()) - expected_arms)
            if extra_arms:
                raise SchemaValidationError(f"{pctx}.arms: unexpected arm key(s) {extra_arms}")
            for arm_name, arm_rec in arms_map.items():
                _validate_arm_record(arm_rec, arm_name, f"{pctx}.arms.{arm_name}")

        if manifest_pr_ids is not None and require_complete_manifest:
            missing_prs = sorted(manifest_pr_ids - seen_pr_ids)
            if missing_prs:
                raise SchemaValidationError(
                    f"{cctx}.prs: missing label record(s) for manifest pr_id(s): {missing_prs}"
                )


def _validate_view_and_slices(
    entry: Mapping[str, Any], ctx: str, *, is_rollup: bool
) -> None:
    scope = entry["denominator_scope"]
    if not isinstance(scope, str) or ":" not in scope:
        raise SchemaValidationError(f"{ctx}.denominator_scope: missing or invalid scope")

    cohort = entry["cohort"]
    _assert_exact_keys(cohort, ROLLUP_COHORT_KEYS if is_rollup else RESULT_COHORT_KEYS, context=f"{ctx}.cohort")
    for sk in ("arm_a_status", "arm_b_status"):
        _assert_exact_keys(cohort[sk], STATUS_KEYS, context=f"{ctx}.cohort.{sk}")
    for lk in (("arm_a_latency",) if is_rollup else ("arm_a_latency", "arm_b_latency")):
        if cohort[lk] is not None:
            _assert_exact_keys(cohort[lk], LATENCY_KEYS, context=f"{ctx}.cohort.{lk}")

    views = entry["views"]
    _assert_exact_keys(views, set(VIEW_NAMES), context=f"{ctx}.views")
    sub_blocks = (
        ("arm_a", VIEW_ARM_KEYS),
        ("arm_b", VIEW_ARM_KEYS),
        ("union", UNION_KEYS),
        ("pareto", PARETO_KEYS),
        ("quietness", QUIETNESS_KEYS),
        ("high_precision_bootstrap", HP_BOOT_KEYS),
        ("repo_clustered_bootstrap", REPO_BOOT_KEYS),
    )
    for vname in VIEW_NAMES:
        vctx = f"{ctx}.views.{vname}"
        view = views[vname]
        _assert_exact_keys(view, ROLLUP_VIEW_KEYS if is_rollup else VIEW_KEYS, context=vctx)
        for sub_k, sub_allowed in sub_blocks:
            _assert_exact_keys(view[sub_k], sub_allowed, context=f"{vctx}.{sub_k}")
        if is_rollup:
            _assert_exact_keys(view["dataset_stat_record"], STAT_RECORD_KEYS, context=f"{vctx}.dataset_stat_record")

    for block_name, expected_keys in (("by_stratum", STRATA_ORDER), ("by_size_band", SIZE_BANDS)):
        bctx = f"{ctx}.{block_name}"
        slices = entry[block_name]
        _assert_exact_keys(slices, set(expected_keys), context=bctx)
        for skey in expected_keys:
            sctx = f"{bctx}.{skey}"
            _assert_exact_keys(slices[skey], set(VIEW_NAMES), context=sctx)
            for vname in VIEW_NAMES:
                vctx = f"{sctx}.{vname}"
                _assert_exact_keys(slices[skey][vname], SLICE_KEYS, context=vctx)
                _assert_exact_keys(slices[skey][vname]["arm_a"], SLICE_ARM_KEYS, context=f"{vctx}.arm_a")
                _assert_exact_keys(slices[skey][vname]["arm_b"], SLICE_ARM_KEYS, context=f"{vctx}.arm_b")


def validate_results(doc: Mapping[str, Any]) -> None:
    """Validate a frozen per-dataset results JSON document."""
    _check_no_forbidden_recursive(doc, "results")
    _assert_exact_keys(doc, RESULTS_TOP_KEYS, context="results")
    if doc["schema_version"] != RESULTS_SCHEMA_VERSION:
        raise SchemaValidationError(
            f"results.schema_version: expected {RESULTS_SCHEMA_VERSION!r}, got {doc['schema_version']!r}"
        )
    _assert_regex(doc["dataset_id"], DATASET_ID_RE, "dataset_id slug", "results.dataset_id")
    _assert_nonempty_str(doc["display_name"], "results.display_name")
    _assert_nonempty_str(doc["sensor_engine_version"], "results.sensor_engine_version")
    for hk in ("manifest_sha256", "labels_sha256"):
        _assert_regex(doc[hk], HEX64_RE, "64-hex SHA-256", f"results.{hk}")
    validate_scoring_config(doc["scoring_config"], "results.scoring_config")

    comps = doc["comparisons"]
    if not isinstance(comps, Mapping) or not comps:
        raise SchemaValidationError("results.comparisons: must be non-empty object")
    for cid, comp in comps.items():
        cctx = f"results.comparisons.{cid}"
        _assert_exact_keys(comp, RESULT_COMPARISON_KEYS, context=cctx)
        _validate_view_and_slices(comp, cctx, is_rollup=False)


def validate_rollup(doc: Mapping[str, Any]) -> None:
    """Validate the aggregate blended-rollup results JSON document."""
    _check_no_forbidden_recursive(doc, "rollup")
    _assert_exact_keys(doc, ROLLUP_TOP_KEYS, context="rollup")
    if doc["schema_version"] != ROLLUP_SCHEMA_VERSION:
        raise SchemaValidationError(
            f"rollup.schema_version: expected {ROLLUP_SCHEMA_VERSION!r}, got {doc['schema_version']!r}"
        )
    datasets = doc["datasets"]
    if not isinstance(datasets, list) or not datasets:
        raise SchemaValidationError("rollup.datasets: must be non-empty list")
    for idx, ds_id in enumerate(datasets):
        _assert_regex(ds_id, DATASET_ID_RE, "dataset_id slug", f"rollup.datasets[{idx}]")

    dhashes = doc["dataset_hashes"]
    _assert_exact_keys(dhashes, set(datasets), context="rollup.dataset_hashes")
    for ds_id in datasets:
        hctx = f"rollup.dataset_hashes.{ds_id}"
        _assert_exact_keys(dhashes[ds_id], DATASET_HASH_KEYS, context=hctx)
        for hk in ("manifest_sha256", "labels_sha256"):
            _assert_regex(dhashes[ds_id][hk], HEX64_RE, "64-hex SHA-256", f"{hctx}.{hk}")

    _assert_int_range(doc["total_manifest_prs"], "rollup.total_manifest_prs", minimum=1)
    engine_version = _assert_nonempty_str(doc["sensor_engine_version"], "rollup.sensor_engine_version")
    engine_versions = doc["sensor_engine_versions"]
    _assert_exact_keys(engine_versions, set(datasets), context="rollup.sensor_engine_versions")
    for ds_id in datasets:
        _assert_nonempty_str(engine_versions[ds_id], f"rollup.sensor_engine_versions.{ds_id}")
    unique_versions = sorted(set(engine_versions.values()))
    expected_version = unique_versions[0] if len(unique_versions) == 1 else "mixed"
    if engine_version != expected_version:
        raise SchemaValidationError(
            f"rollup.sensor_engine_version: expected {expected_version!r} for sensor_engine_versions, got {engine_version!r}"
        )
    validate_scoring_config(doc["scoring_config"], "rollup.scoring_config")

    modes = doc["modes"]
    if not isinstance(modes, Mapping) or not modes:
        raise SchemaValidationError("rollup.modes: must be non-empty object")
    for mode, mdata in modes.items():
        mctx = f"rollup.modes.{mode}"
        _assert_exact_keys(mdata, ROLLUP_MODE_KEYS, context=mctx)
        _validate_view_and_slices(mdata, mctx, is_rollup=True)
