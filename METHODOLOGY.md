# Sensor Comparisons Methodology

This document describes the sampling protocol, pre-review commit anchoring, blinded open-world judging, offline scoring math, and methodological limits behind the 6 head-to-head comparisons (`180` paired public pull requests) in [`README.md`](README.md). All scoring logic runs offline in pure Python inside [`sensor_comparisons/scorer.py`](sensor_comparisons/scorer.py) against frozen [`manifests/`](manifests/), [`labels/`](labels/), and [`results/`](results/).

---

## 1. Scope, Authorship & What This Repo Verifies

**Conflict-of-interest disclosure:** Archal Labs builds Sensor and designed, funded, and executed these comparisons. Because Archal Labs has a direct commercial interest in Sensor, we publish the full PR coordinate manifests, frozen verdict/cluster tuples, and deterministic scoring code so external engineers can inspect the data, check sensitivity, and challenge assumptions. Readers should weigh this authorship alongside the methodological and statistical limits documented below.

**What offline verification covers vs. what is not shipped:**
- **Verified offline (`--verify`):** Running `python3 -m sensor_comparisons.scorer --verify` validates every JSON schema and reproduces every precision, recall, F1, `Δ F1`, Wilson CI, PR- and repo-clustered bootstrap CI, sign-flip `p`-value, Pareto count, and quietness number exactly against [`results/`](results/) from [`manifests/`](manifests/) and [`labels/`](labels/). Optional local hydration via [`sensor_comparisons/hydrate.py`](sensor_comparisons/hydrate.py) independently fetches public GitHub commits and verifies `base_tree_sha`, `head_tree_sha`, and `diff_sha256`.
- **Not shipped:** Raw or blinded third-party review comments, PR titles/bodies/diffs, upstream source code, LLM judge prompts or rationales, the proprietary Sensor engine, and live baseline re-runs (see [`NOTICE.md`](NOTICE.md) and [`SECURITY.md`](SECURITY.md)). Offline verification therefore confirms scoring arithmetic and commit anchoring, not individual true/false-positive judgment calls.

**Two-sided staleness:** All `360` Sensor reviews (`180` PRs × `2` modes) evaluate frozen Sensor engine commit **`sensor-v1@d2abb0a`** (`2026-12-15`). Baseline reviews reflect public GitHub PR runs during `2026-11-11` to `2026-12-11`. Neither subsequent Sensor releases (including `v4.1`) nor subsequent updates to any evaluated baseline tool have been re-benchmarked on these 180 PRs; live production behavior may differ for every tool.

---

## 2. Sampling, Provenance & Configuration (All 6 Datasets)

Every dataset samples `30` public pull requests merged within one shared 31-day UTC window (**`2026-11-11T00:00:00Z`–`2026-12-11T23:59:59Z`**; both `review_start_at` and `merged_at` fall inside the window for all `180/180` PRs). Each cohort enforces the 5-stratum non-ignored code LOC spread (`40–7,500` LOC; see [`sensor_comparisons/strata.py`](sensor_comparisons/strata.py)): **`5` Small (`40–150`)**, **`9` Medium (`151–500`)**, **`9` Large (`501–1,500`)**, **`5` XL (`1,501–3,500`)**, and **`2` XXL (`3,501–7,500`)**. Across all `180` PRs, `112` fall in `<= 900` LOC and `68` fall in `> 900` LOC. Deterministic diff filters exclude lockfiles, vendored/build artifacts, generated files, binaries, pure docs, mechanical renames, formatter-only churn, and dependency bumps (`4` included PRs have `0` production code LOC because their diffs consisted of infra/test-eligible code under the diff taxonomy). Because micro-averaged F1 weights PRs by bug volume, the `7/30` (`23.3%`) `XL`/`XXL` PRs generate `42%–66%` of union bugs per dataset; sparser cohorts also relaxed repository-maturity star floors to fill `XL`/`XXL` quotas.

> **Disjoint-Cohort Warning:** The 6 datasets share **`0` PRs**, **`0` repositories** (`132` unique repos across `125` unique organizations), and **`0` organizations**. Bug density (`U = 71` on `openai-codex` vs. `U = 128` on `coderabbit`), language mix, and repository configurations differ substantially across cohorts. **Never rank the 6 baseline tools against each other from these tables.**

