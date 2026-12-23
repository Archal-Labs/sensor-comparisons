"""Strict schema validation, allowlist, and mutation-regression unit tests."""

from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from sensor_comparisons.schema import (
    SchemaValidationError,
    validate_labels,
    validate_manifest,
    validate_results,
    validate_rollup,
)
from sensor_comparisons.strata import (
    bucket_code_loc,
    size_band_for_loc,
    validate_stratum_quotas,
)
from tests.test_anti_leak import ALLOWED_DATASETS

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestSchemaValidation(unittest.TestCase):
    def test_tracked_manifests_labels_and_results_pass(self) -> None:
        manifest_paths = sorted((REPO_ROOT / "manifests").glob("*.json"))
        self.assertEqual([p.stem for p in manifest_paths], sorted(ALLOWED_DATASETS))
        for mpath in manifest_paths:
            ds_id = mpath.stem
            manifest = json.loads(mpath.read_text(encoding="utf-8"))
            labels = json.loads((REPO_ROOT / "labels" / f"{ds_id}.json").read_text(encoding="utf-8"))
            results = json.loads((REPO_ROOT / "results" / f"{ds_id}.json").read_text(encoding="utf-8"))
            validate_manifest(manifest)
            validate_labels(labels, manifest=manifest)
            validate_results(results)
            ok_quotas, counts = validate_stratum_quotas(manifest["prs"])
            self.assertTrue(ok_quotas, f"Unexpected stratum counts on {ds_id}: {counts}")

        rollup = json.loads((REPO_ROOT / "results" / "blended-240.json").read_text(encoding="utf-8"))
        validate_rollup(rollup)
        self.assertEqual(rollup["sensor_engine_version"], "mixed")
        self.assertEqual(len(rollup["sensor_engine_versions"]), len(ALLOWED_DATASETS))

    def test_manifest_rejects_forbidden_keys_traversal_and_bounds(self) -> None:
        base = json.loads(
            (REPO_ROOT / "manifests" / "github-copilot.json").read_text(encoding="utf-8")
        )
        for bad_key in ("body", "title", "diff", "patch", "email", "author", "paths"):
            mutated = copy.deepcopy(base)
            mutated["prs"][0][bad_key] = "synthetic-forbidden-value"
            with self.assertRaises(SchemaValidationError):
                validate_manifest(mutated)

        # Extra non-allowlisted key
        mutated = copy.deepcopy(base)
        mutated["prs"][0]["unexpected_field"] = 123
        with self.assertRaises(SchemaValidationError):
            validate_manifest(mutated)

        # Local home paths (including file:// URI) and embedded diff headers
        for bad_str in (
            "See /" + "Users" + "/example/local/path",
            "file:///" + "Users" + "/example/local/path",
            "Contact " + "reviewer" + "@" + "example.com",
            "diff " + "--git a/x b/x",
        ):
            mutated = copy.deepcopy(base)
            mutated["caveats"].append(bad_str)
            with self.assertRaises(SchemaValidationError):
                validate_manifest(mutated)

        # Unsafe pr_id path traversal & absolute path (M9)
        for bad_pid in ("../../../../victim", "/abs/path", "foo/bar", "a..b", ".hidden"):
            mutated = copy.deepcopy(base)
            mutated["prs"][0]["pr_id"] = bad_pid
            with self.assertRaises(SchemaValidationError):
                validate_manifest(mutated)

        # Invalid SHA length
        mutated = copy.deepcopy(base)
        mutated["prs"][0]["base_sha"] = "deadbeef"
        with self.assertRaises(SchemaValidationError):
            validate_manifest(mutated)

        # Out-of-bounds code_loc (M15)
        for bad_loc in (0, 5, 999999):
            mutated = copy.deepcopy(base)
            mutated["prs"][0]["code_loc"] = bad_loc
            with self.assertRaises(SchemaValidationError):
                validate_manifest(mutated)

        # Mismatched stratum_quotas (M16)
        mutated = copy.deepcopy(base)
        mutated["stratum_quotas"]["small"] = 999
        with self.assertRaises(SchemaValidationError):
            validate_manifest(mutated)

        # Impossible timestamp ordering / outside window (M16)
        mutated = copy.deepcopy(base)
        mutated["prs"][0]["review_start_at"] = "2099-01-01T00:00:00Z"
        with self.assertRaises(SchemaValidationError):
            validate_manifest(mutated)

    def test_labels_rejects_forbidden_keys_missing_pr_and_bad_cluster_ids(self) -> None:
        manifest = json.loads(
            (REPO_ROOT / "manifests" / "openai-codex.json").read_text(encoding="utf-8")
        )
        base = json.loads(
            (REPO_ROOT / "labels" / "openai-codex.json").read_text(encoding="utf-8")
        )
        target_pr_idx = next(
            i
            for i, p in enumerate(base["comparisons"][0]["prs"])
            if p["arms"]["sensor_v1_deep"]["findings"]
        )
        for bad_key in (
            "comment",
            "rationale",
            "trace",
            "evidence",
            "suggested_fix",
            "file",
            "line",
            "body",
            "title",
        ):
            mutated = copy.deepcopy(base)
            mutated["comparisons"][0]["prs"][target_pr_idx]["arms"]["sensor_v1_deep"][
                "findings"
            ][0][bad_key] = "forbidden"
            with self.assertRaises(SchemaValidationError):
                validate_labels(mutated, manifest=manifest)

        # Arm mismatch inside finding tuple
        mutated = copy.deepcopy(base)
        mutated["comparisons"][0]["prs"][target_pr_idx]["arms"]["sensor_v1_deep"]["findings"][0][
            "arm"
        ] = "openai_codex"
        with self.assertRaises(SchemaValidationError):
            validate_labels(mutated, manifest=manifest)

        # Missing PR breaks 1-to-1 manifest join by default (M4)
        mutated = copy.deepcopy(base)
        mutated["comparisons"][0]["prs"].pop()
        with self.assertRaises(SchemaValidationError):
            validate_labels(mutated, manifest=manifest)

        # dup_tp with null cluster_id (M6a)
        mutated = copy.deepcopy(base)
        f0 = mutated["comparisons"][0]["prs"][target_pr_idx]["arms"]["sensor_v1_deep"]["findings"][0]
        f0["verdict"] = "dup_tp"
        f0["cluster_id"] = None
        with self.assertRaises(SchemaValidationError):
            validate_labels(mutated, manifest=manifest)

        # fp with non-null cluster_id (M6b)
        mutated = copy.deepcopy(base)
        f0 = mutated["comparisons"][0]["prs"][target_pr_idx]["arms"]["sensor_v1_deep"]["findings"][0]
        f0["verdict"] = "fp"
        f0["cluster_id"] = "UB-999"
        with self.assertRaises(SchemaValidationError):
            validate_labels(mutated, manifest=manifest)

    def test_results_and_rollup_reject_unexpected_nested_keys(self) -> None:
        # M17: nested allowlist enforcement on results and rollup
        res = json.loads((REPO_ROOT / "results" / "openai-codex.json").read_text(encoding="utf-8"))
        mutated_res = copy.deepcopy(res)
        first_cid = next(iter(mutated_res["comparisons"]))
        mutated_res["comparisons"][first_cid]["views"]["all_posted"]["rogue_key"] = 1
        with self.assertRaises(SchemaValidationError):
            validate_results(mutated_res)

        rollup = json.loads((REPO_ROOT / "results" / "blended-240.json").read_text(encoding="utf-8"))
        mutated_rol = copy.deepcopy(rollup)
        mutated_rol["modes"]["sensor_v1_deep"]["cohort"]["rogue_key"] = 1
        with self.assertRaises(SchemaValidationError):
            validate_rollup(mutated_rol)

        # Inconsistent sensor_engine_version vs sensor_engine_versions rejected
        bad_ev = copy.deepcopy(rollup)
        bad_ev["sensor_engine_version"] = "sensor-v1@d2abb0a"
        with self.assertRaises(SchemaValidationError):
            validate_rollup(bad_ev)

        missing_ev = copy.deepcopy(rollup)
        missing_ev["sensor_engine_versions"].pop("qodo")
        with self.assertRaises(SchemaValidationError):
            validate_rollup(missing_ev)

    def test_strata_helpers(self) -> None:
        self.assertEqual(bucket_code_loc(40), "small")
        self.assertEqual(bucket_code_loc(151), "medium")
        self.assertEqual(bucket_code_loc(900), "large")
        self.assertEqual(bucket_code_loc(2000), "xl")
        self.assertEqual(bucket_code_loc(5000), "xxl")
        self.assertIsNone(bucket_code_loc(10))
        self.assertIsNone(bucket_code_loc(999999))
        self.assertEqual(size_band_for_loc(900), "lte_900_loc")
        self.assertEqual(size_band_for_loc(901), "gt_900_loc")


if __name__ == "__main__":
    unittest.main()
