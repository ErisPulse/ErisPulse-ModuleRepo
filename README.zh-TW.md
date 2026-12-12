[English](README.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-TW.md) | [日本語](README.ja.md) | [Русский](README.ru.md)

<div align="center">

<img src="https://raw.githubusercontent.com/ErisPulse/ErisPulse/main/.github/assets/ErisPulseLogo.png" width="180" alt="ErisPulse-ModuleRepo" />

# ErisPulse-ModuleRepo

**ErisPulse 模組市場源倉庫 — 發佈與發現模組 / 適配器**

<p>
  <a href="https://github.com/ErisPulse/ErisPulse/blob/main/LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue?style=for-the-badge" alt="License"></a>
  <img src="https://raw.githubusercontent.com/ErisPulse/.github/main/assets/badges/ecosystem.svg" alt="ErisPulse">
</p>

</div>

---

社區模組與適配器收錄在 [`packages.json`](packages.json)，[模組市場](https://www.erisdev.com/#market)線上展示，`epsdk install` 一條命令安裝。

## 安裝模組

```bash
epsdk list-remote        # 浏览远端收录
epsdk install Weather
```

安裝走 PyPI；`packages.json` 中的版本號由每日工作流從 PyPI 同步，本倉庫只負責收錄與發現。

## 發佈模組

1. 模組開發完成並發佈到 PyPI：

   ```bash
   python -m build
   twine upload dist/*
   ```

2. 用[收錄 Issue 模板](https://github.com/ErisPulse/ErisPulse-ModuleRepo/issues/new?template=module_submission.md)提交：PyPI 包名、源碼倉庫、分類與最低 SDK 版本。

3. 審核通過後合入 `packages.json`，市場即可發現。

要求：遵循 ErisPulse 開發規範、附文檔、無版權問題。完整流程見[發佈指南](https://www.erisdev.com/#docs/developer-guide/publishing.md)。

## packages.json

`.github/scripts/packages_lib.py` 統一讀寫（每日版本更新、Issue 提交、網頁端管理三條鏈路共用），保證格式穩定。

頂層鍵：`modules`、`adapters`、`last_updated`、`categories`。條目順序即市場展示順序：帶 `"featured": true` 的置頂，其餘按名稱字母序。

| 字段 | 說明 |
| --- | --- |
| `package` | PyPI 包名，CLI 安裝的依據 |
| `version` | 版本號，由每日工作流從 PyPI 同步 |
| `min_sdk_version` | 最低 SDK 版本，必須是裸版本號（如 `2.4.6`），帶運算符會導致 SDK 版本檢查失效；適配器不低於 `2.7.0` |
| `repository` | 源碼倉庫地址 |
| `official` / `verified` | 是否官方維護 / 已人工驗證（缺省視為已驗證） |
| `featured` | 進入推薦位並展示「推薦」角標（可選） |
| `hidden` | `true` 時不在市場展示且不計入統計（下架保留條目） |
| `category` | 模組分類編號（1 工具 / 2 娛樂 / 3 管理 / 4 通知 / 5 AI / 6 平台對接 / 7 數據分析），存編號以支持多語言渲染 |
| `tags` | 自由文本標籤，市場據此生成篩選 |
| `submitted_by` / `submitted_at` | 提交者溯源信息 |

## 兼容矩陣

`compat-matrix.json` 記錄包 × SDK 版本的實測兼容性，由 [`compat-matrix.yml`](.github/workflows/compat-matrix.yml) 增量更新：

- 觸發：每日 03:30 UTC 探測 PyPI 包版本/上傳時間與 SDK 新版本（含 dev），**無變更不跑**；每週（週一 04:00 UTC）全量刷新 conformance + 真庫存儲檔；`workflow_dispatch` 支持 `full`（全量重測）、`packages`（逗號分隔包名）、`tier`（`auto` / `smoke` / `conformance` / `storage` / `all`）與 `conformance_force`。
- 範圍：首期 `adapters` + `drivers`；`modules` / `clis` 二期。
- 檔位：`smoke` 為每日基線（入口點冒煙 + 聲明地板，開銷低）。`conformance` 檔由包版本變更（cells 已測版本 vs `packages.json`）或每週觸發：格在既有 smoke 上裝對應 SDK 列與最新發佈 `ErisPulse-Testing`，按容器跑 `assert_adapter_contract` / `assert_module_contract`；結果寫入格 `conformance` 欄位，不改 `status` 語義（kit 發佈早於套件時記 `kit-unavailable`）。`storage` 檔由存儲驅動版本變更或每週觸發：從 SDK 倉對應 `v<version>` tag 或 `Develop/v2` 拉 `tests/conformance/storage` 夾具，真庫 DSN 經 secrets 注入，缺 DSN 的後端 skip 明示；結果寫入格 `storage` 欄位。
- 採樣：三點式——聲明 `min_sdk_version` 所在 minor 的末 patch、最新穩定、當前 dev；無聲明取最近 3 個 minor 各末 patch。格失敗在失敗區間二分補點，最多 2 層。
- 執行：每格獨立 uv venv 裝 `ErisPulse==<sdk>` + `pkg==<ver>`；入口點冒煙（加載/離線實例化/ConfigClass schema/驅動註冊）+ 包內離線 pytest（排除 `manual/`、僅回環禁外網）；無測試標 `no-test-suite`。單格 10 分鐘超時，並發 4。
- 結果：`pass/fail/n/a/skip` + 摘要 + 耗時提交回 `2x`；未變格復用緩存。低於包聲明 `min_sdk_version` 的失敗格記 `n/a`（informational，摘要註 `below-declared-floor`），不計入紅統計與連續通過區間；僅 ≥ 聲明地板的失敗維持 `fail`。`spans.contiguous_from` 從聲明地板起算，`spans.declaration_mismatch=true` 表示聲明最低版本高於實測連續通過下界（餵 MIN_SDK lint）。

## 分支

`2x` 為默認分支，`1x` 歸檔 ErisPulse v1 時代的索引。

## 相關鏈接

- [模組市場](https://www.erisdev.com/#market)
- [`epsdk` 命令參考](https://www.erisdev.com/#docs/user-guide/cli-reference.md)
- [模組開發入門](https://www.erisdev.com/#docs/developer-guide/modules/getting-started.md)
- [ErisPulse 主倉庫](https://github.com/ErisPulse/ErisPulse)