"""Vendor-agnostic, pure-stdlib offline scorer and bit-for-bit verifier.

Implements single-denominator open-world Union F1 scoring across three views
(all_posted, severity_ge_medium, and symmetric judge_severity_ge_medium),
within-arm duplicate reconciliation, strict PR inner join with two-granularity
exclusion accounting, Wilson 95% score intervals, deterministic PR-clustered
and repo-clustered paired bootstrap 95% CIs, paired sign-flip permutation tests,
PR-level Pareto dominance with exact binomial sign tests, and quietness.

Zero network calls. Zero secrets. Zero third-party dependencies.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import statistics
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from sensor_comparisons import __version__
from sensor_comparisons.schema import (
    DATASET_ID_RE,
    RESULTS_SCHEMA_VERSION,
    ROLLUP_SCHEMA_VERSION,
    SIZE_BANDS,
    VIEW_NAMES,
    SchemaValidationError,
    default_repo_root,
    validate_labels,
    validate_manifest,
    validate_results,
    validate_rollup,
    validate_scoring_config,
)
from sensor_comparisons.strata import STRATA_ORDER, size_band_for_loc

WILSON_Z_95: float = 1.959963984540054
KNOWN_SEVERITIES = frozenset({"critical", "high", "medium", "low"})
MEDIUM_PLUS_SEVERITIES = frozenset({"critical", "high", "medium"})
EXCLUDED_VERDICTS = frozenset({"judge_error", "excluded"})

_BOOT_KEYS: Tuple[str, ...] = (
    "arm_a_precision_ci_95", "arm_b_precision_ci_95", "delta_precision_ci_95",
    "arm_a_recall_ci_95", "arm_b_recall_ci_95", "delta_recall_ci_95",
    "arm_a_f1_ci_95", "arm_b_f1_ci_95", "delta_f1_ci_95",
)
_VIEW_SPECS: Dict[str, Tuple[bool, bool]] = {
    "all_posted": (False, False),
    "severity_ge_medium": (True, False),
    "judge_severity_ge_medium": (True, True),
}
_VIEW_SHORT: Dict[str, str] = {
    "all_posted": "all",
    "severity_ge_medium": "post>=m",
    "judge_severity_ge_medium": "judg>=m",
}


class DenominatorMismatchError(ValueError):
    """Raised when code attempts to compare or merge F1 across unequal union denominators."""


def canonical_json_bytes(obj: Any) -> bytes:
    """Serialize JSON canonically for deterministic hashing and bit-exact diffs."""
    return (json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def sha256_file(path: Path) -> str:
    """Return lowercase 64-hex SHA-256 of a file's raw bytes."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def normalize_severity(raw: Optional[str]) -> str:
    """Normalize canonical severity tokens onto {critical, high, medium, low, unknown}."""
    if not raw or not isinstance(raw, str):
        return "unknown"
    low = raw.strip().lower()
    return low if low in KNOWN_SEVERITIES else "unknown"


def effective_severity(finding: Mapping[str, Any], *, prefer_judge: bool = False) -> str:
    """Resolve effective severity without letting 'unknown' clobber a known fallback."""
    keys = ("judge_severity", "severity") if prefer_judge else ("severity", "judge_severity")
    for key in keys:
        val = normalize_severity(finding.get(key))
        if val in KNOWN_SEVERITIES:
            return val
    return "unknown"


def wilson_ci_95(k: int, n: int, z: float = WILSON_Z_95) -> Optional[List[float]]:
    """Closed-form Wilson score 95% confidence interval for binomial proportion k/n."""
    if n <= 0:
        return None
    if k < 0 or k > n:
        raise ValueError(f"Invalid binomial counts: k={k}, n={n}")
    p_hat, z2 = k / float(n), z * z
    denom = 1.0 + z2 / float(n)
    center = (p_hat + z2 / (2.0 * float(n))) / denom
    half = (z / denom) * math.sqrt((p_hat * (1.0 - p_hat)) / float(n) + z2 / (4.0 * float(n) * float(n)))
    return [max(0.0, center - half), min(1.0, center + half)]


def percentile_ci_95(samples: Sequence[float]) -> Optional[List[float]]:
    """Deterministic linear-interpolation 2.5th and 97.5th percentiles."""
    if not samples:
        return None
    vals = sorted(samples)
    m = len(vals)

    def _q(prob: float) -> float:
        pos = prob * (m - 1)
        lo, hi = int(math.floor(pos)), int(math.ceil(pos))
        return float(vals[lo]) if lo == hi else float(vals[lo] + (pos - lo) * (vals[hi] - vals[lo]))

    return [_q(0.025), _q(0.975)]


def compute_f1(precision: float, recall: float) -> float:
    """Harmonic mean of precision and recall on IEEE-754 float64."""
    if recall <= 0.0 or precision <= 0.0:
        return 0.0
    denom = precision + recall
    return (2.0 * precision * recall / denom) if denom > 0.0 else 0.0


def sign_flip_permutation_p(
    diffs: Sequence[int], *, seed: int, n_perm: int = 10_000, seed_offset: int = 1009
) -> Tuple[float, str]:
    """Two-sided PR-clustered paired sign-flip permutation test on net unique bugs."""
    nz = [int(d) for d in diffs if int(d) != 0]
    m = len(nz)
    if m == 0:
        return 1.0, "exact"
    obs = abs(sum(nz))
    if m <= 16:
        sums = [nz[0]]
        for val in nz[1:]:
            sums = [s + val for s in sums] + [s - val for s in sums]
        return sum(1 for s in sums if abs(s) >= obs) / float(len(sums)), "exact"

    rng = random.Random(seed + seed_offset)
    ge = sum(1 for _ in range(n_perm) if abs(sum(val if rng.getrandbits(1) else -val for val in nz)) >= obs)
    return (ge + 1) / float(n_perm + 1), "monte_carlo"


def binomial_sign_test_p(wins: int, losses: int) -> float:
    """Exact two-sided binomial sign test on Pareto wins vs. losses."""
    n = wins + losses
    if n == 0:
        return 1.0
    k = min(wins, losses)
    return min(1.0, (2 * sum(math.comb(n, i) for i in range(k + 1))) / float(1 << n))


def _r(val: Optional[float], digits: int = 3) -> Optional[float]:
    return round(float(val), digits) if val is not None else None


def _r_pair(pair: Optional[Sequence[float]], digits: int = 3) -> Optional[List[float]]:
    return None if pair is None else [round(float(pair[0]), digits), round(float(pair[1]), digits)]


def _r_pval(val: Optional[float]) -> Optional[float]:
    """Round p-values to 4 decimals when >= 1e-4, preserving 6 sig figs for smaller values."""
    if val is None:
        return None
    v = float(val)
    return round(v, 4) if (v == 0.0 or v >= 1e-4) else float(f"{v:.6g}")


def assert_compatible_denominators(view_left: Mapping[str, Any], view_right: Mapping[str, Any]) -> None:
    """Hard guardrail forbidding comparisons across unequal Union F1 denominators."""
    scope_l, scope_r = view_left.get("denominator_scope"), view_right.get("denominator_scope")
    union_l, union_r = (view_left.get("union") or {}).get("total"), (view_right.get("union") or {}).get("total")
    if scope_l != scope_r or union_l != union_r:
        raise DenominatorMismatchError(
            f"Incompatible Union F1 denominators: ({scope_l!r}, U={union_l}) vs ({scope_r!r}, U={union_r})"
        )


def _decide_winner(
    ci: Optional[Sequence[float]], *, arm_a: str, arm_b: str,
    paired_support: int, buggy_prs: int, min_support: int,
) -> str:
    if paired_support < min_support or buggy_prs < min_support:
        return "tie/insufficient_support"
    if ci is not None and ci[0] > 0.0:
        return arm_a
    if ci is not None and ci[1] < 0.0:
        return arm_b
    return "tie/inconclusive"


