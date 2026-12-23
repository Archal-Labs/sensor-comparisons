"""Package entry point forwarding `python3 -m sensor_comparisons` to the scorer CLI."""

from __future__ import annotations

from sensor_comparisons.scorer import main

if __name__ == "__main__":
    raise SystemExit(main())
