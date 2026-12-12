[English](README.md) | [简体中文](README.zh-CN.md) | [繁體中文](README.zh-TW.md) | [日本語](README.ja.md) | [Русский](README.ru.md)

<div align="center">

<img src="https://raw.githubusercontent.com/ErisPulse/ErisPulse/main/.github/assets/ErisPulseLogo.png" width="180" alt="ErisPulse-ModuleRepo" />

# ErisPulse-ModuleRepo

**ErisPulse モジュールマーケットのソースリポジトリ — モジュール / アダプターの公開と発見**

<p>
  <a href="https://github.com/ErisPulse/ErisPulse/blob/main/LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue?style=for-the-badge" alt="License"></a>
  <img src="https://raw.githubusercontent.com/ErisPulse/.github/main/assets/badges/ecosystem.svg" alt="ErisPulse">
</p>

</div>

---

コミュニティのモジュールとアダプターは [`packages.json`](packages.json) に収録され、[モジュールマーケット](https://www.erisdev.com/#market)でオンライン展示されます。`epsdk install` の1コマンドでインストールできます。

## モジュールのインストール

```bash
epsdk list-remote        # リモートの収録一覧を閲覧
epsdk install Weather
```

インストールは PyPI 経由です。`packages.json` のバージョン番号は毎日のワークフローが PyPI から同期します。本リポジトリは収録と発見のみを担当します。

## モジュールの公開

1. モジュールを開発して PyPI に公開します：

   ```bash
   python -m build
   twine upload dist/*
   ```

2. [収録 Issue テンプレート](https://github.com/ErisPulse/ErisPulse-ModuleRepo/issues/new?template=module_submission.md)で提出します：PyPI パッケージ名、ソースリポジトリ、カテゴリ、最低 SDK バージョン。

3. 審査を通過すると `packages.json` にマージされ、マーケットで発見できるようになります。

要件：ErisPulse 開発規範に従うこと、ドキュメントを添付すること、著作権上の問題がないこと。完全な手順は[公開ガイド](https://www.erisdev.com/#docs/developer-guide/publishing.md)を参照してください。

## packages.json

`.github/scripts/packages_lib.py` が読み書きを統一して担当します（毎日のバージョン更新、Issue 提出、Web 管理の3経路が共用）。フォーマットの安定を保証します。

トップレベルキー：`modules`、`adapters`、`last_updated`、`categories`。エントリの順序がマーケットの表示順序です：`"featured": true` のエントリが先頭、残りは名前のアルファベット順。

| フィールド | 説明 |
| --- | --- |
| `package` | PyPI パッケージ名。CLI インストールの根拠 |
| `version` | バージョン番号。毎日のワークフローが PyPI から同期 |
| `min_sdk_version` | 最低 SDK バージョン。裸のバージョン番号（例 `2.4.6`）でなければならず、演算子を付けると SDK バージョンチェックが無効になります。アダプターは `2.7.0` 以上 |
| `repository` | ソースリポジトリの URL |
| `official` / `verified` | 公式メンテナンスか / 人手で検証済みか（省略時は検証済みとみなす） |
| `featured` | おすすめ枠に入り「おすすめ」バッジを表示（任意） |
| `hidden` | `true` のときマーケットに表示せず統計にも含めない（公開停止後もエントリは保持） |
| `category` | モジュール分類番号（1 ツール / 2 エンタメ / 3 管理 / 4 通知 / 5 AI / 6 プラットフォーム連携 / 7 データ分析）。多言語レンダリングのため番号で保存 |
| `tags` | 自由テキストのタグ。マーケットはこれに基づきフィルタを生成 |
| `submitted_by` / `submitted_at` | 提出者のトレーサビリティ情報 |

## 互換マトリクス

`compat-matrix.json` はパッケージ × SDK バージョンの実測互換性を記録し、[`compat-matrix.yml`](.github/workflows/compat-matrix.yml) が差分更新します：

- トリガー：毎日 03:30 UTC に PyPI のパッケージバージョン/アップロード時刻と SDK 新バージョン（dev 含む）を確認し、**変更がなければ実行しない**。毎週（月曜 04:00 UTC）に conformance + 実 DB ストレージ档を全量更新。`workflow_dispatch` は `full`（全量再テスト）、`packages`（カンマ区切りパッケージ名リスト）、`tier`（`auto` / `smoke` / `conformance` / `storage` / `all`）、`conformance_force` に対応。
- 範囲：第1期は `adapters` + `drivers`。`modules` / `clis` は第2期。
- レベル：`smoke` は毎日のベースライン（エントリーポイントのスモーク + 宣言フロア、低コスト）。`conformance` レベルはパッケージバージョン変更（cells の実測バージョン vs `packages.json`）または毎週トリガー：セルは既存 smoke の上に対応 SDK 列と最新リリースの `ErisPulse-Testing` をインストールし、コンテナ種別に応じて `assert_adapter_contract` / `assert_module_contract` を実行。結果はセルの `conformance` フィールドに書き込み、`status` の意味は変えない（kit のリリースがスイートより古い場合は `kit-unavailable`）。`storage` レベルはストレージドライバーのバージョン変更または毎週トリガー：SDK リポジトリの対応 `v<version>` タグまたは `Develop/v2` から `tests/conformance/storage` フィクスチャを取得し、実 DB の DSN は secrets から注入、DSN のないバックエンドは明示的に skip。結果はセルの `storage` フィールドに書き込む。
- サンプリング：3点式——宣言された `min_sdk_version` が属する minor の最終 patch、最新安定版、現在の dev。宣言がなければ直近3つの minor の各最終 patch。セルが失敗したら失敗区間内で二分探索により点を補い、最大2層。
- 実行：セルごとに独立した uv venv で `ErisPulse==<sdk>` + `pkg==<ver>` をインストール。エントリーポイントのスモーク（ロード/オフラインインスタンス化/ConfigClass schema/ドライバー登録）+ パッケージ内のオフライン pytest（`manual/` を除外、ループバックのみで外部ネットワーク禁止）。テストがない場合は `no-test-suite` と表記。1セル10分タイムアウト、並行度4。
- 結果：`pass/fail/n/a/skip` + サマリー + 所要時間を `2x` にコミットして回す。未変更セルはキャッシュを再利用。パッケージ宣言の `min_sdk_version` 未満で失敗したセルは `n/a`（informational、サマリーに `below-declared-floor`）として記録し、赤集計と連続合格区間に含めない。宣言フロア以上の失敗のみ `fail` のまま。`spans.contiguous_from` は宣言フロアから起算し、`spans.declaration_mismatch=true` は宣言された最低バージョンが実測の連続合格下限より高いことを示す（MIN_SDK lint に供給）。

## ブランチ

`2x` がデフォルトブランチ。`1x` は ErisPulse v1 時代のインデックスをアーカイブします。

## 関連リンク

- [モジュールマーケット](https://www.erisdev.com/#market)
- [`epsdk` コマンドリファレンス](https://www.erisdev.com/#docs/user-guide/cli-reference.md)
- [モジュール開発入門](https://www.erisdev.com/#docs/developer-guide/modules/getting-started.md)
- [ErisPulse メインリポジトリ](https://github.com/ErisPulse/ErisPulse)