Each manifest in [`manifests/`](manifests/) records its exact deterministic `selection_seed` in the form `sensor-vs-v1:<bot>:2026-11-11:2026-12-11` (`copilot`, `codex`, `bugbot`, `cubic`, `coderabbit`, `devin`).

| Dataset | Default Baseline Mode | Repos (Max) / Orgs | Active / Silent (`N`) | Configuration & Curation Notes |
| :--- | :--- | :---: | :---: | :--- |
| **`github-copilot`** | GitHub Copilot GA Balanced (`(adaptive)` & Max excluded) | `30 (1)` / `27` | `23 / 7` (`65`) | `12/30` PRs (`12/30` repos) have `.github/copilot-instructions.md` (`14/30` incl. `.github/instructions/`); `19/30` `AGENTS.md`. |
| **`openai-codex`** | OpenAI Codex auto-review default (manual/security excluded) | `18 (2)` / `18` | `10 / 20` (`13`) | `24/30` PRs (`15/18` repos) have `AGENTS.md`; `4/30` `.codex/skills/`; small baseline finding sample (`N = 13`). |
| **`cursor-bugbot`** | Cursor Bugbot default effort (high/max excluded) | `21 (2)` / `19` | `16 / 14` (`28`) | `14/30` explicit default effort, `16/30` `unspecified_default`; `3/30` `.cursor/rules/`, `1/30` `.cursorrules`, `0/30` `BUGBOT.md`. |
| **`cubic`** | Cubic Standard default (`Ultrareview` excluded) | `30 (1)` / `28` | `25 / 5` (`157`) | `2/30` `cubic.yaml`; `6/30` Custom Agent / Team Memory PRs; `1` small-stratum slot replaced via `--keep-existing` (`VictoriaMetrics/VictoriaMetrics#12078`). |
| **`coderabbit`** | CodeRabbit CHILL default English (`ASSERTIVE` excluded) | `21 (2)` / `21` | `23 / 7` (`92`) | `18/30` PRs (`13/21` repos) `.coderabbit.yaml` (`16/30` active); plan mix `21` Advanced / `4` Enterprise / `3` Essentials / `2` blank; `8/30` UI/Org/Central layers; `2/30` blank profiles. |
| **`devin-review`** | Devin Review Standard 2.0 default (Enterprise excluded) | `12 (3)` / `12` | `24 / 6` (`60`) | `8/30` PRs (`5/12` repos) withhold `21` low-severity flags; `15` unconfirmed silent PRs dropped during curation; Dec 8, 2026 platform flag retirement splits cohort `23` pre / `7` post; `3/30` repo-rule findings. |

**Pre-review time-travel & provenance nuances:**
- **Same-commit anchoring:** Both arms review identical pre-review state (`base_sha → head_sha`), rewinding `head_sha` before post-review commits on `146/180` PRs (`81.1%`) and rewinding `base_sha` on `76/180` (`42.2%`), anchored by `base_tree_sha`, `head_tree_sha`, and `diff_sha256`.
- **Force-pushed commits (`33/180`, `18.3%`):** `33` `head_sha` commits (including `10/30` in `github-copilot` and `9/30` in `coderabbit`) were rewritten by post-review force-pushes and are absent from `pr_commits` and `refs/pull/<n>/head`. They hydrate from GitHub while dangling objects remain retained, but could break if upstream repositories garbage-collect or delete history.
- **Post-merge completions (`5/180`, `2.8%`) & start-time fallbacks (`8/180`):** Sampling gated `review_start_at <= merged_at`; on `5` PRs (`thkruz/keeptrack.space#1493`, `getsentry/sentry-python#8349`, `openenv/OpenEnv#1301`, `davila7/claude-code-templates#1518`, `1lck/Lithe-IDEA#2471`), the PR merged while the baseline review was still running (`+1.0s` to `+255.0s` post-merge completion). Separately, `8/180` PRs lacked a separate pending start timestamp and record completion time as `review_start_at`. Both arms still evaluated the exact same commit SHAs on all `180/180` PRs.
- **Config & silent-drop asymmetries:** Because `Sensor v1 @ d2abb0a` did not ingest repository instruction files, committed or server-side rules can favor baselines on repo-specific conventions, whereas `.coderabbit.yaml` `path_filters` (`8/30` PRs) can narrow CodeRabbit's review scope. On `devin-review`, dropping `15` unconfirmed silent candidates (`15 / (15 + 6) = 71.4%` of candidate silent reviews) introduces unquantified two-way selection bias on Devin's active-vs-silent PR mix.