def _summarize_arm_pr_findings(
    findings: Sequence[Mapping[str, Any]], *, medium_only: bool, prefer_judge: bool = False
) -> Dict[str, Any]:
    """Apply view filter and duplicate-TP reconciliation for one arm on one PR."""
    judge_errors = 0
    valid: List[Mapping[str, Any]] = []
    for f in findings:
        verdict = f["verdict"]
        if medium_only:
            eff = effective_severity(f, prefer_judge=prefer_judge)
            if eff == "low":
                continue
            if verdict in EXCLUDED_VERDICTS:
                judge_errors += 1
                continue
            if eff not in MEDIUM_PLUS_SEVERITIES:
                continue
        elif verdict in EXCLUDED_VERDICTS:
            judge_errors += 1
            continue
        valid.append(f)

    positive = [f for f in valid if f["verdict"] in ("tp", "dup_tp")]
    tp_clusters = {str(f["cluster_id"]) for f in positive if f.get("cluster_id")}
    fp_count = sum(1 for f in valid if f["verdict"] == "fp")
    unique_tp = len(tp_clusters)
    dup_tp = max(0, len(positive) - unique_tp)
    return {
        "clusters": tp_clusters, "tp": unique_tp, "fp": fp_count, "dup_tp": dup_tp,
        "posted": unique_tp + fp_count + dup_tp, "noise": fp_count + dup_tp, "judge_errors": judge_errors,
    }


def _select_paired_cohort(
    manifest_prs: Sequence[Mapping[str, Any]], comp_prs: Sequence[Mapping[str, Any]], arms_order: Sequence[str]
) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]], Dict[str, Dict[str, int]]]:
    """Enforce strict PR inner join with explicit PR-level exclusion accounting."""
    by_id = {rec["pr_id"]: rec for rec in comp_prs}
    paired: List[Dict[str, Any]] = []
    excluded: List[Dict[str, str]] = []
    status_counts = {arm: {"complete": 0, "partial": 0, "failed": 0} for arm in arms_order}

    for mpr in sorted(manifest_prs, key=lambda r: r["pr_id"]):
        pr_id = mpr["pr_id"]
        rec = by_id.get(pr_id)
        if rec is None:
            excluded.append({"pr_id": pr_id, "reason": "missing_label_record"})
            continue
        if not rec["judged"] or rec["exclude_reason"] is not None:
            excluded.append({"pr_id": pr_id, "reason": rec["exclude_reason"] or "pr_unjudged"})
            continue

        arms_map = rec["arms"]
        reason: Optional[str] = None
        for arm in arms_order:
            arec = arms_map.get(arm)
            if arec is None:
                reason = f"missing_arm:{arm}"
                break
            if not arec["arm_judged"]:
                reason = f"arm_unjudged:{arm}"
                break
            if arec["review_status"] == "failed":
                reason = f"arm_failed:{arm}"
                break
        if reason is not None:
            excluded.append({"pr_id": pr_id, "reason": reason})
            continue

        for arm in arms_order:
            st = arms_map[arm]["review_status"]
            status_counts[arm][st] = status_counts[arm].get(st, 0) + 1
        paired.append({"manifest": mpr, "label": rec})

    return paired, excluded, status_counts


def _run_bootstrap_tuples(
    tuples: Sequence[Tuple[int, int, int, int, int]], *, n_boot: int, seed: int, tot_union: int
) -> Dict[str, Optional[List[float]]]:
    """Deterministic cluster-resampled paired bootstrap retaining U^(b)==0 draws as 0.0."""
    n_clusters = len(tuples)
    buckets: Dict[str, List[float]] = {k: [] for k in _BOOT_KEYS}
    if n_clusters > 0 and n_boot > 0:
        rng = random.Random(seed)
        randrange = rng.randrange
        b_pa, b_pb, b_dp = buckets["arm_a_precision_ci_95"], buckets["arm_b_precision_ci_95"], buckets["delta_precision_ci_95"]
        b_ra, b_rb, b_dr = buckets["arm_a_recall_ci_95"], buckets["arm_b_recall_ci_95"], buckets["delta_recall_ci_95"]
        b_f1a, b_f1b, b_df1 = buckets["arm_a_f1_ci_95"], buckets["arm_b_f1_ci_95"], buckets["delta_f1_ci_95"]

        for _ in range(n_boot):
            pa_s = pb_s = ta_s = tb_s = u_s = 0
            for _ in range(n_clusters):
                pa_i, pb_i, ta_i, tb_i, u_i = tuples[randrange(n_clusters)]
                pa_s += pa_i; pb_s += pb_i; ta_s += ta_i; tb_s += tb_i; u_s += u_i

            p_a = (ta_s / float(pa_s)) if pa_s > 0 else None
            p_b = (tb_s / float(pb_s)) if pb_s > 0 else None
            if p_a is not None:
                b_pa.append(p_a)
            if p_b is not None:
                b_pb.append(p_b)
            if p_a is not None and p_b is not None:
                b_dp.append(p_a - p_b)

            if u_s > 0:
                r_a, r_b = ta_s / float(u_s), tb_s / float(u_s)
                f1_a = compute_f1(p_a if p_a is not None else 0.0, r_a)
                f1_b = compute_f1(p_b if p_b is not None else 0.0, r_b)
                b_ra.append(r_a); b_rb.append(r_b); b_dr.append(r_a - r_b)
                b_f1a.append(f1_a); b_f1b.append(f1_b); b_df1.append(f1_a - f1_b)
            elif tot_union > 0:
                b_ra.append(0.0); b_rb.append(0.0); b_dr.append(0.0)
                b_f1a.append(0.0); b_f1b.append(0.0); b_df1.append(0.0)

    return {k: percentile_ci_95(vals) for k, vals in buckets.items()}


def _run_bootstrap(rows: Sequence[Mapping[str, Any]], *, n_boot: int, seed: int, tot_union: int) -> Dict[str, Optional[List[float]]]:
    tuples = [(r["posted_a"], r["posted_b"], r["tp_a"], r["tp_b"], r["union_tp"]) for r in rows]
    return _run_bootstrap_tuples(tuples, n_boot=n_boot, seed=seed, tot_union=tot_union)


def _run_repo_clustered_bootstrap(
    rows: Sequence[Mapping[str, Any]], *, n_boot: int, seed: int, tot_union: int
) -> Tuple[int, Dict[str, Optional[List[float]]]]:
    grouped: Dict[str, List[int]] = {}
    for r in rows:
        repo = str(r["repo"])
        acc = grouped.get(repo)
        vals = (r["posted_a"], r["posted_b"], r["tp_a"], r["tp_b"], r["union_tp"])
        if acc is None:
            grouped[repo] = list(vals)
        else:
            for i, v in enumerate(vals):
                acc[i] += v
    repo_tuples = [tuple(grouped[k]) for k in sorted(grouped.keys())]
    return len(repo_tuples), _run_bootstrap_tuples(repo_tuples, n_boot=n_boot, seed=seed, tot_union=tot_union)


def _arm_summary(
    name: str, tp: int, fp: int, dup_tp: int, posted: int, union_total: int,
    p: float, r: float, f1: float, boot: Mapping[str, Optional[List[float]]], prefix: str,
) -> Dict[str, Any]:
    return {
        "name": name, "tp": tp, "fp": fp, "dup_tp": dup_tp, "posted": posted,
        "precision": _r(p), "precision_wilson_95": _r_pair(wilson_ci_95(tp, posted)),
        "precision_boot_95": _r_pair(boot[f"{prefix}_precision_ci_95"]),
        "recall": _r(r), "recall_wilson_95": _r_pair(wilson_ci_95(tp, union_total)),
        "recall_boot_95": _r_pair(boot[f"{prefix}_recall_ci_95"]),
        "f1": _r(f1), "f1_boot_95": _r_pair(boot[f"{prefix}_f1_ci_95"]),
    }


