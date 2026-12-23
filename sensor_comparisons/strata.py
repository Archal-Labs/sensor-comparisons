"""Pure-stdlib 5-stratum PR size taxonomy and quota helpers."""

from __future__ import annotations

from typing import Dict, Iterable, Mapping, Optional, Tuple

STRATA_ORDER: Tuple[str, ...] = ("small", "medium", "large", "xl", "xxl")

STRATA_SPEC: Dict[str, Dict[str, int]] = {
    "small": {"min": 40, "max": 150, "quota": 5},
    "medium": {"min": 151, "max": 500, "quota": 9},
    "large": {"min": 501, "max": 1500, "quota": 9},
    "xl": {"min": 1501, "max": 3500, "quota": 5},
    "xxl": {"min": 3501, "max": 7500, "quota": 2},
}

SIZE_BAND_CUTOFF_LOC: int = 900


def bucket_code_loc(code_loc: int) -> Optional[str]:
    """Map non-ignored code LOC to its canonical stratum name, or None if out of bounds."""
    if not isinstance(code_loc, int) or isinstance(code_loc, bool):
        raise TypeError("code_loc must be an int")
    for name in STRATA_ORDER:
        spec = STRATA_SPEC[name]
        if spec["min"] <= code_loc <= spec["max"]:
            return name
    return None


def size_band_for_loc(code_loc: int, cutoff: int = SIZE_BAND_CUTOFF_LOC) -> str:
    """Partition PRs into compact vs. large size bands at the canonical 900-LOC threshold."""
    if not isinstance(code_loc, int) or isinstance(code_loc, bool):
        raise TypeError("code_loc must be an int")
    return "lte_900_loc" if code_loc <= cutoff else "gt_900_loc"


def count_strata(prs: Iterable[Mapping[str, object]]) -> Dict[str, int]:
    """Count PRs per canonical stratum."""
    counts = {name: 0 for name in STRATA_ORDER}
    for pr in prs:
        stratum = str(pr.get("stratum", ""))
        if stratum in counts:
            counts[stratum] += 1
    return counts


def validate_stratum_quotas(
    prs: Iterable[Mapping[str, object]],
    expected_quotas: Optional[Mapping[str, int]] = None,
) -> Tuple[bool, Dict[str, int]]:
    """Verify PR counts match the expected 5-stratum quotas."""
    target = (
        {k: int(v) for k, v in expected_quotas.items()}
        if expected_quotas is not None
        else {name: STRATA_SPEC[name]["quota"] for name in STRATA_ORDER}
    )
    actual = count_strata(prs)
    return actual == target, actual
