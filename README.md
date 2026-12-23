# Sensor Code Review Comparisons

Sensor is an AI pull-request code reviewer built by Archal Labs. This repository contains eight pairwise comparisons of frozen `Sensor v1` (`d2abb0a` on the initial six cohorts; `a361a8c` on Greptile and Qodo) against eight public GitHub PR reviewers across 240 merged public pull requests (`2026-11-11` to `2026-12-11` UTC, 30 PRs per cohort across five diff-size strata from 40 to 7,500 code LOC).

[Results](#results) · [Verify Offline](#verify-offline) · [Caveats](#key-caveats-and-limitations) · [Methodology](METHODOLOGY.md) · [Notices](NOTICE.md) · [Security](SECURITY.md) · [Issues](https://github.com/Archal-Labs/sensor-comparisons/issues)

> **Authorship & what you can verify:** Archal Labs builds Sensor and designed, ran, and funded these comparisons (`Sensor v1 @ d2abb0a` run `2026-12-15` on the original six cohorts and `Sensor v1 @ a361a8c` run `2026-12-17` on Greptile and Qodo against archived public reviews from `2026-11-11`–`2026-12-11`). Running `--verify` reproduces all scoring math from frozen opaque verdict/cluster tuples ([`labels/`](labels/)) and PR coordinates ([`manifests/`](manifests/)); it does **not** re-run Sensor, the baseline reviewers, or the blinded LLM judge (`gemini-4-neon`). No raw third-party code, diffs, repo mirrors, PR text, review comments, or judge rationales are committed ([`NOTICE.md`](NOTICE.md)). **Do not rank baselines against each other:** the eight 30-PR cohorts are disjoint (0 shared PRs, 0 shared repos across 179 repos / 170 orgs).

## Results

All table values come from [`results/`](results/) (PR-clustered paired bootstrap 95% CIs, `n_boot = 2,000, seed = 42`; cross-checked at `B = 10,000` and repo-clustered in `results/*.json`). Only statistically significant `Δ F1` values (95% CI excluding 0), their winning `F1`, and `Win` are bolded; intervals spanning 0 are reported unbolded as `Inconclusive`. Union recall `Recall (U)` is relative to verified bugs found by either compared arm (`U`).

### 1. Default-vs-Default: Sensor `v1 Standard` vs. Baselines (`all_posted`)

Single-pass default tier (1m 42s pooled median latency) vs. each baseline's default mode (4W / 0L / 4 inconclusive):

| Dataset | Sensor Prec | Baseline Prec | Recall (U) | F1 (S vs B) | Δ F1 [95% CI] | Pareto · Result |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| [GitHub Copilot](results/github-copilot.json) | 89.5% (51/57) | 75.4% (49/65) | 58.6% vs 56.3% (87) | 0.708 vs 0.645 | +0.064 [-0.060, +0.156] | 14/6/10 · Inconclusive |
| [OpenAI Codex](results/openai-codex.json)¹ | 87.3% (48/55) | 100.0% (13/13) | 92.3% vs 25.0% (52) | **0.897** vs 0.400 | **+0.497** [+0.229, +0.700] | 10/3/17 · **Win** |
| [Cursor Bugbot](results/cursor-bugbot.json)¹ | 80.9% (55/68) | 85.7% (24/28) | 80.9% vs 35.3% (68) | **0.809** vs 0.500 | **+0.309** [+0.077, +0.486] | 9/7/14 · **Win** |
| [Cubic](results/cubic.json)² | 85.2% (52/61) | 43.3% (68/157) | 51.5% vs 67.3% (101) | 0.642 vs 0.527 | +0.115 [-0.032, +0.353] | 17/4/9 · Inconclusive |
| [CodeRabbit](results/coderabbit.json)² | 90.8% (59/65) | 78.3% (72/92) | 51.3% vs 62.6% (115) | 0.656 vs 0.696 | -0.040 [-0.183, +0.140] | 9/7/14 · Inconclusive |
| [Devin Review](results/devin-review.json)³ | 85.9% (55/64) | 85.0% (51/60) | 67.9% vs 63.0% (81) | 0.759 vs 0.723 | +0.035 [-0.152, +0.174] | 11/11/8 · Inconclusive |
| [Greptile](results/greptile.json)⁴ | 90.8% (69/76) | 72.1% (31/43) | 85.2% vs 38.3% (81) | **0.879** vs 0.500 | **+0.379** [+0.189, +0.535] | 16/4/10 · **Win** |
| [Qodo](results/qodo.json)⁵ | 95.9% (71/74) | 53.5% (46/86) | 79.8% vs 51.7% (89) | **0.871** vs 0.526 | **+0.345** [+0.221, +0.464] | 18/3/9 · **Win** |
| **[Blended (240)](results/blended-240.json)** | 88.5% (460/520) | 65.1% (354/544) | 68.2% vs 52.5% (674) | **0.771** vs 0.581 | **+0.189** [+0.118, +0.259] | 104/45/91 · **4W/0L/4 inc.** |

### 2. Dual-Pass: Sensor `v1 Deep` vs. Baselines (`all_posted`)

Elevated dual-pass tier with per-claim verification (2m 58s pooled median, 40m 45s tail) vs. default-mode baselines (7W / 0L / 1 inconclusive; higher-effort rival modes were not run):

| Dataset | Sensor Prec | Baseline Prec | Recall (U) | F1 (S vs B) | Δ F1 [95% CI] | Pareto · Result |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| [GitHub Copilot](results/github-copilot.json) | 93.5% (87/93) | 75.4% (49/65) | 71.3% vs 40.2% (122) | **0.809** vs 0.524 | **+0.285** [+0.137, +0.395] | 15/4/11 · **Win** |
| [OpenAI Codex](results/openai-codex.json)¹ | 89.2% (66/74) | 100.0% (13/13) | 93.0% vs 18.3% (71) | **0.910** vs 0.310 | **+0.601** [+0.351, +0.775] | 13/6/11 · **Win** |
| [Cursor Bugbot](results/cursor-bugbot.json)¹ | 86.1% (87/101) | 85.7% (24/28) | 87.0% vs 24.0% (100) | **0.866** vs 0.375 | **+0.491** [+0.274, +0.646] | 11/8/11 · **Win** |
| [Cubic](results/cubic.json) | 90.7% (78/86) | 43.3% (68/157) | 61.4% vs 53.5% (127) | **0.732** vs 0.479 | **+0.254** [+0.108, +0.479] | 18/3/9 · **Win** |
| [CodeRabbit](results/coderabbit.json) | 95.4% (83/87) | 78.3% (72/92) | 64.8% vs 56.2% (128) | 0.772 vs 0.655 | +0.118 [-0.018, +0.274] | 15/4/11 · Inconclusive |
| [Devin Review](results/devin-review.json)³ | 89.6% (86/96) | 85.0% (51/60) | 78.9% vs 46.8% (109) | **0.839** vs 0.604 | **+0.235** [+0.091, +0.344] | 14/6/10 · **Win** |
| [Greptile](results/greptile.json)⁴ | 91.8% (89/97) | 72.1% (31/43) | 89.9% vs 31.3% (99) | **0.908** vs 0.437 | **+0.472** [+0.319, +0.590] | 16/1/13 · **Win** |
| [Qodo](results/qodo.json)⁵ | 94.7% (90/95) | 53.5% (46/86) | 81.8% vs 41.8% (110) | **0.878** vs 0.469 | **+0.409** [+0.281, +0.528] | 18/3/9 · **Win** |
| **[Blended (240)](results/blended-240.json)** | 91.4% (666/729) | 65.1% (354/544) | 76.9% vs 40.9% (866) | **0.835** vs 0.502 | **+0.333** [+0.269, +0.396] | 120/35/85 · **7W/0L/1 inc.** |

### 3. Severity Sensitivity: Symmetric `judge_severity >= medium`

Filters verified bugs symmetrically by blinded `judge_severity >= medium` (using posted `severity` only on false positives, where `judge_severity` is `null`): `v1 Standard` is `5W/0L/3 inc.` (`Cubic` lower bound `+0.005`), and `v1 Deep` remains `7W/0L/1 inc.`.

| Dataset | v1 Std Recall (U) | v1 Std Δ F1 [95% CI] | v1 Deep Recall (U) | v1 Deep Δ F1 [95% CI] |
| :--- | :---: | :---: | :---: | :---: |
| [GitHub Copilot](results/github-copilot.json) | 57.3% vs 57.3% (82) | +0.034 [-0.123, +0.144] · Inconclusive | 69.3% vs 41.2% (114) | **+0.254** [+0.102, +0.359] · **Win** |
| [OpenAI Codex](results/openai-codex.json)¹ | 93.5% vs 26.1% (46) | **+0.482** [+0.227, +0.696] · **Win** | 93.3% vs 20.0% (60) | **+0.570** [+0.313, +0.760] · **Win** |
| [Cursor Bugbot](results/cursor-bugbot.json)¹ | 80.6% vs 37.1% (62) | **+0.271** [+0.064, +0.440] · **Win** | 86.4% vs 26.1% (88) | **+0.447** [+0.240, +0.598] · **Win** |
| [Cubic](results/cubic.json)² | 58.7% vs 60.0% (75) | **+0.182** [+0.005, +0.411] · **Win** | 68.0% vs 46.4% (97) | **+0.322** [+0.182, +0.538] · **Win** |
| [CodeRabbit](results/coderabbit.json)² | 53.5% vs 61.6% (99) | -0.069 [-0.228, +0.131] · Inconclusive | 65.8% vs 55.0% (111) | +0.087 [-0.061, +0.270] · Inconclusive |
| [Devin Review](results/devin-review.json)³ | 68.0% vs 64.0% (75) | +0.023 [-0.159, +0.164] · Inconclusive | 79.8% vs 48.5% (99) | **+0.221** [+0.066, +0.326] · **Win** |
| [Greptile](results/greptile.json)⁴ | 84.6% vs 44.6% (65) | **+0.319** [+0.101, +0.508] · **Win** | 88.7% vs 36.2% (80) | **+0.414** [+0.245, +0.546] · **Win** |
| [Qodo](results/qodo.json)⁵ | 81.6% vs 51.3% (76) | **+0.356** [+0.227, +0.513] · **Win** | 84.2% vs 41.1% (95) | **+0.425** [+0.309, +0.555] · **Win** |
| **[Blended (240)](results/blended-240.json)** | 69.8% vs 52.4% (580) | **+0.177** [+0.105, +0.247] · **5W/0L/3 inc.** | 78.0% vs 40.9% (744) | **+0.321** [+0.257, +0.381] · **7W/0L/1 inc.** |

Filtering instead on each tool's self-reported posted severity (`severity_ge_medium`) retains 86 Deep / 55 Std Sensor TPs rated `low` by the judge while dropping 20 CodeRabbit `Minor`-tagged TPs rated `medium` or `high` by the judge (30 unique verified bugs total). That taxonomy mismatch flips CodeRabbit `v1 Deep` to a win (`+0.305 [+0.136, +0.509]`); see [`METHODOLOGY.md`](METHODOLOGY.md#51-single-denominator-pairwise-union-f1--three-severity-views) for all three views.

¹ **Small-sample baseline precision (Wilson 95% CIs):** OpenAI Codex (`N=13`, 10 active / 20 silent PRs) `[77.2%, 100.0%]`; Cursor Bugbot (`N=28`, 16 active / 14 silent PRs) `[68.5%, 94.3%]` (`N=24`, `[74.2%, 97.7%]` under posted `med+`).
² **Finding-level judge errors (`v1 Standard` only):** 1 excluded Sensor finding on Cubic and 1 on CodeRabbit (0 in `v1 Deep`); all 30/30 paired PRs remain in each cohort.
³ **Devin Review (12 repos, max 3 PRs/repo):** 8/30 PRs (5/12 repos) note repo-configured suppression of 21 low-severity flags; under 12-repo clustering (`B = 10,000`), `v1 Deep` `judge_severity >= medium` crosses zero (`[-0.016, +0.349]`).
⁴ **Greptile (`sensor-v1@a361a8c`, 30 repos, max 1 PR/repo):** 1 baseline finding-level judge error (`git-bug/git-bug#1791`, reducing scored baseline findings from 44 to 43 across 30/30 PRs); baseline precision Wilson 95% CI `[57.3%, 83.3%]`.
⁵ **Qodo (`sensor-v1@a361a8c`, 17 repos, max 2 PRs/repo):** mixed public bot tier presence (15 free-OSS, 11 commercial, 4 free-OSS with commercial dual-presence; Extended tier excluded); 1 partial review on `v1 Deep` (0 judge errors).

## Verify Offline

Runs offline in ~10-20s on Python 3.9+ using only the standard library (no network access or credentials):

```bash
git clone https://github.com/Archal-Labs/sensor-comparisons.git && cd sensor-comparisons
python3 -m sensor_comparisons.scorer --verify
python3 -m sensor_comparisons.scorer --per-pr --only-losses --dataset github-copilot
python3 -m sensor_comparisons.scorer --by-size-band --rollup
python3 -m unittest discover -s tests -p "test_*.py" -v

# Optional: fetch and SHA-256-verify one public PR diff locally (under the upstream repo's license)
python3 -m sensor_comparisons.hydrate --dataset github-copilot --pr-id nunit_nunit_5613 --out-dir ./hydrated
```

## Key Caveats and Limitations

**Claim-affecting:**
- **Disjoint cohorts & pooled weighting:** The eight 30-PR cohorts share 0 PRs and 0 repos, and identical baseline runs score higher F1 against `v1 Standard` than `v1 Deep` because `U` shrinks. `Blended (240)` pools raw counts (`Cubic` contributes 28.9% of baseline findings and 46.8% of noise; `Qodo` 15.8% and 21.1%), not a cross-tool ranking.
- **Compute asymmetry (`v1 Deep` vs. default baselines):** Every baseline ran in its default mode (higher-effort tiers excluded), so `v1 Standard` (1m 42s median) is the default-vs-default tier while `v1 Deep` (2m 58s median, 40m 45s tail) reflects elevated dual-pass compute.
- **Cohort specifics (CodeRabbit, Devin, Qodo):** CodeRabbit (21 repos) has `.coderabbit.yaml` on 18/30 PRs (13/21 repos, 16 active) and maps `Minor → low` (causing the posted `severity_ge_medium` shift above). Devin Review (12 repos) had 8/30 PRs withholding 21 low-severity flags, 15 unconfirmed silent candidates dropped during curation, and Cognition's `2026-12-08` flag retirement splitting the cohort 23 pre / 7 post. Qodo (17 repos) mixes 15 free-OSS, 11 commercial, and 4 dual-presence PRs across auto-selected Fast/Balanced/Deep/default modes.
- **Two-commit Sensor provenance & staleness:** The original six cohorts ran on `Sensor v1 @ d2abb0a` (`2026-12-15`) and Greptile + Qodo ran on `Sensor v1 @ a361a8c` (`2026-12-17`), which added production reliability updates (reducing reader partials from 9/360 to 0/120; total partials 10/360 to 1/120) with zero default prompt or model changes; none of the eight cohorts were re-run on `v4.1` or newer baseline releases.

**Ordinary limitations** (repo-clustered CIs, LORO sensitivity, and per-PR losses in [`METHODOLOGY.md`](METHODOLOGY.md)):
- **Single LLM judge (`gemini-4-neon`) & severity anchoring:** One automated model produced all verdicts and `UB-*` clusters with no human inter-rater audit in v1, and normalized posted `severity` was passed in judge payloads (`p = 0.0294` anchoring on shared-bug disagreements, with no overall pro-Sensor directional bias).
- **Partial runs & judge errors:** 11/480 Sensor runs were partial (3 Std, 8 Deep; 0 failed; all retained in denominators) and 3 finding-level judge errors occurred (2 Sensor Std on Cubic/CodeRabbit, 1 baseline on Greptile; 0 verdict flips under sensitivity checks).
- **Compact PRs & clean-PR quietness:** On `<= 900 LOC` PRs (150/240), `v1 Standard` is modest overall (`Δ F1 = +0.067`) and trails Copilot, Devin, and CodeRabbit; on mutual-zero-bug PRs, `v1 Deep` is less quiet than baselines under medium+ filters (73.3% vs 83.3% posted `med+`, 72.9% vs 82.9% `judge_severity >= medium`; 73.3% vs 75.0% `all_posted`).

## Repository Layout

| Path | Contents |
| :--- | :--- |
| [`manifests/`](manifests/) | 8 PR coordinate manifests (240 PRs, pre-review commit/tree SHAs, diff SHA-256 digests) |
| [`labels/`](labels/) | 8 opaque verdict and bug-cluster tuple files (no comment text or judge rationales) |
| [`results/`](results/) | 8 dataset score files + [`blended-240.json`](results/blended-240.json) checked by `--verify` |
| [`sensor_comparisons/`](sensor_comparisons/) | Stdlib [`scorer.py`](sensor_comparisons/scorer.py), [`schema.py`](sensor_comparisons/schema.py), [`strata.py`](sensor_comparisons/strata.py), and local [`hydrate.py`](sensor_comparisons/hydrate.py) |
| [`tests/`](tests/) | Scorer, schema, offline hydration, README parity, and leak-hygiene unit tests |
| [`METHODOLOGY.md`](METHODOLOGY.md) | Sampling, judging, three severity views, clustering/LORO, and per-PR loss analysis |
| [`NOTICE.md`](NOTICE.md) | Dual licensing, anti-training policy, GitHub API collection, and nominative trademarks |
| [`SECURITY.md`](SECURITY.md) | Private vulnerability, PII/secret leak, and removal reporting |

## Corrections and Challenges

Open a public issue at [https://github.com/Archal-Labs/sensor-comparisons/issues](https://github.com/Archal-Labs/sensor-comparisons/issues) to challenge any PR eligibility, verdict, cluster assignment, severity mapping, or calculation:

- **PR or baseline-config challenge:** `dataset_id`, `pr_id`, public PR/review URL, and mode or timeline evidence.
- **Verdict, severity, or cluster challenge:** `dataset_id`, `pr_id`, `comparison_id`, `finding_id`, public comment URL, and technical reasoning against `base_sha → head_sha` (summarize instead of pasting verbatim third-party prose).
- **Scorer, schema, or hydration bug:** exact command, file/line, and a minimal repro passing `--verify` and `unittest`.

Confirmed fixes ship as versioned updates with regenerated `results/*.json` (no silent retroactive edits). For security vulnerabilities, PII/secret leaks, or content-removal requests, see [`SECURITY.md`](SECURITY.md).

## License

Code is MIT-licensed ([`LICENSE`](LICENSE)). Manifests, opaque labels, results, and documentation are licensed under CC-BY-4.0 ([`DATA_LICENSE`](DATA_LICENSE)). See [`NOTICE.md`](NOTICE.md) and [`SECURITY.md`](SECURITY.md).