def _bootstrap_block(
    boot: Mapping[str, Optional[List[float]]], *, n_boot: int, seed: int,
    arm_a: str, arm_b: str, paired_support: int, buggy_prs: int, min_support: int,
    clusters: Optional[int] = None,
) -> Dict[str, Any]:
    ci = boot["delta_f1_ci_95"]
    block: Dict[str, Any] = {
        "replicates": n_boot, "seed": seed,
        "delta_f1_ci_95": _r_pair(ci),
        "delta_precision_ci_95": _r_pair(boot["delta_precision_ci_95"]),
        "delta_recall_ci_95": _r_pair(boot["delta_recall_ci_95"]),
        "arm_a_precision_boot_95": _r_pair(boot["arm_a_precision_ci_95"]),
        "arm_b_precision_boot_95": _r_pair(boot["arm_b_precision_ci_95"]),
        "winner": _decide_winner(
            ci, arm_a=arm_a, arm_b=arm_b, paired_support=paired_support, buggy_prs=buggy_prs, min_support=min_support
        ),
    }
    if clusters is not None:
        block["clusters"] = clusters
    return block


def _score_pairwise_rows(
    rows: Sequence[Mapping[str, Any]], *, arm_a: str, arm_b: str,
    denominator_scope: str, scoring_config: Mapping[str, Any],
) -> Dict[str, Any]:
    """Compute complete pairwise metrics, CIs, tests, Pareto, and quietness over PR rows."""
    tp_a, fp_a, dup_a, posted_a = (sum(r[k] for r in rows) for k in ("tp_a", "fp_a", "dup_a", "posted_a"))
    tp_b, fp_b, dup_b, posted_b = (sum(r[k] for r in rows) for k in ("tp_b", "fp_b", "dup_b", "posted_b"))
    union_total, shared, only_a, only_b = (sum(r[k] for r in rows) for k in ("union_tp", "shared_tp", "only_a_tp", "only_b_tp"))

    p_a = (tp_a / float(posted_a)) if posted_a > 0 else 0.0
    p_b = (tp_b / float(posted_b)) if posted_b > 0 else 0.0
    r_a = (tp_a / float(union_total)) if union_total > 0 else 0.0
    r_b = (tp_b / float(union_total)) if union_total > 0 else 0.0
    f1_a, f1_b = compute_f1(p_a, r_a), compute_f1(p_b, r_b)

    boot_n, boot_seed = int(scoring_config["bootstrap_replicates"]), int(scoring_config["bootstrap_seed"])
    boot = _run_bootstrap(rows, n_boot=boot_n, seed=boot_seed, tot_union=union_total)
    perm_p, perm_method = sign_flip_permutation_p(
        [r["only_a_tp"] - r["only_b_tp"] for r in rows],
        seed=boot_seed,
        n_perm=int(scoring_config["permutation_replicates"]),
        seed_offset=int(scoring_config["permutation_seed_offset"]),
    )

    wins = sum(1 for r in rows if r["pareto"] == "win")
    losses = sum(1 for r in rows if r["pareto"] == "loss")
    tie_equal = sum(1 for r in rows if r["pareto"] == "tie_equal")
    tie_tradeoff = sum(1 for r in rows if r["pareto"] == "tie_tradeoff")
    sign_p = binomial_sign_test_p(wins, losses)

    quiet_rows = [r for r in rows if r["union_tp"] == 0]
    quiet_total = len(quiet_rows)
    quiet_a = sum(1 for r in quiet_rows if r["status_a"] == "complete" and r["posted_a"] == 0 and r["judge_errors_a"] == 0)
    quiet_b = sum(1 for r in quiet_rows if r["status_b"] == "complete" and r["posted_b"] == 0 and r["judge_errors_b"] == 0)

    paired_support = sum(1 for r in rows if r["union_tp"] > 0 or r["posted_a"] > 0 or r["posted_b"] > 0)
    buggy_prs = sum(1 for r in rows if r["union_tp"] > 0)
    min_support = int(scoring_config["min_paired_support"])
    ci_df1 = boot["delta_f1_ci_95"]

    hp_n = int(scoring_config["high_precision_bootstrap_replicates"])
    hp_seed = int(scoring_config["high_precision_bootstrap_seed"])
    hp_boot = _run_bootstrap(rows, n_boot=hp_n, seed=hp_seed, tot_union=union_total)
    n_repos, repo_boot = _run_repo_clustered_bootstrap(rows, n_boot=hp_n, seed=hp_seed, tot_union=union_total)

    return {
        "pr_count": len(rows),
        "denominator_scope": denominator_scope,
        "arm_a": _arm_summary(arm_a, tp_a, fp_a, dup_a, posted_a, union_total, p_a, r_a, f1_a, boot, "arm_a"),
        "arm_b": _arm_summary(arm_b, tp_b, fp_b, dup_b, posted_b, union_total, p_b, r_b, f1_b, boot, "arm_b"),
        "union": {"total": union_total, "shared": shared, "arm_a_only": only_a, "arm_b_only": only_b},
        "delta_f1": _r(f1_a - f1_b),
        "delta_f1_ci_95": _r_pair(ci_df1),
        "delta_precision": _r(p_a - p_b),
        "delta_precision_ci_95": _r_pair(boot["delta_precision_ci_95"]),
        "delta_recall": _r(r_a - r_b),
        "delta_recall_ci_95": _r_pair(boot["delta_recall_ci_95"]),
        "recall_p": _r(perm_p, 4),
        "recall_p_method": perm_method,
        "tp_ratio": _r((tp_a / float(tp_b)) if tp_b > 0 else None, 2),
        "pareto": {
            "win": wins, "loss": losses, "tie": tie_equal + tie_tradeoff,
            "tie_equal": tie_equal, "tie_tradeoff": tie_tradeoff, "sign_p": _r_pval(sign_p),
        },
        "quietness": {
            "mutual_zero_bug_prs": quiet_total, "arm_a_quiet": quiet_a, "arm_b_quiet": quiet_b,
            "arm_a_pct": _r(quiet_a / float(quiet_total)) if quiet_total > 0 else None,
            "arm_b_pct": _r(quiet_b / float(quiet_total)) if quiet_total > 0 else None,
        },
        "paired_support_prs": paired_support,
        "winner": _decide_winner(
            ci_df1, arm_a=arm_a, arm_b=arm_b, paired_support=paired_support, buggy_prs=buggy_prs, min_support=min_support
        ),
        "high_precision_bootstrap": _bootstrap_block(
            hp_boot, n_boot=hp_n, seed=hp_seed, arm_a=arm_a, arm_b=arm_b,
            paired_support=paired_support, buggy_prs=buggy_prs, min_support=min_support,
        ),
        "repo_clustered_bootstrap": _bootstrap_block(
            repo_boot, n_boot=hp_n, seed=hp_seed, arm_a=arm_a, arm_b=arm_b,
            paired_support=paired_support, buggy_prs=buggy_prs, min_support=min_support, clusters=n_repos,
        ),
    }


