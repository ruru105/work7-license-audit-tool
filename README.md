# 作品7:依存ライブラリ・ライセンス監査ツール(License Audit Tool)

[![tests](https://github.com/ruru105/work7-license-audit-tool/actions/workflows/tests.yml/badge.svg)](https://github.com/ruru105/work7-license-audit-tool/actions/workflows/tests.yml)

AIにコードを書いてもらった(いわゆる「バイブコーディング」)あと、公開・納品する前に「使っているライブラリのライセンス的に問題ないか」を確認するPythonツールです。作品6(セキュリティ公開前チェックツール)と同じ「AIコード公開前セルフチェック」シリーズの第2弾にあたります。

`requirements.txt` または `pyproject.toml`(PEP 621形式 / Poetry形式)に書かれた各ライブラリについて、PyPI(Python Package Index)の公開情報からライセンスを調べ、4段階で判定し、日本語のExcelレポートにまとめます。

このツールが示すのは「気づきのきっかけ」です。ライセンス表記は各ライブラリの自由記述であり、自動判定には限界があります。最終的な判断はご自身で、各ライブラリの配布ページでライセンス全文を確認して行ってください。

---

## 目次

- [主な機能](#主な機能)
- [対応している依存関係ファイル](#対応している依存関係ファイル)
- [判定ルール](#判定ルール)
- [出力ファイル](#出力ファイル)
- [出力例](#出力例)
- [作品6と合わせて1コマンドで使う(任意)](#作品6と合わせて1コマンドで使う任意)
- [動作環境](#動作環境)
- [インストール](#インストール)
- [使い方](#使い方)
- [自動テスト](#自動テスト)
- [現在の制限](#現在の制限)
- [ライセンス](#ライセンス)

---

## 主な機能

- `requirements.txt` または `pyproject.toml`(PEP 621形式 / Poetry形式)を読み込み、各ライブラリをPyPIの公開情報と照合
- ライセンスを4段階(🔴🟡🟢⚪)に自動判定し、重要度順に並べた日本語のExcelレポートに出力
- バージョンが固定されていない行(`>=` や Poetryの `^` `~` 指定など)は、最新版の情報で判定したうえでその旨を補足に明記
- PyPIに見つからない・取得に失敗したライブラリは「⚪ 不明」として個別に理由を記載(黙って無視しない)
- 作品6(セキュリティ公開前チェックツール)が隣のフォルダにクローンしてあれば、1コマンドで両方のチェックをまとめて実行可能(任意)
- ライブラリのインストールは不要(PyPIの公開APIに問い合わせるだけ)

---

## 対応している依存関係ファイル

同じフォルダに両方ある場合は `requirements.txt` を優先します。

| ファイル | 形式 | 対応範囲 |
|---|---|---|
| `requirements.txt` / `requirements-prod.txt` | 通常のpip形式 | `-r` / `-e` / git・URL指定は対象外として個別に記載 |
| `pyproject.toml`(PEP 621) | `[project] dependencies` / `[project.optional-dependencies]` | |
| `pyproject.toml`(Poetry) | `[tool.poetry.dependencies]` | `path` / `git` / `url` 指定は対象外として個別に記載。バージョンは常に最新版で判定(`^` `~` 等は範囲指定のため) |

---

## 判定ルール

| 判定 | 該当ライセンス例 | 理由 |
|---|---|---|
| 🔴 要注意 | GPL, AGPL | コピーレフトが強く、自分のコードに組み込んで配布する場合、ソースコード公開義務が生じる可能性がある |
| 🟡 要確認 | LGPL, MPL, Eclipse Public License, Proprietary 等 | 条件付き。組み込み方によっては注意が必要 |
| 🟢 問題なし | MIT, BSD, Apache-2.0, ISC 等 | 商用利用・改変・再配布に関する制約が比較的少ない |
| ⚪ 不明 | 上記以外・ライセンス表記なし・取得失敗 | 自動判定できないため手動確認が必要 |

判定には、PyPIに登録されている公開情報を、信頼できる順に次のように使います。

1. `license_expression`(SPDX形式の正式なライセンス表記。例: `MIT`、`Apache-2.0 OR BSD-3-Clause`)
   - `A OR B`(どちらかを選べる)は条件のゆるい方、`A AND B`(両方に従う)は条件の厳しい方で判定します
2. 公式の分類(classifier の `License :: ...`)
3. `license` 欄(自由記述)。ライセンス全文や、同梱している他のソフトのライセンス文まで入っていることがあるため、先頭の1行だけを使います

判定はキーワード一致による簡易的なものであり、法的なライセンス解釈を保証するものではありません。

---

## 出力ファイル

実行すると、Excelファイルを作成します。ファイル名を指定しなかったときは、次の名前で作成します。

`license_report.xlsx`

Excelレポートには次の2シートを出力します。

| シート名 | 内容 |
|---|---|
| 検査結果サマリー | 検査対象、検査日時、判定別の件数、総合判定 |
| 依存ライブラリ一覧 | ライブラリごとの判定・バージョン・検出したライセンス表記・補足(重要度順) |

---

## 出力例

![ライセンス監査結果(サマリーシート)](images/demo_license_report.png)

付属のデモ用サンプル(`sample_project/`)には、実在するPyPIライブラリを、4段階の判定がそれぞれ出るように組み合わせています。これを検査すると、次のように判定されます(実行結果。2026-10-24時点)。

| ライブラリ | 判定 | 検出したライセンス表記 |
|---|---|---|
| mysql-connector-python | 🔴 要注意 | GNU General Public License (GPL) |
| psycopg2 | 🟡 要確認 | GNU Library or Lesser General Public License (LGPL) |
| requests | 🟢 問題なし | Apache Software License |
| PyYAML | 🟢 問題なし | MIT License |
| (存在しないパッケージ名) | ⚪ 不明 | PyPIに見つかりませんでした |

実際に出力されたレポートは `demo_report.xlsx` としてこのリポジトリに同梱しています。ダウンロードしてそのまま開いて確認できます。

`pyproject.toml`(PEP 621形式・Poetry形式)のサンプルも `sample_project_pep621/` `sample_project_poetry/` に用意しており、どちらも実際に検査・判定できることを確認済みです(出力例は `demo_report_pyproject.xlsx` を参照)。

---

## 作品6と合わせて1コマンドで使う(任意)

作品6(セキュリティ公開前チェックツール)と、このリポジトリを同じ親フォルダに並べてクローンしておくと、`run_all_checks.py` で両方のチェックを1コマンドでまとめて実行できます(コード自体を1つに統合しているわけではなく、それぞれ独立したツール・独立したExcelレポートのままです)。

```
ドキュメント\GitHub\
  work6-security-self-check-tool\   ← 作品6
  work7-license-audit-tool\        ← 作品7(このリポジトリ)
```

```bash
cd work7-license-audit-tool
python run_all_checks.py <検査したいプロジェクトのフォルダ>
```

作品6のフォルダが見つからない場合は、ライセンス監査(作品7)のみが実行されます(エラーにはなりません)。実際に作品6をクローンした状態で動作確認済みです。

---

## 動作環境

- Python 3.10以上(3.10〜3.13で自動テストを実行しています。3.11未満では `pyproject.toml` の解析に `tomli` を使用し、`requirements.txt` でインストールされます)
- openpyxl(下記インストール手順を参照)
- インターネット接続(PyPIへの問い合わせに使用。ライブラリ自体のインストールは不要)

---

## インストール

```bash
pip install -r requirements.txt
```

---

## 使い方

```bash
python license_audit.py <検査したいプロジェクトのフォルダ>
```

まずは付属のサンプルで試せます。

```bash
python license_audit.py sample_project
python license_audit.py sample_project_pep621
python license_audit.py sample_project_poetry
```

出力するExcelファイル名を変えたい場合は `-o` オプションを使います。

```bash
python license_audit.py my_project -o my_project_license_report.xlsx
```

---

## 自動テスト

```bash
pytest
```

PyPIへの実際のネットワークアクセスは環境によって不安定になりうるため、自動テストでは応答をモック(擬似的な応答に差し替え)しています。実際のPyPIとの疎通は、上記の「出力例」のとおり手動で確認済みです。

変更を公開するたびに、GitHub Actionsで Python 3.10〜3.13 の4つのバージョンで自動実行されます(上のバッジが緑なら成功)。

---

## 現在の制限

- `==` 以外のバージョン指定(`>=` やPoetryの `^` `~` 等)は、実際に使われるバージョンが確定しないため、最新版の情報で判定します(補足欄にその旨を記載)
- Poetryの `[tool.poetry.group.*.dependencies]`(開発用グループ等の追加セクション)には未対応です。メインの依存関係(`[tool.poetry.dependencies]`)のみ対象です
- ライセンス判定はキーワード一致による簡易的なものです。表記が無い・自由記述・独自ライセンスの場合は正しく判定できません
- `run_all_checks.py` はフォルダ構成が想定どおりの場合のみ作品6を自動検出します(フォルダ名を大きく変えている場合は検出できません)
- このツールはライセンスに関する法的助言ではありません。商用利用・再配布の前には、各ライブラリの配布ページでライセンス全文をご自身で確認してください

---

## ライセンス

MIT License です(詳しくは [LICENSE](LICENSE) を参照)。個人・業務を問わず、自由に利用・改変・再配布できます。再配布するときは、著作権表示とライセンス文を残してください。