---

## 3. Sensor Modes Evaluated (`v1 Standard` vs. `v1 Deep`)

All Sensor reviews come from frozen commit **`sensor-v1@d2abb0a`** (`2026-12-15`) in two distinct compute tiers:

- **`Sensor v1 Standard` (default-vs-default tier):** Single-pass cross-family ensemble with batched verification. Pooled `N = 180` median wall-clock latency is **`1m 38s`** (`97.8s`; mean `160.2s`; per-dataset medians `1m 23s`–`2m 02s`; `3/180` partial runs). This is the parity tier against single-pass default competitors (`2W / 0L / 4 Inconclusive` on `all_posted` and posted `severity_ge_medium`; `3W / 0L / 3 Inconclusive` on `judge_severity_ge_medium`).
- **`Sensor v1 Deep` (elevated dual-pass tier):** Dual-pass cross-family ensemble with per-claim verification. Pooled `N = 180` median latency is **`3m 07s`** (`187.1s`; mean `305.1s`; per-dataset medians `2m 48s`–`3m 42s`; `7/180` partial runs), with tail runs reaching **`40m 45s`** (`2,445.5s` on `umutxyp/Shroudly#109`, partial), `30m 22s` (`thkruz/keeptrack.space#1493`), and `21m 52s` (`1lck/Lithe-IDEA#2694`). Competitors' higher-effort or paid tiers (Copilot Adaptive/Max, Bugbot High/Max effort, Cubic Ultrareview, CodeRabbit Assertive, Codex Security Review, Devin Enterprise) were **not** evaluated, so `v1 Deep` compares an elevated-compute tier against default-tier baselines.

Per-PR token/dollar cost is not published, and baseline historical wall-clock latencies are omitted (`null`) in [`labels/`](labels/). All scores are reported verbatim from `d2abb0a` without retroactive substitution; neither `v4.1` nor later baseline updates have been re-benchmarked here.

---

## 4. Blinded Judging, Deduplication & Validity Limits

**Two-stage pipeline (`gemini-4-neon`, high-reasoning mode `thinking_level=XHIGH`):**
1. **Stage 1 — Independent per-finding verification:** Each finding is stripped of vendor headers/signatures and verified against the read-only pre-review Git snapshot (`base_sha → head_sha`) with repository file-inspection tools. Verdicts are `tp` (verified concrete bug, security flaw, crash, data-loss/concurrency defect, or broken contract introduced or exposed by the PR), `dup_tp` (verified duplicate of an already-credited bug within the same arm on the same PR), `fp` (factually incorrect claim, pure style/formatting nitpick, speculative refactor, or untouched pre-existing issue), or `judge_error` (`2 / 1,324 = 0.15%` judge runtime failures). Verified bugs (`tp`, `dup_tp`) receive `judge_severity` (`critical`/`high`/`medium`/`low`); `fp` findings receive `judge_severity = null`. Baseline Stage-1 verdicts are reused identically across `v1 Standard` and `v1 Deep` (`415/415` identical).
2. **Stage 2 — Pairwise union clustering (`UB-*`):** Verified true positives from Arm A and Arm B on PR $p$ are grouped into defect clusters (`UB-1`, `UB-2`, …). Shipping opaque 6-field tuples (`finding_id`, `arm`, `severity`, `judge_severity`, `verdict`, `cluster_id`) in [`labels/`](labels/) allows exact offline scoring without redistributing third-party review prose, diffs, or judge rationales ([`NOTICE.md`](NOTICE.md)).