def _build_pairwise_pr_rows(
    paired: Sequence[Mapping[str, Any]], *, arm_a: str, arm_b: str, medium_only: bool, prefer_judge: bool = False
) -> Tuple[List[Dict[str, Any]], int, int]:
    """Construct per-PR counts and Pareto outcomes for one pairwise view."""
    rows: List[Dict[str, Any]] = []
    je_a_total = je_b_total = 0

    for item in paired:
        mpr, lpr = item["manifest"], item["label"]
        rec_a, rec_b = lpr["arms"][arm_a], lpr["arms"][arm_b]
        sa = _summarize_arm_pr_findings(rec_a["findings"], medium_only=medium_only, prefer_judge=prefer_judge)
        sb = _summarize_arm_pr_findings(rec_b["findings"], medium_only=medium_only, prefer_judge=prefer_judge)
        je_a_total += sa["judge_errors"]
        je_b_total += sb["judge_errors"]

        ca, cb = sa["clusters"], sb["clusters"]
        tp_a, tp_b, noise_a, noise_b = len(ca), len(cb), sa["noise"], sb["noise"]
        if tp_a >= tp_b and noise_a <= noise_b and (tp_a > tp_b or noise_a < noise_b):
            pareto = "win"
        elif tp_b >= tp_a and noise_b <= noise_a and (tp_b > tp_a or noise_b < noise_a):
            pareto = "loss"
        elif tp_a == tp_b and noise_a == noise_b:
            pareto = "tie_equal"
        else:
            pareto = "tie_tradeoff"

        rows.append(
            {
                "pr_id": mpr["pr_id"], "repo": mpr["repo"], "pr_number": int(mpr["pr_number"]),
                "stratum": mpr["stratum"], "code_loc": int(mpr["code_loc"]),
                "size_band": size_band_for_loc(int(mpr["code_loc"])),
                "status_a": rec_a["review_status"], "status_b": rec_b["review_status"],
                "latency_a": rec_a["latency_s"],
                "tp_a": tp_a, "fp_a": sa["fp"], "dup_a": sa["dup_tp"], "posted_a": sa["posted"],
                "judge_errors_a": sa["judge_errors"],
                "tp_b": tp_b, "fp_b": sb["fp"], "dup_b": sb["dup_tp"], "posted_b": sb["posted"],
                "judge_errors_b": sb["judge_errors"],
                "union_tp": len(ca | cb), "shared_tp": len(ca & cb),
                "only_a_tp": len(ca - cb), "only_b_tp": len(cb - ca), "pareto": pareto,
            }
        )
    return rows, je_a_total, je_b_total


def _summarize_latency_vals(vals: Sequence[float]) -> Optional[Dict[str, Any]]:
    if not vals:
        return None
    return {"count": len(vals), "median_s": round(statistics.median(vals), 1), "mean_s": round(statistics.fmean(vals), 1)}


def _summarize_slice_compact(rows: Sequence[Mapping[str, Any]], *, arm_a: str, arm_b: str, scope: str) -> Dict[str, Any]:
    tp_a, posted_a = sum(r["tp_a"] for r in rows), sum(r["posted_a"] for r in rows)
    tp_b, posted_b = sum(r["tp_b"] for r in rows), sum(r["posted_b"] for r in rows)
    u = sum(r["union_tp"] for r in rows)
    p_a = (tp_a / float(posted_a)) if posted_a > 0 else 0.0
    p_b = (tp_b / float(posted_b)) if posted_b > 0 else 0.0
    r_a = (tp_a / float(u)) if u > 0 else 0.0
    r_b = (tp_b / float(u)) if u > 0 else 0.0
    f1_a, f1_b = compute_f1(p_a, r_a), compute_f1(p_b, r_b)
    return {
        "pr_count": len(rows), "denominator_scope": scope, "union_total": u,
        "arm_a": {"name": arm_a, "tp": tp_a, "posted": posted_a, "precision": _r(p_a), "recall": _r(r_a), "f1": _r(f1_a)},
        "arm_b": {"name": arm_b, "tp": tp_b, "posted": posted_b, "precision": _r(p_b), "recall": _r(r_b), "f1": _r(f1_b)},
        "delta_f1": _r(f1_a - f1_b),
    }


def _summarize_slices(
    rows_by_view: Mapping[str, Sequence[Mapping[str, Any]]], *, field: str, values: Sequence[str],
    arm_a: str, arm_b: str, scope: str,
) -> Dict[str, Dict[str, Any]]:
    return {
        val: {
            vname: _summarize_slice_compact([r for r in rows_by_view[vname] if r[field] == val], arm_a=arm_a, arm_b=arm_b, scope=scope)
            for vname in VIEW_NAMES
        }
        for val in values
    }


def score_dataset(
    manifest: Mapping[str, Any], labels: Mapping[str, Any], *,
    manifest_sha256: str, labels_sha256: str, scoring_override: Optional[Mapping[str, Any]] = None,
) -> Tuple[Dict[str, Any], Dict[str, Dict[str, List[Dict[str, Any]]]]]:
    """Score all comparisons in one dataset deterministically offline."""
    validate_manifest(manifest)
    validate_labels(labels, manifest=manifest)
    cfg = dict(labels["scoring_config"])
    if scoring_override:
        cfg.update(scoring_override)
    validate_scoring_config(cfg, "scoring_config")

    comparisons_out: Dict[str, Any] = {}
    raw_rows_by_comp: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}

    for comp in labels["comparisons"]:
        cid, arm_a, arm_b = comp["comparison_id"], comp["arm_a"], comp["arm_b"]
        scope = f"pairwise:{arm_a}+{arm_b}"
        paired, excluded, status_counts = _select_paired_cohort(manifest["prs"], comp["prs"], (arm_a, arm_b))

        rows_by_view: Dict[str, List[Dict[str, Any]]] = {}
        je_a_all = je_b_all = 0
        for vname in VIEW_NAMES:
            med_only, pref_judge = _VIEW_SPECS[vname]
            rows_v, je_a, je_b = _build_pairwise_pr_rows(
                paired, arm_a=arm_a, arm_b=arm_b, medium_only=med_only, prefer_judge=pref_judge
            )
            rows_by_view[vname] = rows_v
            if vname == "all_posted":
                je_a_all, je_b_all = je_a, je_b
        raw_rows_by_comp[cid] = rows_by_view

        lat_a = [float(i["label"]["arms"][arm_a]["latency_s"]) for i in paired if i["label"]["arms"][arm_a]["latency_s"] is not None]
        lat_b = [float(i["label"]["arms"][arm_b]["latency_s"]) for i in paired if i["label"]["arms"][arm_b]["latency_s"] is not None]

        comparisons_out[cid] = {
            "arm_a": arm_a, "arm_b": arm_b, "denominator_scope": scope,
            "cohort": {
                "manifest_prs": len(manifest["prs"]), "judged_prs": len(paired), "excluded_prs": excluded,
                "arm_a_status": status_counts[arm_a], "arm_b_status": status_counts[arm_b],
                "arm_a_finding_judge_errors": je_a_all, "arm_b_finding_judge_errors": je_b_all,
                "arm_a_latency": _summarize_latency_vals(lat_a), "arm_b_latency": _summarize_latency_vals(lat_b),
            },
            "views": {
                vname: _score_pairwise_rows(
                    rows_by_view[vname], arm_a=arm_a, arm_b=arm_b, denominator_scope=scope, scoring_config=cfg
                )
                for vname in VIEW_NAMES
            },
            "by_stratum": _summarize_slices(rows_by_view, field="stratum", values=STRATA_ORDER, arm_a=arm_a, arm_b=arm_b, scope=scope),
            "by_size_band": _summarize_slices(rows_by_view, field="size_band", values=SIZE_BANDS, arm_a=arm_a, arm_b=arm_b, scope=scope),
        }

    result_doc: Dict[str, Any] = {
        "schema_version": RESULTS_SCHEMA_VERSION, "dataset_id": manifest["dataset_id"],
        "display_name": manifest["display_name"], "sensor_engine_version": labels["sensor_engine_version"],
        "manifest_sha256": manifest_sha256, "labels_sha256": labels_sha256,
        "scoring_config": cfg, "comparisons": comparisons_out,
    }
    validate_results(result_doc)
    return result_doc, raw_rows_by_comp


