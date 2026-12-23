# Security Policy

## Reporting a Vulnerability or Sensitive Content Issue

Report the following privately:

- Security vulnerabilities in [`sensor_comparisons/scorer.py`](sensor_comparisons/scorer.py) or [`sensor_comparisons/hydrate.py`](sensor_comparisons/hydrate.py) (such as command injection, path traversal, or unsafe Git handling).
- Accidental inclusion of personal data, credentials, tokens, or third-party source code, diffs, or raw review comments in any tracked file, or content-removal requests.

Use either private channel:

1. **GitHub Security Advisories:** [https://github.com/Archal-Labs/sensor-comparisons/security/advisories/new](https://github.com/Archal-Labs/sensor-comparisons/security/advisories/new)
2. **Email:** `security@sensor.dev`

Include the affected file path or commit SHA and steps to reproduce. We aim to acknowledge reports within 48 hours.

For scoring bugs, math questions, schema issues, or verdict/label challenges, open a public issue at [https://github.com/Archal-Labs/sensor-comparisons/issues](https://github.com/Archal-Labs/sensor-comparisons/issues) instead of a private security advisory (see [`README.md`](README.md#corrections-and-challenges)).

## Operational Safety Boundaries

- [`sensor_comparisons/scorer.py`](sensor_comparisons/scorer.py) (`--verify`) runs offline using only the Python standard library and requires no credentials.
- [`sensor_comparisons/hydrate.py`](sensor_comparisons/hydrate.py) is opt-in and never runs during `--verify` or CI. It validates dataset slugs, `pr_id`, repository names, and remote URL schemes, checks output-directory containment before filesystem writes, disables Git prompts, hooks, and post-fetch remote protocols, and removes partial output if any tree SHA or diff SHA-256 check fails (see [`NOTICE.md`](NOTICE.md)).
