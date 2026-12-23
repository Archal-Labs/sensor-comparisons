"""Dynamic parity test verifying every README summary table cell against results/*.json."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path
from typing import Dict, List, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
RESULTS_DIR = REPO_ROOT / "results"
README_PATH = REPO_ROOT / "README.md"

EXPECTED_SLUGS: List[str] = [
    "github-copilot",
    "openai-codex",
    "cursor-bugbot",
    "cubic",
    "coderabbit",
    "devin-review",
    "greptile",
    "qodo",
    "blended-240",
]

RESULT_LINK_RE = re.compile(r"\[[^\]]+\]\(results/([a-z0-9-]+)\.json\)")


def _split_row(line: str) -> List[str]:
    stripped = line.strip()
    if not (stripped.startswith("|") and stripped.endswith("|")):
        raise AssertionError(f"Invalid Markdown table row: {line!r}")
    return [cell.strip() for cell in stripped[1:-1].split("|")]


def _parse_section_tables(readme_text: str) -> List[Tuple[str, List[str], List[List[str]]]]:
    """Extract all Markdown tables paired with their nearest preceding heading."""
    lines = readme_text.splitlines()
    tables: List[Tuple[str, List[str], List[List[str]]]] = []
    heading = ""
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("#"):
            heading = line.lstrip("#").strip()
            i += 1
            continue
        if (
            line.strip().startswith("|")
            and i + 1 < len(lines)
            and re.match(r"^\|\s*:?-{3,}", lines[i + 1].strip())
        ):
            headers = _split_row(line)
            i += 2
            rows: List[List[str]] = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(_split_row(lines[i]))
                i += 1
            tables.append((heading, headers, rows))
            continue
        i += 1
    return tables


def _load_view(slug: str, mode: str, view_name: str) -> Dict[str, object]:
    data = json.loads((RESULTS_DIR / f"{slug}.json").read_text(encoding="utf-8"))
    if slug == "blended-240":
        return data["modes"][mode]["views"][view_name]
    matches = [k for k in data["comparisons"] if k.startswith(mode)]
    if len(matches) != 1:
        raise AssertionError(f"Expected 1 comparison for {slug}/{mode}, got {matches}")
    return data["comparisons"][matches[0]]["views"][view_name]


def _fmt_pct(val: float) -> str:
    return f"{val * 100:.1f}%"


def _fmt_delta(val: float) -> str:
    return f"{val:+.3f}"


def _expected_f1_cell(view: Dict[str, object], mode: str) -> str:
    arm_a = view["arm_a"]
    arm_b = view["arm_b"]
    winner = view["winner"]
    a_str = f"{arm_a['f1']:.3f}"
    b_str = f"{arm_b['f1']:.3f}"
    if winner == mode:
        a_str = f"**{a_str}**"
    elif winner not in ("tie/inconclusive", mode):
        b_str = f"**{b_str}**"
    return f"{a_str} vs {b_str}"


def _expected_delta_ci(view: Dict[str, object]) -> str:
    df1 = view["delta_f1"]
    lo, hi = view["delta_f1_ci_95"]
    sig = lo > 0 or hi < 0
    df1_str = f"**{_fmt_delta(df1)}**" if sig else _fmt_delta(df1)
    return f"{df1_str} [{_fmt_delta(lo)}, {_fmt_delta(hi)}]"


def _expected_outcome(slug: str, view: Dict[str, object], mode: str) -> str:
    if slug == "blended-240":
        dsr = view["dataset_stat_record"]
        return f"**{dsr['wins']}W/{dsr['losses']}L/{dsr['ties']} inc.**"
    winner = view["winner"]
    if winner == mode:
        return "**Win**"
    if winner == "tie/inconclusive":
        return "Inconclusive"
    return "**Baseline Win**"


class TestReadmeParity(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.readme_text = README_PATH.read_text(encoding="utf-8")
        cls.tables = _parse_section_tables(cls.readme_text)
        cls.summary_tables = [
            (h, hdr, rows)
            for h, hdr, rows in cls.tables
            if hdr and hdr[0] == "Dataset"
        ]

    def test_table_structure_and_editorial_invariants(self) -> None:
        self.assertEqual(
            len(self.summary_tables),
            3,
            f"Expected 3 summary tables in README.md, found {len(self.summary_tables)}",
        )
        for heading, headers, rows in self.tables:
            self.assertLessEqual(
                len(headers),
                7,
                f"Table under {heading!r} has {len(headers)} columns (> 7)",
            )
        for heading, _headers, rows in self.summary_tables:
            self.assertEqual(len(rows), len(EXPECTED_SLUGS), f"Row count mismatch in {heading!r}")
            for row in rows:
                for cell in row:
                    self.assertNotIn("`", cell, f"Backtick pill found in summary table cell: {cell!r}")
        self.assertNotIn("statistical " + "tie", self.readme_text.lower())

    def _assert_all_posted_table(self, table_index: int, mode: str) -> None:
        heading, headers, rows = self.summary_tables[table_index]
        self.assertEqual(len(headers), 7, f"Expected 7 columns in {heading!r}")
        seen_slugs: List[str] = []

        for row in rows:
            m = RESULT_LINK_RE.search(row[0])
            self.assertIsNotNone(m, f"Missing results/<slug>.json link in {row[0]!r}")
            slug = m.group(1)
            seen_slugs.append(slug)

            view = _load_view(slug, mode, "all_posted")
            arm_a = view["arm_a"]
            arm_b = view["arm_b"]
            union = view["union"]
            pareto = view["pareto"]

            expected_a_prec = f"{_fmt_pct(arm_a['precision'])} ({arm_a['tp']}/{arm_a['posted']})"
            expected_b_prec = f"{_fmt_pct(arm_b['precision'])} ({arm_b['tp']}/{arm_b['posted']})"
            expected_recall = (
                f"{_fmt_pct(arm_a['recall'])} vs {_fmt_pct(arm_b['recall'])} ({union['total']})"
            )
            expected_f1 = _expected_f1_cell(view, mode)
            expected_delta = _expected_delta_ci(view)
            expected_pareto_res = (
                f"{pareto['win']}/{pareto['loss']}/{pareto['tie']} · "
                f"{_expected_outcome(slug, view, mode)}"
            )

            self.assertEqual(row[1], expected_a_prec, f"{heading} [{slug}] Sensor Prec mismatch")
            self.assertEqual(row[2], expected_b_prec, f"{heading} [{slug}] Baseline Prec mismatch")
            self.assertEqual(row[3], expected_recall, f"{heading} [{slug}] Recall (U) mismatch")
            self.assertEqual(row[4], expected_f1, f"{heading} [{slug}] F1 mismatch")
            self.assertEqual(row[5], expected_delta, f"{heading} [{slug}] Δ F1 [95% CI] mismatch")
            self.assertEqual(row[6], expected_pareto_res, f"{heading} [{slug}] Pareto/Result mismatch")

        self.assertEqual(seen_slugs, EXPECTED_SLUGS, f"Dataset order mismatch in {heading!r}")

    def test_table1_v1_standard_all_posted_parity(self) -> None:
        self._assert_all_posted_table(0, "sensor_v1_standard")

    def test_table2_v1_deep_all_posted_parity(self) -> None:
        self._assert_all_posted_table(1, "sensor_v1_deep")

    def test_table3_symmetric_judge_severity_ge_medium_parity(self) -> None:
        heading, headers, rows = self.summary_tables[2]
        self.assertEqual(len(headers), 5, f"Expected 5 columns in {heading!r}")
        seen_slugs: List[str] = []

        for row in rows:
            m = RESULT_LINK_RE.search(row[0])
            self.assertIsNotNone(m, f"Missing results/<slug>.json link in {row[0]!r}")
            slug = m.group(1)
            seen_slugs.append(slug)

            std_view = _load_view(slug, "sensor_v1_standard", "judge_severity_ge_medium")
            deep_view = _load_view(slug, "sensor_v1_deep", "judge_severity_ge_medium")

            for col_idx, (mode, view) in enumerate(
                [("sensor_v1_standard", std_view), ("sensor_v1_deep", deep_view)]
            ):
                recall_col = 1 + col_idx * 2
                delta_col = 2 + col_idx * 2
                arm_a = view["arm_a"]
                arm_b = view["arm_b"]
                union = view["union"]

                expected_recall = (
                    f"{_fmt_pct(arm_a['recall'])} vs {_fmt_pct(arm_b['recall'])} ({union['total']})"
                )
                expected_delta_res = (
                    f"{_expected_delta_ci(view)} · {_expected_outcome(slug, view, mode)}"
                )
                self.assertEqual(
                    row[recall_col],
                    expected_recall,
                    f"{heading} [{slug}/{mode}] Recall (U) mismatch",
                )
                self.assertEqual(
                    row[delta_col],
                    expected_delta_res,
                    f"{heading} [{slug}/{mode}] Δ F1 [95% CI] mismatch",
                )

        self.assertEqual(seen_slugs, EXPECTED_SLUGS, f"Dataset order mismatch in {heading!r}")

    def test_small_sample_wilson_footnotes_match_results(self) -> None:
        codex_view = _load_view("openai-codex", "sensor_v1_standard", "all_posted")
        codex_lo, codex_hi = codex_view["arm_b"]["precision_wilson_95"]
        self.assertIn(f"[{_fmt_pct(codex_lo)}, {_fmt_pct(codex_hi)}]", self.readme_text)

        bugbot_all = _load_view("cursor-bugbot", "sensor_v1_standard", "all_posted")
        b_lo, b_hi = bugbot_all["arm_b"]["precision_wilson_95"]
        self.assertIn(f"[{_fmt_pct(b_lo)}, {_fmt_pct(b_hi)}]", self.readme_text)

        bugbot_med = _load_view("cursor-bugbot", "sensor_v1_standard", "severity_ge_medium")
        bm_lo, bm_hi = bugbot_med["arm_b"]["precision_wilson_95"]
        self.assertIn(f"[{_fmt_pct(bm_lo)}, {_fmt_pct(bm_hi)}]", self.readme_text)

        greptile_all = _load_view("greptile", "sensor_v1_standard", "all_posted")
        g_lo, g_hi = greptile_all["arm_b"]["precision_wilson_95"]
        self.assertIn(f"[{_fmt_pct(g_lo)}, {_fmt_pct(g_hi)}]", self.readme_text)


if __name__ == "__main__":
    unittest.main()