def build_blended_rollup(
    dataset_results: Sequence[Tuple[Dict[str, Any], Dict[str, Dict[str, List[Dict[str, Any]]]]]]
) -> Dict[str, Any]:
    """Compute micro-averaged blended rollup over all datasets currently present in manifests/."""
    if not dataset_results:
        raise ValueError("Cannot build rollup from empty dataset list")

    sorted_items = sorted(dataset_results, key=lambda pair: pair[0]["dataset_id"])
    datasets = [res["dataset_id"] for res, _ in sorted_items]
    dataset_hashes = {
        res["dataset_id"]: {"manifest_sha256": res["manifest_sha256"], "labels_sha256": res["labels_sha256"]}
        for res, _ in sorted_items
    }
    scoring_config = sorted_items[0][0]["scoring_config"]
    for res, _ in sorted_items[1:]:
        if res["scoring_config"] != scoring_config:
            raise ValueError(f"Inconsistent scoring_config in {res['dataset_id']} vs {datasets[0]}")
    engine_versions = {res["dataset_id"]: res["sensor_engine_version"] for res, _ in sorted_items}
    unique_versions = sorted(set(engine_versions.values()))
    engine_version = unique_versions[0] if len(unique_versions) == 1 else "mixed"

    mode_names: List[str] = []
    total_manifest_prs = 0
    for res, _ in sorted_items:
        total_manifest_prs += int(next(iter(res["comparisons"].values()))["cohort"]["manifest_prs"])
        for comp in res["comparisons"].values():
            if comp["arm_a"] not in mode_names:
                mode_names.append(comp["arm_a"])

    modes_out: Dict[str, Any] = {}
    for mode in mode_names:
        pooled_rows: Dict[str, List[Dict[str, Any]]] = {v: [] for v in VIEW_NAMES}
        stat_record = {v: {"wins": 0, "losses": 0, "ties": 0} for v in VIEW_NAMES}
        status_a = {"complete": 0, "partial": 0, "failed": 0}
        status_b = {"complete": 0, "partial": 0, "failed": 0}
        excluded_total = je_a_total = je_b_total = 0

        for res, raw_rows in sorted_items:
            ds_id = res["dataset_id"]
            for cid, comp in res["comparisons"].items():
                if comp["arm_a"] != mode:
                    continue
                cohort = comp["cohort"]
                excluded_total += len(cohort["excluded_prs"])
                je_a_total += int(cohort["arm_a_finding_judge_errors"])
                je_b_total += int(cohort["arm_b_finding_judge_errors"])
                for k in ("complete", "partial", "failed"):
                    status_a[k] += int(cohort["arm_a_status"].get(k, 0))
                    status_b[k] += int(cohort["arm_b_status"].get(k, 0))
                for vname in VIEW_NAMES:
                    w = comp["views"][vname]["winner"]
                    stat_record[vname]["wins" if w == mode else "losses" if w == comp["arm_b"] else "ties"] += 1
                    for r in raw_rows[cid][vname]:
                        pooled_rows[vname].append({**r, "pr_id": f"{ds_id}::{r['pr_id']}"})

        for vname in VIEW_NAMES:
            pooled_rows[vname].sort(key=lambda r: r["pr_id"])

        scope = f"blended_rollup:{mode}+baselines"
        views = {}
        for vname in VIEW_NAMES:
            view = _score_pairwise_rows(
                pooled_rows[vname], arm_a=mode, arm_b="baselines", denominator_scope=scope, scoring_config=scoring_config
            )
            view["dataset_stat_record"] = stat_record[vname]
            views[vname] = view

        lat_vals = [float(r["latency_a"]) for r in pooled_rows["all_posted"] if r.get("latency_a") is not None]
        modes_out[mode] = {
            "denominator_scope": scope,
            "cohort": {
                "manifest_prs": total_manifest_prs, "judged_prs": len(pooled_rows["all_posted"]),
                "excluded_prs_count": excluded_total, "arm_a_status": status_a, "arm_b_status": status_b,
                "arm_a_finding_judge_errors": je_a_total, "arm_b_finding_judge_errors": je_b_total,
                "arm_a_latency": _summarize_latency_vals(lat_vals),
            },
            "views": views,
            "by_stratum": _summarize_slices(pooled_rows, field="stratum", values=STRATA_ORDER, arm_a=mode, arm_b="baselines", scope=scope),
            "by_size_band": _summarize_slices(pooled_rows, field="size_band", values=SIZE_BANDS, arm_a=mode, arm_b="baselines", scope=scope),
        }

    rollup_doc: Dict[str, Any] = {
        "schema_version": ROLLUP_SCHEMA_VERSION, "datasets": datasets, "dataset_hashes": dataset_hashes,
        "total_manifest_prs": total_manifest_prs, "sensor_engine_version": engine_version,
        "sensor_engine_versions": engine_versions, "scoring_config": scoring_config, "modes": modes_out,
    }
    validate_rollup(rollup_doc)
    return rollup_doc


def rollup_filename(total_manifest_prs: int) -> str:
    """Return canonical blended rollup filename (e.g. blended-240.json)."""
    return f"blended-{total_manifest_prs}.json"


def _short_mode(arm: str) -> str:
    return "Deep" if "deep" in arm else ("Std" if "standard" in arm else arm[:8])


def _short_verdict(winner: str, arm_a: str) -> str:
    if winner == arm_a:
        return f"{_short_mode(arm_a)} Win"
    return "Tie" if winner == "tie/inconclusive" else ("Low-N" if winner == "tie/insufficient_support" else f"{winner} Win")


def _fmt_p(p: Optional[float]) -> str:
    return "n/a" if p is None else ("<.0001" if p < 1e-4 else f"{p:.4f}".lstrip("0"))


def _fmt_ci(ci: Optional[Sequence[float]], *, pct: bool = False, compact: bool = False) -> str:
    if not ci:
        return "n/a"
    if pct:
        return f"[{ci[0]*100:.1f}%, {ci[1]*100:.1f}%]"
    sep = "," if compact else ", "
    return f"[{ci[0]:+.3f}{sep}{ci[1]:+.3f}]"


def _render_aligned_table(
    headers: Sequence[str], rows: Sequence[Sequence[str]], right_align: Sequence[int], *, sep: str = " "
) -> str:
    widths = [max([len(h)] + [len(r[i]) for r in rows]) for i, h in enumerate(headers)]
    rset = set(right_align)
    fmt = lambda cells: sep.join(c.rjust(widths[i]) if i in rset else c.ljust(widths[i]) for i, c in enumerate(cells)).rstrip()
    return "\n".join([fmt(headers), sep.join("-" * w for w in widths), *(fmt(r) for r in rows)])


def _cohort_footer(label: str, cohort: Mapping[str, Any]) -> str:
    st = cohort["arm_a_status"]
    excl = cohort["excluded_prs_count"] if "excluded_prs_count" in cohort else len(cohort["excluded_prs"])
    lat = cohort.get("arm_a_latency")
    lat_s = f"{lat['median_s']:.1f}s" if lat else "n/a"
    return (
        f"  {label}: PRs={cohort['judged_prs']}/{cohort['manifest_prs']} (excl={excl}) "
        f"| Status={st['complete']}C/{st['partial']}P/{st['failed']}F "
        f"| JE={cohort['arm_a_finding_judge_errors']}/{cohort['arm_b_finding_judge_errors']} | Median latency={lat_s}"
    )


def _selected_views(view_filter: str) -> Tuple[str, ...]:
    return VIEW_NAMES if view_filter == "all" else (view_filter,)


def _matches_comp(cid: str, arm_a: str, comp_filter: Optional[str]) -> bool:
    if not comp_filter:
        return True
    low = comp_filter.lower()
    return (
        cid == comp_filter or arm_a == comp_filter
        or (low == "deep" and "deep" in arm_a)
        or (low in ("std", "standard") and "standard" in arm_a)
    )


def _format_summary_table(
    title: str, items: Sequence[Tuple[str, str, Mapping[str, Any]]], *,
    is_rollup: bool, view_filter: str, comp_filter: Optional[str],
) -> str:
    last_col = "Sets" if is_rollup else "Verdict"
    headers = ("Mode", "View", "A TP/P (%)", "B TP/P (%)", "Rec% (U)", "F1 A/B", "dF1 [95% CI]", "W/L/T", last_col)
    rows: List[List[str]] = []
    footers: List[str] = []
    for cid, arm_a, entry in items:
        if not _matches_comp(cid, arm_a, comp_filter):
            continue
        mode_s = _short_mode(arm_a)
        footers.append(_cohort_footer(mode_s, entry["cohort"]))
        for vname in _selected_views(view_filter):
            v = entry["views"][vname]
            a, b, u, p = v["arm_a"], v["arm_b"], v["union"], v["pareto"]
            tail = (
                f"{v['dataset_stat_record']['wins']}W/{v['dataset_stat_record']['losses']}L/{v['dataset_stat_record']['ties']}T"
                if is_rollup
                else _short_verdict(v["winner"], arm_a)
            )
            rows.append([
                mode_s, _VIEW_SHORT[vname],
                f"{a['tp']}/{a['posted']} {a['precision']*100:.1f}%",
                f"{b['tp']}/{b['posted']} {b['precision']*100:.1f}%",
                f"{a['recall']*100:.0f}/{b['recall']*100:.0f} ({u['total']})",
                f"{a['f1']:.3f}/{b['f1']:.3f}",
                f"{v['delta_f1']:+.3f} {_fmt_ci(v['delta_f1_ci_95'], compact=True)}",
                f"{p['win']}/{p['loss']}/{p['tie']}", tail,
            ])
    right = (2, 3, 4, 5, 6, 7, 8) if is_rollup else (2, 3, 4, 5, 6, 7)
    return "\n".join([title, _render_aligned_table(headers, rows, right_align=right), *footers]) + "\n"


