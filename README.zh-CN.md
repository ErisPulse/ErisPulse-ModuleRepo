[English](README.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-TW.md) | [日本語](README.ja.md) | [Русский](README.ru.md)

<div align="center">

<img src="https://raw.githubusercontent.com/ErisPulse/ErisPulse/main/.github/assets/ErisPulseLogo.png" width="180" alt="ErisPulse-ModuleRepo" />

# ErisPulse-ModuleRepo

**ErisPulse 模块市场源仓库 — 发布与发现模块 / 适配器**

<p>
  <a href="https://github.com/ErisPulse/ErisPulse/blob/main/LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue?style=for-the-badge" alt="License"></a>
  <img src="https://raw.githubusercontent.com/ErisPulse/.github/main/assets/badges/ecosystem.svg" alt="ErisPulse">
</p>

</div>

---

社区模块与适配器收录在 [`packages.json`](packages.json)，[模块市场](https://www.erisdev.com/#market)在线展示，`epsdk install` 一条命令安装。

## 安装模块

```bash
epsdk list-remote        # 浏览远端收录
epsdk install Weather
```

安装走 PyPI；`packages.json` 中的版本号由每日工作流从 PyPI 同步，本仓库只负责收录与发现。

## 发布模块

1. 模块开发完成并发布到 PyPI：

   ```bash
   python -m build
   twine upload dist/*
   ```

2. 用[收录 Issue 模板](https://github.com/ErisPulse/ErisPulse-ModuleRepo/issues/new?template=module_submission.md)提交：PyPI 包名、源码仓库、分类与最低 SDK 版本。

3. 审核通过后合入 `packages.json`，市场即可发现。

要求：遵循 ErisPulse 开发规范、附文档、无版权问题。完整流程见[发布指南](https://www.erisdev.com/#docs/developer-guide/publishing.md)。

## packages.json

`.github/scripts/packages_lib.py` 统一读写（每日版本更新、Issue 提交、网页端管理三条链路共用），保证格式稳定。

顶层键：`modules`、`adapters`、`last_updated`、`categories`。条目顺序即市场展示顺序：带 `"featured": true` 的置顶，其余按名称字母序。

| 字段 | 说明 |
| --- | --- |
| `package` | PyPI 包名，CLI 安装的依据 |
| `version` | 版本号，由每日工作流从 PyPI 同步 |
| `min_sdk_version` | 最低 SDK 版本，必须是裸版本号（如 `2.4.6`），带运算符会导致 SDK 版本检查失效；适配器不低于 `2.7.0` |
| `repository` | 源码仓库地址 |
| `official` / `verified` | 是否官方维护 / 已人工验证（缺省视为已验证） |
| `featured` | 进入推荐位并展示「推荐」角标（可选） |
| `hidden` | `true` 时不在市场展示且不计入统计（下架保留条目） |
| `category` | 模块分类编号（1 工具 / 2 娱乐 / 3 管理 / 4 通知 / 5 AI / 6 平台对接 / 7 数据分析），存编号以支持多语言渲染 |
| `tags` | 自由文本标签，市场据此生成筛选 |
| `submitted_by` / `submitted_at` | 提交者溯源信息 |

## 兼容矩阵

`compat-matrix.json` 记录包 × SDK 版本的实测兼容性，由 [`compat-matrix.yml`](.github/workflows/compat-matrix.yml) 增量更新：

- 触发：每日 03:30 UTC 探测 PyPI 包版本/上传时间与 SDK 新版本（含 dev），**无变更不跑**；每周（周一 04:00 UTC）全量刷新 conformance + 真库存储档；`workflow_dispatch` 支持 `full`（全量重测）、`packages`（逗号分隔包名）、`tier`（`auto` / `smoke` / `conformance` / `storage` / `all`）与 `conformance_force`。
- 范围：首期 `adapters` + `drivers`；`modules` / `clis` 二期。
- 档位：`smoke` 为每日基线（入口点冒烟 + 声明地板，开销低）。`conformance` 档由包版本变更（cells 已测版本 vs `packages.json`）或每周触发：格在既有 smoke 上装对应 SDK 列与最新发布 `ErisPulse-Testing`，按容器跑 `assert_adapter_contract` / `assert_module_contract`；结果写入格 `conformance` 字段，不改 `status` 语义（kit 发布早于套件时记 `kit-unavailable`）。`storage` 档由存储驱动版本变更或每周触发：从 SDK 仓对应 `v<version>` tag 或 `Develop/v2` 拉 `tests/conformance/storage` 夹具，真库 DSN 经 secrets 注入，缺 DSN 的后端 skip 明示；结果写入格 `storage` 字段。
- 采样：三点式——声明 `min_sdk_version` 所在 minor 的末 patch、最新稳定、当前 dev；无声明取最近 3 个 minor 各末 patch。格失败在失败区间二分补点，最多 2 层。
- 执行：每格独立 uv venv 装 `ErisPulse==<sdk>` + `pkg==<ver>`；入口点冒烟（加载/离线实例化/ConfigClass schema/驱动注册）+ 包内离线 pytest（排除 `manual/`、仅回环禁外网）；无测试标 `no-test-suite`。单格 10 分钟超时，并发 4。
- 结果：`pass/fail/n/a/skip` + 摘要 + 耗时提交回 `2x`；未变格复用缓存。低于包声明 `min_sdk_version` 的失败格记 `n/a`（informational，摘要注 `below-declared-floor`），不计入红统计与连续通过区间；仅 ≥ 声明地板的失败维持 `fail`。`spans.contiguous_from` 从声明地板起算，`spans.declaration_mismatch=true` 表示声明最低版本高于实测连续通过下界（喂 MIN_SDK lint）。

## 分支

`2x` 为默认分支，`1x` 归档 ErisPulse v1 时代的索引。

## 相关链接

- [模块市场](https://www.erisdev.com/#market)
- [`epsdk` 命令参考](https://www.erisdev.com/#docs/user-guide/cli-reference.md)
- [模块开发入门](https://www.erisdev.com/#docs/developer-guide/modules/getting-started.md)
- [ErisPulse 主仓库](https://github.com/ErisPulse/ErisPulse)