**Within-arm deduplication:** [`sensor_comparisons/scorer.py`](sensor_comparisons/scorer.py) builds each arm's unique bug set over all retained `tp` and `dup_tp` findings with non-null `cluster_id` (so a surviving `dup_tp` promotes cleanly if a severity filter drops its paired `tp`). Extra comments on the same cluster count as noise ($\text{Noise} = \text{FP} + \text{Dup} = \text{Posted} - \text{TP}$).

**Explicit validity limits:**
- **Single LLM judge, no human IRR audit:** All labels come from one model (`gemini-4-neon`) with no published human inter-rater reliability (Cohen's κ) study or second-judge cross-check in v1. Although `gemini-4-neon` is from a different model family than Sensor's review models (reducing direct same-model self-preference), stylistic preference and judge error cannot be ruled out. On identical shared bugs verified independently across arms, exact `judge_severity` agreement was `71.0%` (`76/107` Deep) and `78.5%` (`73/93` Std).
- **Severity anchoring in v1 (`p = 0.0066`):** Although prose severity badges were stripped, the normalized `"severity"` field was passed in the blinded JSON payload. Across `24` unique shared-bug pairs where posted and judged severity both differed, `judge_severity` moved in the direction of `posted` severity in `19/24` pairs (`79.2%`, two-sided sign test `p = 0.0066`), and severity distributions can also leak indirect arm fingerprints. Overall shared-bug disagreements show **no pro-Sensor directional severity bias** (`14` Sensor>Baseline vs. `17` Baseline>Sensor in Deep, `p = 0.72`; `7` vs. `13` in Std, `p = 0.26`). Stripping `"severity"` from judge inputs and publishing a stratified human IRR audit are planned for future iterations.
- **Collapsed `fp` bucket:** Pure nitpicks and valid pre-existing bugs outside the PR diff are grouped with factual false positives under `fp`, penalizing reviewers that surface pre-existing issues or style guidance.

---

## 5. Scoring Metrics, Three Severity Views & Uncertainty

### 5.1 Single-Denominator Pairwise Union F1 & Three Severity Views

Scoring enforces a strict PR inner join (`180/180` paired PRs; `0` excluded PRs; `2` finding-level `judge_error` entries excluded from denominators while keeping all PRs). For retained findings on PR $p$ under view $v$:
$$U_p = C_{A,p}^v \cup C_{B,p}^v, \qquad U = \sum_{p} |U_p|, \qquad P_a = \frac{\text{TP}_a}{\text{Posted}_a}, \qquad R_a = \frac{\text{TP}_a}{U}, \qquad F1_a = \frac{2 P_a R_a}{P_a + R_a}$$
All deltas ($\Delta F1 = F1_A - F1_B$) are computed in IEEE-754 `float64` prior to 3-decimal display rounding.

> **Relative Recall & Denominator Shift:** Union recall $R_a = \text{TP}_a / U$ is **relative to the two-tool union**, not absolute recall over all latent PR bugs. A quiet opponent shrinks $U$ and mechanically raises $R_A$ (Sensor Deep reaches `93.0%` against low-volume Codex `N = 13` vs. `61.4%` against high-volume Cubic `N = 157`). For the same reason, **the exact same frozen baseline comments score higher F1 against `v1 Standard` than against `v1 Deep`** because `v1 Standard` adds fewer Sensor-only bugs to $U$ (e.g., Codex `0.310 → 0.400`, Devin `0.604 → 0.723`, Copilot `0.524 → 0.645`).

[`sensor_comparisons/scorer.py`](sensor_comparisons/scorer.py) computes **three severity views** for every dataset and rollup:
1. **`all_posted` (primary):** Retains all non-judge-error findings, avoiding cross-vendor severity-label distortion (`v1 Standard`: `2W / 0L / 4 Inconclusive`; `v1 Deep`: `5W / 0L / 1 Inconclusive`).
2. **`severity_ge_medium` (posted severity floor):** Filters on vendor self-reported `severity >= medium` (falling back to `judge_severity` only when `"unknown"`, which occurs `0/1,322` times in shipped labels). **Taxonomy distortion warning:** Sensor never tags findings `low` (`58` Deep / `32` Std judge-`low` TPs survive), whereas CodeRabbit's `Critical/Major/Minor/Trivial` taxonomy maps `Minor → low`, dropping **`30` unique verified CodeRabbit bugs — `20` of which the blinded judge rated `medium` or `high`** (including `6` of `8` verified bugs on `gofiber/fiber#4918`, flipping shared `UB-1` to Sensor-only even though the judge rated CodeRabbit `medium` and Sensor `low`). That asymmetry turns CodeRabbit Deep from Inconclusive (`+0.118`) into a nominal `+0.305` win; read posted `severity_ge_medium` as a self-reported-tag view, not a taxonomy-neutral equalizer.
3. **`judge_severity_ge_medium` (symmetric blinded-judge severity view):** Filters all verified bugs (`tp`, `dup_tp`) symmetrically on blinded `judge_severity >= medium`, falling back to posted `severity >= medium` only on `fp` (where `judge_severity` is `null`). Under `judge_severity_ge_medium`, **CodeRabbit Deep remains Inconclusive** (`0.777` vs. `0.689`, **`Δ F1 = +0.087 [-0.061, +0.270]`**; retaining all FPs gives `+0.141 [-0.019, +0.346]`, still Inconclusive — keeping Deep at `5W / 0L / 1 Inconclusive`), while **Cubic Standard flips to a narrow Win** (`0.688` vs. `0.506`, **`Δ F1 = +0.182 [+0.005, +0.411]`**; repo-clustered `[+0.001, +0.411]` — moving Standard to `3W / 0L / 3 Inconclusive`) and **Devin Deep's repo-clustered CI crosses zero** (`[-0.016, +0.349]`, Inconclusive).

### 5.2 Sensitivity & Operational Breakdown (`all_posted`)

| Dataset (`<=900 / >900`) | `<=900` LOC `ΔF1` (`Std / Deep`) | `>900` LOC `ΔF1` (`Std / Deep`) | Quietness `Std` (`S vs B`) | Quietness `Deep` (`S vs B`) | Partials (`S/D`) & JEs | Median Lat. (`Std / Deep`) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`github-copilot`** (`16/14`) | `-0.146` / `+0.053` | `+0.156` / `+0.380` | `6/7` (`85.7%`) vs `4/7` (`57.1%`) | `4/4` (`100%`) vs `2/4` (`50.0%`) | `1 / 3` (`0` JE) | `1m 53s` / `3m 40s` |
| **`openai-codex`** (`18/12`) | `+0.193` / `+0.373` | `+0.680` / `+0.731` | `11/13` (`84.6%`) vs `13/13` (`100%`) | `8/12` (`66.7%`) vs `12/12` (`100%`) | `0 / 2` (`0` JE) | `1m 23s` / `3m 16s` |
| **`cursor-bugbot`** (`19/11`) | `+0.017` / `+0.211` | `+0.478` / `+0.642` | `6/10` (`60.0%`) vs `10/10` (`100%`) | `4/8` (`50.0%`) vs `8/8` (`100%`) | `1 / 0` (`0` JE) | `2m 02s` / `2m 48s` |
| **`cubic`** (`20/10`) | `+0.219` / `+0.417` | `+0.080` / `+0.199` | `8/12` (`66.7%`) vs `3/12` (`25.0%`) | `6/9` (`66.7%`) vs `4/9` (`44.4%`) | `0 / 0` (`1` Std JE) | `1m 30s` / `3m 07s` |
| **`coderabbit`** (`19/11`) | `-0.028` / `+0.214` | `-0.047` / `+0.056` | `5/7` (`71.4%`) vs `6/7` (`85.7%`) | `6/7` (`85.7%`) vs `6/7` (`85.7%`) | `1 / 0` (`1` Std JE) | `1m 43s` / `3m 05s` |
| **`devin-review`** (`20/10`) | `-0.176` / `+0.048` | `+0.187` / `+0.355` | `4/5` (`80.0%`) vs `5/5` (`100%`) | `2/4` (`50.0%`) vs `3/4` (`75.0%`) | `0 / 2` (`0` JE) | `1m 34s` / `3m 42s` |
| **Blended 180** (`112/68`) | **`+0.014`** / `+0.216` | `+0.186` / `+0.340` | `40/54` (`74.1%`) vs `41/54` (`75.9%`) | **`30/44` (`68.2%`) vs `35/44` (`79.5%`)** | **`3 / 7` (`2` Std JE)** | **`1m 38s` / `3m 07s`** |

- **Compact-PR (`<= 900 LOC`) behavior:** On `112/180` compact PRs, `v1 Standard` is essentially flat in aggregate (`Δ F1 = +0.014`; baselines catch `104` vs. `93` TPs) and trails Copilot (`-0.146`), Devin (`-0.176`), and CodeRabbit (`-0.028`); most of Standard's pooled margin comes from `> 900 LOC` PRs (`+0.186`).
- **Clean-PR quietness:** Computed on mutual-zero-bug PRs (`|U_p| = 0`) where `review_status == "complete"` (excluding partial `0/0` runs such as `elodin-sys/elodin#977` from restraint credit). **`Sensor v1 Deep` trails baselines on quietness** (`68.2%` vs. `79.5%` on `all_posted`; `68.2%` vs. `86.4%` on posted `severity_ge_medium`), posting false alarms on clean PRs more often than Codex, Bugbot, and Devin.
- **Partials (`10`) & Std judge-error (`2`) sensitivity:** All `10` partial Sensor runs (`3` Std, `7` Deep; `0` failed) stay in every denominator. Excluding all `10` partial runs yields blended `all_posted` `Δ F1 = +0.289` (Deep) and `+0.133` (Std) with `0` verdict flips; dropping the `40m 45s` partial outlier `umutxyp/Shroudly#109` (`25/87` Copilot Deep TPs) shifts Copilot Deep `+0.285 → +0.231` (`[+0.102, +0.357]`). Both finding-level judge errors occur in `v1 Standard` (`getnao/nao#2824` in `cubic`, `caipe-io/ai-platform-engineering#3157` in `coderabbit`); relabeling either as `fp` or `tp` shifts `Δ F1` by `±0.004–0.007` with `0` verdict flips.

### 5.3 Uncertainty, Clustering & Multiplicity

[`results/`](results/) ships **Wilson 95% score CIs** ($z = 1.95996$), **PR-clustered paired bootstrap 95% CIs** (primary `n_boot = 2,000, seed = 42` plus `high_precision_bootstrap` `B = 10,000, seed = 20261215`; zero-union replicates contribute `0.0` rather than being dropped), **`repo_clustered_bootstrap`** (`B = 10,000, seed = 20261215`, grouping PRs by `repo`), PR-clustered sign-flip permutation `recall_p`, and PR-level Pareto dominance with exact binomial `sign_p`. When a 95% CI spans zero, the outcome is labeled **Inconclusive** (insufficient evidence at `N = 30`, not proof of equivalence).

| Dataset (`G` Repos) | `all_posted ΔF1` (`Std / Deep`) | `Std` Repo `10k` CI (`all`) | `Deep` Repo `10k` CI (`all`) | `Deep` Repo `10k` CI (`judge>=m`) | Precision, LORO & Clustering Notes |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **`github-copilot`** (`30`) | `+0.064` / `+0.285` | `[-0.065, +0.156]` | `[+0.140, +0.396]` | `[+0.105, +0.359]` | `1` PR/repo; `Shroudly#109` is `28.7%` of Deep TPs. |
| **`openai-codex`** (`18`) | `+0.497` / `+0.601` | `[+0.242, +0.717]` | `[+0.368, +0.784]` | `[+0.316, +0.774]` | `N = 13` (`0` FPs): boot collapses to `[100%, 100%]`; Wilson `[77.2%, 100.0%]`. |
| **`cursor-bugbot`** (`21`) | `+0.309` / `+0.491` | `[+0.077, +0.465]` | `[+0.263, +0.622]` | `[+0.217, +0.574]` | `N = 28` (`[68.5%, 94.3%]`); LORO `komoot/photon` flips Std Inconclusive (`[-0.002, +0.449]`). |
| **`cubic`** (`30`) | `+0.115` / `+0.254` | `[-0.029, +0.347]` | `[+0.112, +0.481]` | `[+0.181, +0.538]` | Baseline `DEFF = 3.80`: PR-boot `[25.0%, 56.0%]` is `2.03×` wider than Wilson `[35.8%, 51.1%]`. |
| **`coderabbit`** (`21`) | `-0.040` / `+0.118` | `[-0.197, +0.172]` | `[-0.011, +0.293]` | `[-0.067, +0.326]` | Inconclusive on both `all_posted` and symmetric `judge_severity_ge_medium`. |
| **`devin-review`** (`12`) | `+0.035` / `+0.235` | `[-0.180, +0.182]` | `[+0.035, +0.352]` | **`[-0.016, +0.349]`** | LORO `1lck/Lithe-IDEA` (`47.7%` Deep TPs) flips Deep Inconclusive (`[-0.016, +0.308]`). |
| **Blended 180** (`132`) | `+0.129` / `+0.299` | `[+0.046, +0.220]` | `[+0.218, +0.382]` | `[+0.204, +0.373]` | Volume-weighted micro-pool: Cubic is `37.8%` of baseline findings (`64.5%` of noise). |

- **Wilson vs. clustered precision CIs:** On bursty baselines like `cubic` (`DEFF = 3.80`), i.i.d. Wilson intervals understate precision variance by more than `2×`. Conversely, on zero-FP `openai-codex` (`13/13`), bootstrap precision degenerates to `[100.0%, 100.0%]` — which also makes JSON `delta_precision_ci_95` artificially exclude zero despite Fisher's exact `p = 0.60` (Deep) / `0.33` (Std); use Wilson `[77.2%, 100.0%]` (and `[68.5%, 94.3%]` / `[74.2%, 97.7%]` on low-volume Bugbot `N = 28` / `24`).
- **Single-repo LORO & Pareto divergence:** On `devin-review` (`12` repos), dropping `1lck/Lithe-IDEA` (`43.1%` of union bugs) flips Deep Inconclusive (`+0.142 [-0.016, +0.308]`) and Std negative (`-0.059`), and `12`-repo clustering makes `recall_p` non-significant (`0.0664` `all_posted`) and `judge_severity_ge_medium` Deep Inconclusive (`[-0.016, +0.349]`). On `cursor-bugbot`, dropping `komoot/photon` (`29.9%` of Deep TPs) flips `v1 Standard` `all_posted` Inconclusive (`+0.232`), and PR-level Pareto sign tests are non-significant (`sign_p = 0.6476` Deep, `0.8036` Std) because larger PRs drive micro-F1.
- **Multiplicity across 24 dataset comparisons (`6 × 2 modes × 2 posted/all views`):** Reported 95% CIs are nominal unadjusted intervals. All `15` unadjusted wins survive **Benjamini-Hochberg FDR (`q < 0.05`)**; under stricter **Holm-Bonferroni FWER (`α = 0.05`)**, `11/15` survive under repo clustering while `2` flip under PR clustering (`cursor-bugbot` Std `all_posted` and posted `med+`) and `4` flip under repo clustering (also flipping `devin-review` Deep `all_posted` and posted `med+`).
- **`Blended-180` micro-pooling:** `results/blended-180.json` micro-pools raw counts across the 6 disjoint cohorts (`37.8%` of baseline findings from Cubic vs. `3.1%` from Codex on `all_posted`). Unweighted 6-cohort macro means (`+0.331` Deep / `+0.163` Std `all_posted`) differ from micro-pooled `Blended-180` (`+0.299` / `+0.129`), and the pooled `v1 Standard` win coexists with `4/6` individual Inconclusive datasets (`all_posted`).

---

## 6. Where Sensor Loses or Ties (Inspectable Per-PR)

Across `180` PRs (`all_posted`), Sensor `v1 Standard` suffers `38` PR-level Pareto losses (`70W / 38L / 72T`, missing `184/504 = 36.5%` of verified union bugs) and `v1 Deep` suffers `31` Pareto losses (`86W / 31L / 63T`, missing `170/657 = 25.9%`). One representative same-commit baseline win per dataset (zero raw comments; counts from [`labels/`](labels/)):

| Dataset | PR (`Stratum`, `LOC`) | Mode(s) Lost | Sensor `TP/FP/Dup` | Baseline `TP/FP/Dup` | Outcome (`all_posted`) |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **`github-copilot`** | `nunit/nunit#5613` (`medium`, `306`) | Std & Deep | Std `0/0/0`, Deep `1/0/0` | `2/0/0` | Pareto loss in both modes (`1–2` bugs missed) |
| **`openai-codex`** | `can1357/oh-my-pi#22005` (`small`, `113`) | Deep | Deep `0/0/0` (Std `1/0/0` tie) | `1/0/0` | Deep silent miss & Pareto loss on `small` PR |
| **`cursor-bugbot`** | `Consensys-Incorporated/teku#11728` (`medium`, `302`) | Std & Deep | `0/0/0` (both) | `2/0/0` | Complete silent miss & Pareto loss in both modes |
| **`cubic`** | `openstatusHQ/openstatus#3254` (`xl`, `3,395`) | Std (`all`), Both (`post>=m`) | Std `3/2/1`, Deep `6/0/0` | `8/3/0` (`8/0/0` `post>=m`) | Std Pareto loss (`6` missed); Deep loses `post>=m` (`7` missed) |
| **`coderabbit`** | `gofiber/fiber#4918` (`xl`, `1,970`) | Std & Deep | Std `2/2/0`, Deep `3/1/0` | `8/0/0` | Pareto loss in both modes (`6–7` bugs missed) |
| **`devin-review`** | `harbor-framework/harbor#4762` (`large`, `591`) | Std & Deep | Std `1/4/0`, Deep `2/1/0` | `3/0/0` | Pareto loss in both modes (`2` missed; `4` Std FPs) |

Inspect every loss or full per-PR breakdown (with clickable GitHub PR URLs) offline via:

```bash
python3 -m sensor_comparisons.scorer --per-pr --only-losses --dataset <slug>
python3 -m sensor_comparisons.scorer --per-pr --dataset <slug>
```

---

## 7. Offline Verification & Optional Local Diff Hydration

Requires Python `3.9+` (standard library only; runs offline with no credentials):

```bash
# 1. Verify all 6 dataset schemas and exact score parity against results/*.json + results/blended-180.json
python3 -m sensor_comparisons.scorer --verify

# 2. Inspect any dataset, size-band, 5-stratum, or per-PR view offline
python3 -m sensor_comparisons.scorer --dataset coderabbit --format markdown
python3 -m sensor_comparisons.scorer --dataset coderabbit --view judge_severity_ge_medium
python3 -m sensor_comparisons.scorer --per-pr --only-losses --dataset coderabbit
python3 -m sensor_comparisons.scorer --by-stratum --dataset coderabbit
python3 -m sensor_comparisons.scorer --by-size-band --rollup

# 3. Run the full unit, schema, offline-hydration, and anti-leak test suite
python3 -m unittest discover -s tests -p "test_*.py" -v
```

**Optional local diff hydration ([`sensor_comparisons/hydrate.py`](sensor_comparisons/hydrate.py)):** Using your own local Git client and upstream GitHub access (under each upstream repo's license), you can list PRs offline or hydrate one or all PR diffs and verify `base_tree_sha`, `head_tree_sha`, and `diff_sha256` (`LC_ALL=C git -c core.autocrlf=false -c core.quotePath=false -c diff.algorithm=myers diff --no-ext-diff --no-color --no-renames --full-index --unified=3 <base_sha> <head_sha>`):

```bash
python3 -m sensor_comparisons.hydrate --dataset github-copilot --list-prs
python3 -m sensor_comparisons.hydrate --dataset github-copilot --pr-id nunit_nunit_5613 --out-dir ./hydrated
python3 -m sensor_comparisons.hydrate --dataset github-copilot --out-dir ./hydrated
```