def _format_summary_markdown(
    title: str, subtitle: Optional[str], items: Sequence[Tuple[str, str, Mapping[str, Any]]], *,
    is_rollup: bool, view_filter: str, comp_filter: Optional[str],
) -> str:
    col0 = "Mode" if is_rollup else "Comparison"
    b_hdr = "Baselines" if is_rollup else "Baseline"
    tail_hdr = "Dataset W/L/T" if is_rollup else "Quietness (A vs B) | Verdict"
    sep_tail = ":---:" if is_rollup else ":---: | :---:"
    lines = [f"## {title}", ""]
    if subtitle:
        lines.extend([subtitle, ""])
    lines.extend([
        f"| {col0} | View | Primary TP/Posted (Prec, Wilson 95%) | {b_hdr} TP/Posted (Prec, Wilson 95%) | Union Recall (U, p) | Union F1 | Δ F1 [PR Boot 95%] | Repo Boot 95% (G) | Pareto W/L/T (sign_p) | {tail_hdr} |",
        f"| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | {sep_tail} |",
    ])
    footers: List[str] = []
    for cid, arm_a, entry in items:
        if not _matches_comp(cid, arm_a, comp_filter):
            continue
        footers.append(_cohort_footer(cid, entry["cohort"]))
        for vname in _selected_views(view_filter):
            v = entry["views"][vname]
            a, b, u, p, q, rb = v["arm_a"], v["arm_b"], v["union"], v["pareto"], v["quietness"], v["repo_clustered_bootstrap"]
            if is_rollup:
                rec = v["dataset_stat_record"]
                tail = f"{rec['wins']}W/{rec['losses']}L/{rec['ties']}T"
            else:
                tail = f"{q['arm_a_quiet']}/{q['mutual_zero_bug_prs']} vs {q['arm_b_quiet']}/{q['mutual_zero_bug_prs']} | `{v['winner']}`"
            lines.append(
                f"| `{cid}` | `{vname}` | "
                f"{a['tp']}/{a['posted']} ({a['precision']*100:.1f}%, {_fmt_ci(a['precision_wilson_95'], pct=True)}) | "
                f"{b['tp']}/{b['posted']} ({b['precision']*100:.1f}%, {_fmt_ci(b['precision_wilson_95'], pct=True)}) | "
                f"{a['recall']*100:.1f}% vs {b['recall']*100:.1f}% (U={u['total']}, p={_fmt_p(v['recall_p'])}) | "
                f"{a['f1']:.3f} vs {b['f1']:.3f} | {v['delta_f1']:+.3f} {_fmt_ci(v['delta_f1_ci_95'])} | "
                f"{_fmt_ci(rb['delta_f1_ci_95'])} (G={rb['clusters']}) | "
                f"{p['win']}/{p['loss']}/{p['tie']} (p={_fmt_p(p['sign_p'])}) | {tail} |"
            )
    if footers:
        lines.extend(["", *footers])
    return "\n".join(lines) + "\n"


def format_dataset_table(result: Mapping[str, Any], *, view_filter: str = "all", comp_filter: Optional[str] = None) -> str:
    """Format dataset results as a compact terminal table (<= 110 columns)."""
    items = [(cid, c["arm_a"], c) for cid, c in result["comparisons"].items()]
    title = f"{result['display_name']} ({result['dataset_id']}) — {result['sensor_engine_version']}"
    return _format_summary_table(title, items, is_rollup=False, view_filter=view_filter, comp_filter=comp_filter)


def _rollup_engine_summary(rollup: Mapping[str, Any]) -> str:
    ev = str(rollup["sensor_engine_version"])
    if ev != "mixed":
        return ev
    counts: Dict[str, int] = {}
    for ver in rollup["sensor_engine_versions"].values():
        counts[ver] = counts.get(ver, 0) + 1
    parts = [f"{ver} ({n})" for ver, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]
    return ", ".join(parts)


def format_rollup_table(rollup: Mapping[str, Any], *, view_filter: str = "all", comp_filter: Optional[str] = None) -> str:
    """Format blended rollup as a compact terminal table (<= 110 columns)."""
    items = [(mode, mode, m) for mode, m in rollup["modes"].items()]
    title = f"Blended Rollup ({rollup['total_manifest_prs']} PRs across {len(rollup['datasets'])} datasets) — {_rollup_engine_summary(rollup)}"
    return _format_summary_table(title, items, is_rollup=True, view_filter=view_filter, comp_filter=comp_filter)


def format_dataset_markdown(result: Mapping[str, Any], *, view_filter: str = "all", comp_filter: Optional[str] = None) -> str:
    """Format a dataset result document as GitHub-flavored Markdown tables."""
    items = [(cid, c["arm_a"], c) for cid, c in result["comparisons"].items()]
    return _format_summary_markdown(
        f"{result['display_name']} (`{result['dataset_id']}`)",
        f"- Engine version: `{result['sensor_engine_version']}`",
        items, is_rollup=False, view_filter=view_filter, comp_filter=comp_filter,
    )


def format_rollup_markdown(rollup: Mapping[str, Any], *, view_filter: str = "all", comp_filter: Optional[str] = None) -> str:
    """Format the blended rollup document as GitHub-flavored Markdown."""
    items = [(mode, mode, m) for mode, m in rollup["modes"].items()]
    ev_summary = _rollup_engine_summary(rollup)
    label = "Engine versions" if rollup["sensor_engine_version"] == "mixed" else "Engine version"
    return _format_summary_markdown(
        f"Blended Rollup ({rollup['total_manifest_prs']} PRs across {', '.join(rollup['datasets'])})",
        f"- {label}: `{ev_summary}`", items, is_rollup=True, view_filter=view_filter, comp_filter=comp_filter,
    )


def format_slices(
    title: str, entries: Sequence[Tuple[str, str, Mapping[str, Any]]], *,
    slice_keys: Sequence[str], view_filter: str, fmt: str,
) -> str:
    vnames = _selected_views(view_filter)
    if fmt == "json":
        payload = {lbl: {sk: {v: data[sk][v] for v in vnames} for sk in slice_keys} for lbl, _, data in entries}
        return canonical_json_bytes(payload).decode("utf-8")
    headers = ("Mode", "View", "Slice", "PRs", "A TP/P", "B TP/P", "U", "F1 A/B", "dF1")
    rows = [
        [
            _short_mode(arm_a), _VIEW_SHORT[vname], sk, str(s["pr_count"]),
            f"{s['arm_a']['tp']}/{s['arm_a']['posted']}", f"{s['arm_b']['tp']}/{s['arm_b']['posted']}",
            str(s["union_total"]), f"{s['arm_a']['f1']:.3f}/{s['arm_b']['f1']:.3f}", f"{s['delta_f1']:+.3f}",
        ]
        for _, arm_a, data in entries for vname in vnames for sk in slice_keys for s in (data[sk][vname],)
    ]
    if fmt == "markdown":
        return "\n".join([
            f"## {title}", "", "| " + " | ".join(headers) + " |",
            "| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |",
            *("| " + " | ".join(r) + " |" for r in rows),
        ]) + "\n"
    return f"{title}\n{_render_aligned_table(headers, rows, right_align=(3, 4, 5, 6, 7, 8), sep='  ')}\n"


