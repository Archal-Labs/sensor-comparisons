# Licensing and Technical Notices

These notices apply to `Archal-Labs/sensor-comparisons` (see [`README.md`](README.md) and [`METHODOLOGY.md`](METHODOLOGY.md)).

## 1. Dual-License Scope

This repository is dual-licensed by Archal Labs:

- **Code (`MIT License`, [`LICENSE`](LICENSE)):** Covers Python source code, tests, packaging configuration, and CI workflows in [`sensor_comparisons/`](sensor_comparisons/), [`tests/`](tests/), `.github/`, `.gitignore`, and [`pyproject.toml`](pyproject.toml).
- **Data and Documentation (`CC-BY-4.0`, [`DATA_LICENSE`](DATA_LICENSE)):** Covers [`manifests/`](manifests/), [`labels/`](labels/), [`results/`](results/), [`README.md`](README.md), [`METHODOLOGY.md`](METHODOLOGY.md), [`NOTICE.md`](NOTICE.md), and [`SECURITY.md`](SECURITY.md).

Suggested CC-BY-4.0 attribution: `Archal Labs, "Sensor Code Review Comparisons" (https://github.com/Archal-Labs/sensor-comparisons), licensed under CC-BY-4.0.`

## 2. Anti-Training Firewall

Archal Labs maintains an internal anti-training boundary on comparison artifacts:

- Neither Archal Labs nor the Sensor engineering team uses third-party reviewer outputs, comments, judge verdicts, scores, failure analyses, or derived rubrics to train, fine-tune, or prompt-tune Sensor or any competing model or service.
- Downstream users who inspect these files or fetch upstream public PRs locally are responsible for complying with upstream repository licenses and any applicable third-party service terms.

## 3. Public GitHub API Collection and Privacy

- Pull request coordinates were collected from public repositories through the official GitHub API without HTML scraping or credential sharing.
- This repository is published open access and excludes contributor personal data (author emails, personal profile URLs, raw PR titles and descriptions, and discussion prose), enforced by allowlist validation in [`sensor_comparisons/schema.py`](sensor_comparisons/schema.py) and automated checks in [`tests/test_anti_leak.py`](tests/test_anti_leak.py).
- Archal Labs acknowledges reciprocal competitive benchmarking terms where applicable.

## 4. Nominative Fair-Use Trademark Notice

Third-party company and product names appear in plain text solely to identify the evaluated software:

- **GitHub** and **GitHub Copilot** are trademarks or registered trademarks of **GitHub, Inc.**
- **OpenAI** and **Codex** are trademarks or registered trademarks of **OpenAI OpCo, LLC**.
- **Cursor** and **Bugbot** are trademarks of **Anysphere, Inc.**
- **Cubic** is a trademark of **MRGE, Inc.**
- **CodeRabbit** is a trademark of **CodeRabbit, Inc.**
- **Devin** and **Devin Review** are trademarks of **Cognition AI, Inc.**
- **Greptile** is a product name or trademark of **Tabnam, Inc.** (doing business as Greptile).
- **Qodo** is a product name, trademark, or registered trademark of **Codium Ltd.** and **CodiumAI, Inc.**

Archal Labs is not affiliated with, sponsored by, or endorsed by any of these organizations. No third-party logos, stylized marks, or brand assets are included.

## 5. No Redistribution of Third-Party Code, Diffs, Comments, or Rationales

This repository does not redistribute upstream source code, Git mirrors, PR diffs or patches, PR titles/bodies/discussion comments, raw or blinded third-party review comments, or LLM judge prompts and rationales. Manifests store only public repository slugs, PR numbers, commit and tree SHAs, and diff SHA-256 digests.

If you run the optional local utility [`sensor_comparisons/hydrate.py`](sensor_comparisons/hydrate.py), it fetches public commits directly from the upstream GitHub repositories onto your machine; any locally fetched code remains governed by each upstream repository's own license. To report accidental inclusion of personal data or third-party content, see [`SECURITY.md`](SECURITY.md).
