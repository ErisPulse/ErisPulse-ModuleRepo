[English](README.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-TW.md) | [日本語](README.ja.md) | [Русский](README.ru.md)

<div align="center">

<img src="https://raw.githubusercontent.com/ErisPulse/ErisPulse/main/.github/assets/ErisPulseLogo.png" width="180" alt="ErisPulse-ModuleRepo" />

# ErisPulse-ModuleRepo

**ErisPulse module marketplace source — publish & discover modules and adapters**

<p>
  <a href="https://github.com/ErisPulse/ErisPulse/blob/main/LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue?style=for-the-badge" alt="License"></a>
  <img src="https://raw.githubusercontent.com/ErisPulse/.github/main/assets/badges/ecosystem.svg" alt="ErisPulse">
</p>

</div>

---

## Install modules

```bash
epsdk list-remote        # browse the registry
epsdk install Weather
```

Installs go through PyPI; version numbers in `packages.json` are synced from PyPI by a daily workflow — this repo only handles listing and discovery.

## Publish a module

1. Finish your module and publish it to PyPI:

   ```bash
   python -m build
   twine upload dist/*
   ```

2. Submit via the [submission issue template](https://github.com/ErisPulse/ErisPulse-ModuleRepo/issues/new?template=module_submission.md): PyPI package name, source repo, category and minimum SDK version.

3. Once approved, it gets merged into `packages.json` and becomes discoverable in the market.

Requirements: follow the ErisPulse development conventions, include docs, no licensing issues. See the [publishing guide](https://www.erisdev.com/#docs/developer-guide/publishing.md) for the full process.

## packages.json

`.github/scripts/packages_lib.py` handles all reads and writes (daily version sync, issue submissions and the web manager share it) to keep the format stable.

Top-level keys: `modules`, `adapters`, `last_updated`, `categories`. Entry order is the market display order: `"featured": true` entries first, the rest alphabetical by name.

| Field | Description |
| --- | --- |
| `package` | PyPI package name, used by the CLI for installation |
| `version` | Version, synced from PyPI by the daily workflow |
| `min_sdk_version` | Minimum SDK version — must be a bare version (e.g. `2.4.6`); operators break the SDK version check. Adapters require at least `2.7.0` |
| `repository` | Source repository URL |
| `official` / `verified` | Officially maintained / manually verified (defaults to verified) |
| `featured` | Pinned to the featured slot with a badge (optional) |
| `hidden` | When `true`, hidden from the market and excluded from stats (delisted entries are kept) |
| `category` | Category number (1 tools / 2 fun / 3 management / 4 notifications / 5 AI / 6 platform integration / 7 data analysis) — stored as a number for multilingual rendering |
| `tags` | Free-form tags used for market filters |
| `submitted_by` / `submitted_at` | Submission attribution |

> Modules and adapters can also be self-published at [workbench.erisdev.com](https://workbench.erisdev.com).

## Compatibility matrix

`compat-matrix.json` records measured package × SDK compatibility, updated incrementally by [`compat-matrix.yml`](.github/workflows/compat-matrix.yml):

- Triggers: daily 03:30 UTC change probe against PyPI (package version / upload time, new SDK versions incl. dev); **no changes, no run**. Weekly (Monday 04:00 UTC) full conformance + storage refresh. `workflow_dispatch` accepts `full` (retest everything), `packages` (comma-separated list), `tier` (`auto` / `smoke` / `conformance` / `storage` / `all`) and `conformance_force`.
- Scope: phase 1 covers `adapters` + `drivers`; `modules` / `clis` come in phase 2.
- Tiers: `smoke` is the daily baseline (entry-point smoke + declared floor, low cost). `conformance` runs on package version change (tested cell versions vs `packages.json`) or weekly: the cell additionally installs the SDK column and the latest released `ErisPulse-Testing`, then runs `assert_adapter_contract` / `assert_module_contract` by container; results land in the `conformance` cell field and never change `status` (`kit-unavailable` when the kit release predates the suite). `storage` runs on storage-driver version change or weekly: the SDK repository's `tests/conformance/storage` fixtures from the matching `v<version>` tag or `Develop/v2`, real-DB DSNs injected via secrets, backends without a DSN skip explicitly; results land in the `storage` cell field.
- Sampling: three points — last patch of the declared `min_sdk_version` minor, latest stable, current dev; without a declaration, last patch of each of the latest 3 minors. Failing cells trigger bisection inside the failing interval, max 2 levels.
- Execution: per cell an isolated uv venv with `ErisPulse==<sdk>` + `pkg==<ver>`; entry-point smoke (load / offline instantiation / ConfigClass schema / driver registration) plus offline in-package pytest (excluding `manual/`, loopback-only sockets); packages without tests are marked `no-test-suite`. 10-minute per-cell timeout, concurrency 4.
- Results: `pass/fail/n/a/skip` + summary + duration committed back to `2x`; unchanged cells reuse cached results. A failing cell below the package-declared `min_sdk_version` is recorded `n/a` (informational, `below-declared-floor` in the summary) and excluded from red counts and contiguous spans; only failures at or above the declared floor stay `fail`. `spans.contiguous_from` starts from the declared floor, and `spans.declaration_mismatch=true` means the declared minimum is above the measured contiguous passing floor (feeds the MIN_SDK lint).

## Branches

`2x` is the default branch; `1x` archives the index from the ErisPulse v1 era.

## Links

- [Module market](https://www.erisdev.com/#market)
- [`epsdk` CLI reference](https://www.erisdev.com/#docs/user-guide/cli-reference.md)
- [Module development guide](https://www.erisdev.com/#docs/developer-guide/modules/getting-started.md)
- [ErisPulse main repo](https://github.com/ErisPulse/ErisPulse)