def format_per_pr(
    title: str, comp_rows: Sequence[Tuple[str, str, Mapping[str, List[Dict[str, Any]]]]], *,
    view_filter: str, only_losses: bool, fmt: str,
) -> str:
    vnames = ("all_posted",) if view_filter == "all" else (view_filter,)
    if fmt == "json":
        payload = {
            cid: {
                vname: [
                    {**r, "pr_url": f"https://github.com/{r['repo']}/pull/{r['pr_number']}"}
                    for r in rows_by_v[vname] if not only_losses or r["pareto"] == "loss"
                ]
                for vname in vnames
            }
            for cid, _, rows_by_v in comp_rows
        }
        return canonical_json_bytes(payload).decode("utf-8")

    headers = ("Mode", "View", "Stratum", "LOC", "St", "A TP/FP/D", "B TP/FP/D", "S/A/B", "Pareto", "GitHub PR")
    rows = [
        [
            _short_mode(arm_a), _VIEW_SHORT[vname], r["stratum"], str(r["code_loc"]),
            "P" if r["status_a"] == "partial" else "C",
            f"{r['tp_a']}/{r['fp_a']}/{r['dup_a']}", f"{r['tp_b']}/{r['fp_b']}/{r['dup_b']}",
            f"{r['shared_tp']}/{r['only_a_tp']}/{r['only_b_tp']}", r["pareto"],
            f"https://github.com/{r['repo']}/pull/{r['pr_number']}",
        ]
        for _, arm_a, rows_by_v in comp_rows for vname in vnames for r in rows_by_v[vname]
        if not only_losses or r["pareto"] == "loss"
    ]
    if fmt == "markdown":
        return "\n".join([
            f"## {title}", "", "| " + " | ".join(headers) + " |",
            "| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- | :--- |",
            *("| " + " | ".join(r) + " |" for r in rows),
        ]) + "\n"
    if not rows:
        return f"{title}\n(No matching PR rows.)\n"
    return f"{title}\n{_render_aligned_table(headers, rows, right_align=(3, 5, 6, 7), sep='  ')}\n"


def discover_dataset_ids(repo_root: Path) -> List[str]:
    """Return sorted dataset IDs discovered under manifests/*.json."""
    manifests_dir = repo_root / "manifests"
    return sorted(p.stem for p in manifests_dir.glob("*.json")) if manifests_dir.is_dir() else []


def _validate_dataset_id(ds_id: str, repo_root: Path) -> Tuple[Path, Path]:
    if not DATASET_ID_RE.match(ds_id):
        raise ValueError(f"Invalid dataset ID {ds_id!r}")
    manifests_dir, labels_dir = (repo_root / "manifests").resolve(), (repo_root / "labels").resolve()
    mpath, lpath = (manifests_dir / f"{ds_id}.json").resolve(), (labels_dir / f"{ds_id}.json").resolve()
    if mpath.parent != manifests_dir or lpath.parent != labels_dir:
        raise ValueError(f"Unsafe dataset path {ds_id!r}")
    return mpath, lpath


def load_and_score_datasets(
    repo_root: Path, *, dataset_ids: Optional[Sequence[str]] = None, scoring_override: Optional[Mapping[str, Any]] = None
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Dict[str, List[Dict[str, Any]]]]]]:
    """Load, validate, and deterministically score selected datasets without building a rollup."""
    ids = list(dataset_ids) if dataset_ids is not None else discover_dataset_ids(repo_root)
    if not ids:
        raise FileNotFoundError(f"No manifest JSON files found under {repo_root / 'manifests'}")

    results_by_id: Dict[str, Dict[str, Any]] = {}
    raw_by_id: Dict[str, Dict[str, Dict[str, List[Dict[str, Any]]]]] = {}
    for ds_id in ids:
        mpath, lpath = _validate_dataset_id(ds_id, repo_root)
        if not mpath.is_file():
            avail = discover_dataset_ids(repo_root)
            raise FileNotFoundError(f"Missing manifest: {mpath}" + (f" (available: {', '.join(avail)})" if avail else ""))
        if not lpath.is_file():
            raise FileNotFoundError(f"Missing labels: {lpath}")
        res, raw_rows = score_dataset(
            json.loads(mpath.read_text(encoding="utf-8")),
            json.loads(lpath.read_text(encoding="utf-8")),
            manifest_sha256=sha256_file(mpath),
            labels_sha256=sha256_file(lpath),
            scoring_override=scoring_override,
        )
        results_by_id[ds_id], raw_by_id[ds_id] = res, raw_rows
    return results_by_id, raw_by_id


def load_and_score_all(
    repo_root: Path, *, dataset_ids: Optional[Sequence[str]] = None, scoring_override: Optional[Mapping[str, Any]] = None
) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """Load, validate, and deterministically score all (or selected) datasets + blended rollup."""
    results_by_id, raw_by_id = load_and_score_datasets(repo_root, dataset_ids=dataset_ids, scoring_override=scoring_override)
    rollup = build_blended_rollup([(results_by_id[k], raw_by_id[k]) for k in sorted(results_by_id)])
    return results_by_id, rollup


def _verify_frozen_json(
    path: Path, expected_obj: Mapping[str, Any], validator: Callable[[Mapping[str, Any]], None],
    *, label: str, pass_msg: str,
) -> Tuple[bool, str]:
    if not path.is_file():
        return False, f"FAIL {label}: missing frozen results/{path.name}"
    actual_bytes, expected_bytes = path.read_bytes(), canonical_json_bytes(expected_obj)
    try:
        validator(json.loads(actual_bytes.decode("utf-8")))
    except (SchemaValidationError, json.JSONDecodeError, UnicodeDecodeError, ValueError) as exc:
        return False, f"FAIL {label}: invalid JSON or schema: {exc}"
    if actual_bytes != expected_bytes:
        return False, f"FAIL {label}: recomputed results differ from frozen results/{path.name}"
    return True, pass_msg


def verify_repository(repo_root: Path) -> Tuple[bool, List[str]]:
    """Validate every manifest/label/result and assert bit-for-bit reproducibility."""
    messages: List[str] = []
    ok = True
    try:
        ds_ids = discover_dataset_ids(repo_root)
        if not ds_ids:
            return False, [f"ERROR: No datasets found under {repo_root / 'manifests'}"]
        results_by_id, rollup = load_and_score_all(repo_root, dataset_ids=ds_ids)
    except (SchemaValidationError, FileNotFoundError, json.JSONDecodeError, UnicodeDecodeError, ValueError, KeyError) as exc:
        return False, [f"ERROR: Validation/scoring failed: {exc}"]

    results_dir, labels_dir = repo_root / "results", repo_root / "labels"
    rname = rollup_filename(int(rollup["total_manifest_prs"]))
    for folder, expected, label in (
        (results_dir, {f"{d}.json" for d in ds_ids} | {rname}, "result"),
        (labels_dir, {f"{d}.json" for d in ds_ids}, "label"),
    ):
        actual = {p.name for p in folder.glob("*.json")} if folder.is_dir() else set()
        extra = sorted(actual - expected)
        if extra:
            ok = False
            messages.append(f"ERROR: Unexpected {label} file(s) without matching manifest: {extra}")

    for ds_id in ds_ids:
        passed, msg = _verify_frozen_json(
            results_dir / f"{ds_id}.json", results_by_id[ds_id], validate_results, label=ds_id,
            pass_msg=f"PASS {ds_id}: manifest + labels schema valid; results/{ds_id}.json matches bit-for-bit",
        )
        ok = ok and passed
        messages.append(msg)

    passed, msg = _verify_frozen_json(
        results_dir / rname, rollup, validate_rollup, label=rname,
        pass_msg=f"PASS {rname}: {rollup['total_manifest_prs']} PRs across {', '.join(rollup['datasets'])} match bit-for-bit",
    )
    ok = ok and passed
    messages.append(msg)
    return ok, messages


