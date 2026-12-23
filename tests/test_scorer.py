"""Synthetic unit tests for sensor_comparisons.scorer and single live --verify check."""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional

from sensor_comparisons.schema import (
    LABELS_SCHEMA_VERSION,
    MANIFEST_SCHEMA_VERSION,
    SchemaValidationError,
)
from sensor_comparisons.scorer import (
    DenominatorMismatchError,
    _select_paired_cohort,
    assert_compatible_denominators,
    binomial_sign_test_p,
    build_blended_rollup,
    canonical_json_bytes,
    compute_f1,
    effective_severity,
    main as scorer_main,
    score_dataset,
    sha256_file,
    sign_flip_permutation_p,
    verify_repository,
    wilson_ci_95,
)
from sensor_comparisons.strata import bucket_code_loc, count_strata

REPO_ROOT = Path(__file__).resolve().parent.parent

DEFAULT_CFG: Dict[str, Any] = {
    "bootstrap_replicates": 200,
    "bootstrap_seed": 42,
    "high_precision_bootstrap_replicates": 200,
    "high_precision_bootstrap_seed": 20261215,
    "permutation_replicates": 1000,
    "permutation_seed_offset": 1009,
    "min_paired_support": 5,
    "cluster_namespace": "pairwise",
}


def _make_manifest(
    pr_ids: List[str],
    *,
    dataset_id: str = "synthetic-set",
    code_locs: Optional[List[int]] = None,
    repos: Optional[List[str]] = None,
) -> Dict[str, Any]:
    prs = []
    for idx, pid in enumerate(pr_ids):
        loc = code_locs[idx] if code_locs else 200
        stratum = bucket_code_loc(loc) or "medium"
        repo = repos[idx] if repos else f"example-org/repo-{idx}"
        prs.append(
            {
                "pr_id": pid,
                "repo": repo,
                "pr_number": idx + 1,
                "base_sha": f"{idx:040x}",
                "head_sha": f"{idx + 1000:040x}",
                "base_tree_sha": f"{idx + 2000:040x}",
                "head_tree_sha": f"{idx + 3000:040x}",
                "diff_sha256": f"{idx + 4000:064x}",
                "stratum": stratum,
                "code_loc": loc,
                "added_lines": loc // 2,
                "removed_lines": loc - (loc // 2),
                "changed_files": 3,
                "language": "Python",
                "merged_at": "2026-11-20T12:00:00Z",
                "review_start_at": "2026-11-20T10:00:00Z",
            }
        )
    return {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "dataset_id": dataset_id,
        "display_name": "Synthetic Baseline",
        "default_mode_disclosed": "default",
        "window_utc": {"start": "2026-11-11T00:00:00Z", "end": "2026-12-11T23:59:59Z"},
        "selection_seed": "synthetic-seed",
        "stratum_quotas": count_strata(prs),
        "diff_hash_spec": "synthetic",
        "caveats": ["Synthetic unit-test cohort."],
        "prs": prs,
    }


def _finding(
    fid: str,
    arm: str,
    verdict: str,
    cluster_id: Optional[str] = None,
    severity: str = "medium",
    judge_severity: Optional[str] = "medium",
) -> Dict[str, Any]:
    return {
        "finding_id": fid,
        "arm": arm,
        "severity": severity,
        "judge_severity": judge_severity,
        "verdict": verdict,
        "cluster_id": cluster_id,
    }


def _arm_rec(
    findings: List[Dict[str, Any]],
    *,
    status: str = "complete",
    latency_s: Optional[float] = 5.0,
    arm_judged: bool = True,
) -> Dict[str, Any]:
    return {
        "arm_judged": arm_judged,
        "review_status": status,
        "latency_s": latency_s,
        "findings": findings,
    }


def _make_labels(
    pr_records: List[Dict[str, Any]],
    *,
    dataset_id: str = "synthetic-set",
    cfg: Optional[Dict[str, Any]] = None,
    engine_version: str = "synthetic-v1",
) -> Dict[str, Any]:
    return {
        "schema_version": LABELS_SCHEMA_VERSION,
        "dataset_id": dataset_id,
        "sensor_engine_version": engine_version,
        "judge_protocol_version": "synthetic-h2h",
        "scoring_config": dict(cfg or DEFAULT_CFG),
        "comparisons": [
            {
                "comparison_id": "a_vs_b",
                "arm_a": "arm_a",
                "arm_b": "arm_b",
                "prs": pr_records,
            }
        ],
    }


def _pr_rec(
    pr_id: str,
    fa: List[Dict[str, Any]],
    fb: List[Dict[str, Any]],
    *,
    status_a: str = "complete",
    status_b: str = "complete",
    judged: bool = True,
    exclude_reason: Optional[str] = None,
    arm_judged_b: bool = True,
) -> Dict[str, Any]:
    return {
        "pr_id": pr_id,
        "judged": judged,
        "exclude_reason": exclude_reason,
        "arms": {
            "arm_a": _arm_rec(fa, status=status_a, latency_s=10.0),
            "arm_b": _arm_rec(fb, status=status_b, latency_s=None, arm_judged=arm_judged_b),
        },
    }


class TestScorerInvariants(unittest.TestCase):
    def test_single_denominator_guard(self) -> None:
        v1 = {"denominator_scope": "pairwise:arm_a+arm_b", "union": {"total": 100}}
        v2 = {"denominator_scope": "pairwise:arm_a+arm_b", "union": {"total": 100}}
        v3 = {"denominator_scope": "pairwise:arm_c+arm_b", "union": {"total": 80}}
        assert_compatible_denominators(v1, v2)
        with self.assertRaises(DenominatorMismatchError):
            assert_compatible_denominators(v1, v3)

    def test_float64_delta_before_rounding(self) -> None:
        f1_a = compute_f1(66 / 74, 66 / 71)
        f1_b = compute_f1(13 / 13, 13 / 71)
        self.assertEqual(round(f1_a, 3), 0.910)
        self.assertEqual(round(f1_b, 3), 0.310)
        self.assertEqual(round(f1_a - f1_b, 3), 0.601)

    def test_severity_views_including_symmetric_judge_severity_ge_medium(self) -> None:
        self.assertEqual(effective_severity({"severity": "unknown", "judge_severity": "high"}), "high")
        self.assertEqual(
            effective_severity({"severity": "low", "judge_severity": "medium"}, prefer_judge=True),
            "medium",
        )
        self.assertEqual(
            effective_severity({"severity": "low", "judge_severity": None}, prefer_judge=True),
            "low",
        )

        # arm_a posts medium (judge=low) on UB-1; arm_b posts low (judge=high) on UB-2 + low FP (judge=None).
        manifest = _make_manifest(["pr_01"])
        labels = _make_labels(
            [
                _pr_rec(
                    "pr_01",
                    [_finding("a1", "arm_a", "tp", "UB-1", severity="medium", judge_severity="low")],
                    [
                        _finding("b1", "arm_b", "tp", "UB-2", severity="low", judge_severity="high"),
                        _finding("b2", "arm_b", "fp", None, severity="low", judge_severity=None),
                    ],
                )
            ]
        )
        res, _ = score_dataset(manifest, labels, manifest_sha256="a" * 64, labels_sha256="b" * 64)
        views = res["comparisons"]["a_vs_b"]["views"]

        # all_posted: both TPs + FP retained
        self.assertEqual(views["all_posted"]["union"]["total"], 2)
        self.assertEqual(views["all_posted"]["arm_b"]["posted"], 2)

        # posted severity_ge_medium: keeps arm_a's posted=medium TP, drops arm_b's posted=low TP & FP
        self.assertEqual(views["severity_ge_medium"]["arm_a"]["tp"], 1)
        self.assertEqual(views["severity_ge_medium"]["arm_b"]["tp"], 0)

        # symmetric judge_severity_ge_medium: drops arm_a's judge=low TP, keeps arm_b's judge=high TP,
        # and drops arm_b's posted=low FP (via fallback since judge_severity is null on FPs)
        v_j = views["judge_severity_ge_medium"]
        self.assertEqual(v_j["arm_a"]["tp"], 0)
        self.assertEqual(v_j["arm_b"]["tp"], 1)
        self.assertEqual(v_j["arm_b"]["fp"], 0)
        self.assertEqual(v_j["union"]["total"], 1)

    def test_duplicate_tp_reconciliation_and_m7_dup_promotion_under_filter(self) -> None:
        # 5 duplicate hits on UB-1 + 1 FP -> TP=1, Dup=4, FP=1, Posted=6
        # Plus M7: on pr_02, tp is low and dup_tp twin is medium -> under sev>=med, dup_tp promotes to TP=1!
        manifest = _make_manifest(["pr_01", "pr_02"])
        labels = _make_labels(
            [
                _pr_rec(
                    "pr_01",
                    [
                        _finding("a1", "arm_a", "tp", "UB-1"),
                        _finding("a2", "arm_a", "tp", "UB-1"),
                        _finding("a3", "arm_a", "tp", "UB-1"),
                        _finding("a4", "arm_a", "dup_tp", "UB-1"),
                        _finding("a5", "arm_a", "dup_tp", "UB-1"),
                        _finding("a6", "arm_a", "fp", None, judge_severity=None),
                    ],
                    [_finding("b1", "arm_b", "tp", "UB-1")],
                ),
                _pr_rec(
                    "pr_02",
                    [
                        _finding("a1", "arm_a", "tp", "UB-2", severity="low", judge_severity="low"),
                        _finding("a2", "arm_a", "dup_tp", "UB-2", severity="medium", judge_severity="medium"),
                    ],
                    [_finding("b1", "arm_b", "tp", "UB-2", severity="medium", judge_severity="medium")],
                ),
            ]
        )
        res, _ = score_dataset(manifest, labels, manifest_sha256="a" * 64, labels_sha256="b" * 64)
        v_all = res["comparisons"]["a_vs_b"]["views"]["all_posted"]
        v_med = res["comparisons"]["a_vs_b"]["views"]["severity_ge_medium"]

        self.assertEqual(v_all["arm_a"]["tp"], 2)
        self.assertEqual(v_all["arm_a"]["dup_tp"], 5)
        self.assertEqual(v_all["arm_a"]["fp"], 1)
        # Under severity_ge_medium, pr_02's medium dup_tp promotes cleanly to unique TP (dup_tp drops from 5 to 4)!
        self.assertEqual(v_med["arm_a"]["tp"], 2)
        self.assertEqual(v_med["arm_a"]["dup_tp"], 4)
        self.assertEqual(v_med["union"]["shared"], 2)

    def test_m8_partial_quietness_denied_and_m13_low_judge_error_filter(self) -> None:
        # pr_01: arm_a is partial with 0 findings on 0-bug PR -> MUST NOT get quietness credit (M8).
        # pr_02: arm_a is complete with a low-severity judge_error on 0-bug PR -> quiet under sev>=med (M13),
        #        not quiet under all_posted.
        manifest = _make_manifest(["pr_01", "pr_02"])
        labels = _make_labels(
            [
                _pr_rec("pr_01", [], [], status_a="partial", status_b="complete"),
                _pr_rec(
                    "pr_02",
                    [_finding("a1", "arm_a", "judge_error", None, severity="low", judge_severity=None)],
                    [],
                    status_a="complete",
                    status_b="complete",
                ),
            ]
        )
        res, _ = score_dataset(manifest, labels, manifest_sha256="a" * 64, labels_sha256="b" * 64)
        q_all = res["comparisons"]["a_vs_b"]["views"]["all_posted"]["quietness"]
        q_med = res["comparisons"]["a_vs_b"]["views"]["severity_ge_medium"]["quietness"]

        self.assertEqual(q_all["mutual_zero_bug_prs"], 2)
        self.assertEqual(q_all["arm_a_quiet"], 0)
        self.assertEqual(q_all["arm_b_quiet"], 2)

        self.assertEqual(q_med["mutual_zero_bug_prs"], 2)
        self.assertEqual(q_med["arm_a_quiet"], 1)  # pr_02 credited, pr_01 partial still denied!
        self.assertEqual(q_med["arm_b_quiet"], 2)

    def test_zero_union_bootstrap_repo_clusters_and_support_threshold(self) -> None:
        pr_ids = [f"pr_{i:02d}" for i in range(10)]
        # 5 distinct repos (2 PRs per repo) to verify repo_clustered_bootstrap cluster count
        repos = [f"example-org/repo-{i // 2}" for i in range(10)]
        manifest = _make_manifest(pr_ids, repos=repos)
        pr_records = [
            _pr_rec(pid, [_finding("a1", "arm_a", "tp", "UB-1")] if i == 0 else [], [])
            for i, pid in enumerate(pr_ids)
        ]
        res, _ = score_dataset(
            manifest, _make_labels(pr_records), manifest_sha256="a" * 64, labels_sha256="b" * 64
        )
        v = res["comparisons"]["a_vs_b"]["views"]["all_posted"]
        self.assertEqual(v["paired_support_prs"], 1)
        self.assertEqual(v["winner"], "tie/insufficient_support")
        self.assertEqual(v["delta_f1_ci_95"][0], 0.0)
        self.assertEqual(v["repo_clustered_bootstrap"]["clusters"], 5)
        self.assertEqual(v["quietness"]["mutual_zero_bug_prs"], 9)

    def test_strict_inner_join_and_two_granularity_exclusions(self) -> None:
        manifest = _make_manifest(["pr_01", "pr_02", "pr_03", "pr_04"])
        pr_records = [
            _pr_rec(
                "pr_01",
                [_finding("a1", "arm_a", "tp", "UB-1"), _finding("a2", "arm_a", "judge_error", None, judge_severity=None)],
                [_finding("b1", "arm_b", "tp", "UB-1")],
            ),
            _pr_rec("pr_02", [_finding("a1", "arm_a", "tp", "UB-9")], [], judged=False, exclude_reason="judge_timeout", arm_judged_b=False),
            _pr_rec("pr_03", [], [_finding("b1", "arm_b", "tp", "UB-8")], status_a="failed"),
            _pr_rec("pr_04", [], [], judged=False, exclude_reason="missing_upstream"),
        ]
        res, _ = score_dataset(
            manifest, _make_labels(pr_records), manifest_sha256="a" * 64, labels_sha256="b" * 64
        )
        cohort = res["comparisons"]["a_vs_b"]["cohort"]
        self.assertEqual(cohort["manifest_prs"], 4)
        self.assertEqual(cohort["judged_prs"], 1)
        self.assertEqual(cohort["arm_a_finding_judge_errors"], 1)

        # Direct test of _select_paired_cohort missing-record defensive inner join (M4)
        paired, excluded, _ = _select_paired_cohort(manifest["prs"], pr_records[:3], ("arm_a", "arm_b"))
        self.assertEqual(len(paired), 1)
        self.assertEqual(excluded[-1], {"pr_id": "pr_04", "reason": "missing_label_record"})

    def test_wilson_permutation_and_small_sign_p_precision(self) -> None:
        w13 = wilson_ci_95(13, 13)
        self.assertIsNotNone(w13)
        assert w13 is not None
        self.assertEqual([round(x, 3) for x in w13], [0.772, 1.0])
        self.assertIsNone(wilson_ci_95(0, 0))

        p_exact, method_exact = sign_flip_permutation_p([2, 3, 1, 4], seed=42)
        self.assertEqual(method_exact, "exact")
        self.assertAlmostEqual(p_exact, 0.125)

        p_mc, method_mc = sign_flip_permutation_p([5] * 20, seed=42, n_perm=1000)
        self.assertEqual(method_mc, "monte_carlo")
        self.assertAlmostEqual(p_mc, 1.0 / 1001.0)

        self.assertEqual(round(binomial_sign_test_p(15, 4), 4), 0.0192)
        # Verify small exact binomial p-values never truncate to 0.0
        p_small = binomial_sign_test_p(86, 31)
        self.assertGreater(p_small, 0.0)
        self.assertAlmostEqual(p_small, 3.681442e-07, places=11)

    def test_rollup_enforces_config_and_tracks_multi_commit_engine_versions(self) -> None:
        # Uniform scoring_config is still strictly enforced; multi-commit cohorts record per-dataset provenance.
        m1 = _make_manifest(["pr_01"], dataset_id="set-one")
        m2 = _make_manifest(["pr_02"], dataset_id="set-two")
        r1, raw1 = score_dataset(
            m1, _make_labels([_pr_rec("pr_01", [], [])], dataset_id="set-one"), manifest_sha256="a" * 64, labels_sha256="b" * 64
        )
        r2_diff_cfg, raw2_diff_cfg = score_dataset(
            m2,
            _make_labels(
                [_pr_rec("pr_02", [], [])],
                dataset_id="set-two",
                cfg={**DEFAULT_CFG, "bootstrap_seed": 99},
            ),
            manifest_sha256="c" * 64,
            labels_sha256="d" * 64,
        )
        with self.assertRaises(ValueError):
            build_blended_rollup([(r1, raw1), (r2_diff_cfg, raw2_diff_cfg)])

        r2_diff_eng, raw2_diff_eng = score_dataset(
            m2,
            _make_labels([_pr_rec("pr_02", [], [])], dataset_id="set-two", engine_version="different-v2"),
            manifest_sha256="c" * 64,
            labels_sha256="d" * 64,
        )
        mixed_rollup = build_blended_rollup([(r1, raw1), (r2_diff_eng, raw2_diff_eng)])
        self.assertEqual(mixed_rollup["sensor_engine_version"], "mixed")
        self.assertEqual(
            mixed_rollup["sensor_engine_versions"],
            {"set-one": "synthetic-v1", "set-two": "different-v2"},
        )

        r2_same_eng, raw2_same_eng = score_dataset(
            m2,
            _make_labels([_pr_rec("pr_02", [], [])], dataset_id="set-two", engine_version="synthetic-v1"),
            manifest_sha256="c" * 64,
            labels_sha256="d" * 64,
        )
        uniform_rollup = build_blended_rollup([(r1, raw1), (r2_same_eng, raw2_same_eng)])
        self.assertEqual(uniform_rollup["sensor_engine_version"], "synthetic-v1")
        self.assertEqual(
            uniform_rollup["sensor_engine_versions"],
            {"set-one": "synthetic-v1", "set-two": "synthetic-v1"},
        )

    def test_synthetic_tamper_and_corrupt_json_detection(self) -> None:
        # Fast (<20ms) synthetic tamper + corrupt-JSON detection (M1, M12, M14b)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for sub in ("manifests", "labels", "results"):
                (root / sub).mkdir()
            manifest = _make_manifest(["pr_01", "pr_02"])
            labels = _make_labels(
                [
                    _pr_rec("pr_01", [_finding("a1", "arm_a", "tp", "UB-1")], []),
                    _pr_rec("pr_02", [], [_finding("b1", "arm_b", "tp", "UB-2")]),
                ]
            )
            mpath = root / "manifests" / "synthetic-set.json"
            lpath = root / "labels" / "synthetic-set.json"
            mpath.write_bytes(canonical_json_bytes(manifest))
            lpath.write_bytes(canonical_json_bytes(labels))

            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = scorer_main(["--repo-root", str(root), "--write-results"])
            self.assertEqual(rc, 0)

            ok, msgs = verify_repository(root)
            self.assertTrue(ok, f"Synthetic verify failed: {msgs}")

            # Tamper result JSON -> caught cleanly
            rpath = root / "results" / "synthetic-set.json"
            doc = json.loads(rpath.read_text(encoding="utf-8"))
            doc["comparisons"]["a_vs_b"]["views"]["all_posted"]["delta_f1"] = 0.999
            rpath.write_bytes(canonical_json_bytes(doc))
            ok_t, msgs_t = verify_repository(root)
            self.assertFalse(ok_t)
            self.assertTrue(any("FAIL synthetic-set" in m for m in msgs_t))

            # Corrupt JSON syntax in results and rollup -> returns (False, [msg]), no traceback (M14b)
            rpath.write_text("{ broken json", encoding="utf-8")
            (root / "results" / "blended-2.json").write_text("{ broken json", encoding="utf-8")
            ok_c, msgs_c = verify_repository(root)
            self.assertFalse(ok_c)
            self.assertTrue(any("invalid JSON" in m for m in msgs_c))

    def test_cli_flags_and_input_validation(self) -> None:
        # Invalid --dataset (traversal or empty) exits 2 cleanly
        for bad_ds in ("", "../../etc"):
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                rc = scorer_main(["--repo-root", str(REPO_ROOT), "--dataset", bad_ds])
            self.assertEqual(rc, 2)

        # Missing dataset exits 1 cleanly (no traceback) and lists available datasets
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = scorer_main(["--repo-root", str(REPO_ROOT), "--dataset", "nonexistent"])
        self.assertEqual(rc, 1)
        self.assertIn("github-copilot", err.getvalue())

        # Invalid --bootstrap-replicates <= 0 exits 2 (M18)
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as cm:
                scorer_main(["--repo-root", str(REPO_ROOT), "--dataset", "github-copilot", "--bootstrap-replicates", "-5"])
            self.assertEqual(cm.exception.code, 2)

        # --write-results with custom bootstrap override rejected with exit 2
        with contextlib.redirect_stderr(io.StringIO()):
            rc = scorer_main(["--repo-root", str(REPO_ROOT), "--write-results", "--bootstrap-replicates", "10"])
        self.assertEqual(rc, 2)

        # --list-datasets & --per-pr --only-losses & --by-stratum work cleanly
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = scorer_main(["--repo-root", str(REPO_ROOT), "--list-datasets"])
        self.assertEqual(rc, 0)
        self.assertIn("coderabbit", out.getvalue())

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = scorer_main([
                "--repo-root", str(REPO_ROOT),
                "--dataset", "openai-codex",
                "--per-pr", "--only-losses", "--comparison", "deep",
                "--bootstrap-replicates", "10",
            ])
        self.assertEqual(rc, 0)
        self.assertIn("https://github.com/can1357/oh-my-pi/pull/22005", out.getvalue())

    def test_live_repository_verify_single_pass(self) -> None:
        # Run live repository verification exactly once with captured stdout (no terminal spam).
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = scorer_main(["--repo-root", str(REPO_ROOT), "--verify"])
        output = buf.getvalue()
        self.assertEqual(rc, 0, f"Live --verify failed:\n{output}")
        self.assertIn("PASS greptile:", output)
        self.assertIn("PASS qodo:", output)
        self.assertIn("PASS blended-240.json", output)


if __name__ == "__main__":
    unittest.main()