def _emit_display(
    args: argparse.Namespace, *, doc: Mapping[str, Any], is_rollup: bool, title: str,
    entries: Sequence[Tuple[str, str, Mapping[str, Any]]],
    per_pr_rows: Sequence[Tuple[str, str, Mapping[str, List[Dict[str, Any]]]]],
) -> None:
    if args.per_pr:
        sys.stdout.write(format_per_pr(f"{title} — Per-PR Breakdown", per_pr_rows, view_filter=args.view, only_losses=args.only_losses, fmt=args.format))
    elif args.by_stratum or args.by_size_band:
        key = "by_stratum" if args.by_stratum else "by_size_band"
        skeys = STRATA_ORDER if args.by_stratum else SIZE_BANDS
        slice_entries = [(cid, arm_a, e[key]) for cid, arm_a, e in entries if _matches_comp(cid, arm_a, args.comparison)]
        sys.stdout.write(format_slices(f"{title} — {key}", slice_entries, slice_keys=skeys, view_filter=args.view, fmt=args.format))
    elif args.format == "json":
        sys.stdout.write(canonical_json_bytes(doc).decode("utf-8"))
    elif args.format == "markdown":
        fn = format_rollup_markdown if is_rollup else format_dataset_markdown
        sys.stdout.write(fn(doc, view_filter=args.view, comp_filter=args.comparison))
    else:
        fn = format_rollup_table if is_rollup else format_dataset_table
        sys.stdout.write(fn(doc, view_filter=args.view, comp_filter=args.comparison))


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Pure-stdlib offline scorer and bit-for-bit comparison verifier.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--repo-root", type=Path, default=default_repo_root(), help="Repository root containing manifests/, labels/, results/.")

    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--verify", action="store_true", help="Validate all schemas and verify bit-for-bit parity against results/.")
    actions.add_argument("--list-datasets", action="store_true", help="List available dataset IDs under manifests/.")
    actions.add_argument("--dataset", type=str, default=None, help="Score a single dataset ID (e.g. github-copilot).")
    actions.add_argument("--rollup", action="store_true", help="Compute and display the aggregate blended rollup across all datasets.")
    actions.add_argument("--write-results", action="store_true", help="Write deterministically computed JSON results under results/.")

    parser.add_argument("--format", choices=("table", "markdown", "json"), default="table", help="Output format (default: table).")
    parser.add_argument("--view", choices=(*VIEW_NAMES, "all"), default="all", help="Severity view filter (default: all).")
    parser.add_argument("--comparison", type=str, default=None, help="Filter by comparison ID or mode (deep, standard).")
    slices_grp = parser.add_mutually_exclusive_group()
    slices_grp.add_argument("--per-pr", action="store_true", help="Display per-PR outcomes with clickable GitHub PR URLs.")
    slices_grp.add_argument("--by-stratum", action="store_true", help="Display 5-stratum LOC breakdown.")
    slices_grp.add_argument("--by-size-band", action="store_true", help="Display <=900 vs >900 LOC breakdown.")
    parser.add_argument("--only-losses", action="store_true", help="With --per-pr, show only Sensor Pareto losses.")
    parser.add_argument("--bootstrap-replicates", type=int, default=None, help="Override bootstrap replicates (>= 1).")
    parser.add_argument("--bootstrap-seed", type=int, default=None, help="Override bootstrap seed (>= 0).")

    args = parser.parse_args(argv)
    repo_root = args.repo_root.resolve()
    if args.only_losses and (args.by_stratum or args.by_size_band):
        parser.error("--only-losses cannot be combined with --by-stratum or --by-size-band")
    if args.only_losses:
        args.per_pr = True

    override: Dict[str, Any] = {}
    if args.bootstrap_replicates is not None:
        if args.bootstrap_replicates <= 0:
            parser.error("--bootstrap-replicates must be >= 1")
        override["bootstrap_replicates"] = args.bootstrap_replicates
    if args.bootstrap_seed is not None:
        if args.bootstrap_seed < 0:
            parser.error("--bootstrap-seed must be >= 0")
        override["bootstrap_seed"] = args.bootstrap_seed

    if args.list_datasets:
        ds_ids = discover_dataset_ids(repo_root)
        if not ds_ids:
            print(f"ERROR: No datasets found under {repo_root / 'manifests'}", file=sys.stderr)
            return 1
        print("\n".join(ds_ids))
        return 0

    if not (args.dataset is not None or args.rollup) and (args.per_pr or args.by_stratum or args.by_size_band):
        parser.error("--per-pr, --by-stratum, and --by-size-band require --dataset or --rollup")

    if args.write_results:
        if override:
            print("ERROR: --write-results cannot be combined with custom bootstrap overrides.", file=sys.stderr)
            return 2
        try:
            results_by_id, rollup = load_and_score_all(repo_root)
        except (SchemaValidationError, FileNotFoundError, json.JSONDecodeError, ValueError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        results_dir = repo_root / "results"
        results_dir.mkdir(parents=True, exist_ok=True)
        for ds_id, res in results_by_id.items():
            (results_dir / f"{ds_id}.json").write_bytes(canonical_json_bytes(res))
        rname = rollup_filename(int(rollup["total_manifest_prs"]))
        for stale in results_dir.glob("blended-*.json"):
            if stale.name != rname:
                stale.unlink()
        (results_dir / rname).write_bytes(canonical_json_bytes(rollup))
        print(f"Wrote {len(results_by_id)} dataset result file(s) and {rname} under {results_dir.name}/")
        return 0

    if args.dataset is not None:
        if not DATASET_ID_RE.match(args.dataset):
            avail = discover_dataset_ids(repo_root)
            print(f"ERROR: Invalid dataset ID {args.dataset!r}" + (f" (available: {', '.join(avail)})" if avail else ""), file=sys.stderr)
            return 2
        try:
            results_by_id, raw_by_id = load_and_score_datasets(repo_root, dataset_ids=[args.dataset], scoring_override=override or None)
        except (SchemaValidationError, FileNotFoundError, json.JSONDecodeError, ValueError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        res, raw = results_by_id[args.dataset], raw_by_id[args.dataset]
        entries = [(cid, c["arm_a"], c) for cid, c in res["comparisons"].items()]
        per_pr_rows = [(cid, c["arm_a"], raw[cid]) for cid, c in res["comparisons"].items() if _matches_comp(cid, c["arm_a"], args.comparison)]
        _emit_display(args, doc=res, is_rollup=False, title=f"{res['display_name']} ({args.dataset})", entries=entries, per_pr_rows=per_pr_rows)
        return 0

    if args.rollup:
        try:
            results_by_id, raw_by_id = load_and_score_datasets(repo_root, scoring_override=override or None)
            rollup = build_blended_rollup([(results_by_id[k], raw_by_id[k]) for k in sorted(results_by_id)])
        except (SchemaValidationError, FileNotFoundError, json.JSONDecodeError, ValueError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        entries = [(mode, mode, m) for mode, m in rollup["modes"].items()]
        per_pr_rows = []
        for mode in rollup["modes"]:
            if not _matches_comp(mode, mode, args.comparison):
                continue
            merged: Dict[str, List[Dict[str, Any]]] = {v: [] for v in VIEW_NAMES}
            for ds_id in sorted(results_by_id):
                for cid, c in results_by_id[ds_id]["comparisons"].items():
                    if c["arm_a"] == mode:
                        for vname in VIEW_NAMES:
                            merged[vname].extend(raw_by_id[ds_id][cid][vname])
            per_pr_rows.append((mode, mode, merged))
        _emit_display(args, doc=rollup, is_rollup=True, title=f"Blended Rollup ({rollup['total_manifest_prs']} PRs)", entries=entries, per_pr_rows=per_pr_rows)
        return 0

    if override:
        print("ERROR: --verify cannot be combined with custom bootstrap overrides.", file=sys.stderr)
        return 2
    ok, messages = verify_repository(repo_root)
    print("\n".join(messages))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
