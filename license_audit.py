# -*- coding: utf-8 -*-
"""
依存ライブラリ・ライセンス監査ツール(License Audit Tool)

AIにコードを書いてもらった(バイブコーディングした)あと、公開・納品する前に
「使っているライブラリのライセンス的に問題ないか」を確認するツールです。

requirements.txt に書かれた各ライブラリについて、PyPI(Python Package Index)の
公開情報からライセンスを調べ、4段階(🔴要注意 / 🟡要確認 / 🟢問題なし / ⚪不明)で
判定し、日本語のExcelレポートにまとめます。

このツールが示すのは「気づきのきっかけ」です。ライセンス表記は自由記述であり、
自動判定には限界があります。実際に配布・商用利用する前には、各ライブラリの
配布ページ(PyPI・GitHub等)でライセンス全文を確認してください。

使い方:
    python license_audit.py <検査したいプロジェクトのフォルダ>

出力:
    license_report.xlsx (検査結果サマリー / 依存ライブラリ一覧 の2シート)
"""

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from license_rules import LEVEL_LABEL_JA, LEVEL_REASON_JA, classify_license

PYPI_TIMEOUT_SEC = 10
REQUEST_INTERVAL_SEC = 0.1  # PyPIへの連続アクセスを避けるための短い間隔

HEADER_FILL = PatternFill("solid", fgColor="305496")
HEADER_FONT = Font(color="FFFFFF", bold=True)
LEVEL_FILL = {
    "red": PatternFill("solid", fgColor="F8696B"),
    "yellow": PatternFill("solid", fgColor="FFEB84"),
    "green": PatternFill("solid", fgColor="A9D18E"),
    "gray": PatternFill("solid", fgColor="D9D9D9"),
}

# requirements.txt の1行から パッケージ名 / バージョン指定子 / バージョン を取り出す
_REQ_LINE_RE = re.compile(
    r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*(==|>=|<=|~=|!=|>|<)?\s*([^\s;,#]*)?"
)


def parse_requirements(path: Path):
    """requirements.txt を解析し、パッケージごとの情報を返す。

    戻り値: list of dict。各要素は {raw, name, version, skip_reason} を持つ。
    skip_reason が None でない行は、調査対象外(コメント・空行・-e 指定など)。
    """
    entries = []
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#"):
            continue
        if line.startswith(("-r", "-c", "--")):
            entries.append({"raw": raw_line, "name": None, "version": None,
                             "skip_reason": "他ファイルの参照・オプション行のため対象外"})
            continue
        if line.startswith("-e") or "git+" in line or "://" in line:
            entries.append({"raw": raw_line, "name": None, "version": None,
                             "skip_reason": "PyPI以外(git/URL指定など)のため対象外"})
            continue

        m = _REQ_LINE_RE.match(line)
        if not m or not m.group(1):
            entries.append({"raw": raw_line, "name": None, "version": None,
                             "skip_reason": "行の形式を解釈できませんでした"})
            continue

        name = m.group(1)
        specifier = m.group(2)
        version = m.group(3) or None
        # ==以外(>=, ~= など)は「この値以上」等であり、実際に入るバージョンが確定しないため
        # 最新バージョンの情報を参照する(目安としての判定であることをレポートに明記する)
        pinned_version = version if specifier == "==" else None

        entries.append({
            "raw": raw_line, "name": name, "version": pinned_version,
            "skip_reason": None,
        })
    return entries


def fetch_package_info(name: str, version: str = None):
    """PyPIの公開APIからパッケージのメタデータを取得する。

    戻り値: (classifiers, license_field, resolved_version, error_message)
    取得に失敗した場合は classifiers=[], license_field=None, error_messageに理由を入れる。
    """
    if version:
        url = f"https://pypi.org/pypi/{name}/{version}/json"
    else:
        url = f"https://pypi.org/pypi/{name}/json"

    req = urllib.request.Request(url, headers={"User-Agent": "license-audit-tool/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=PYPI_TIMEOUT_SEC) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return [], None, version, f"PyPIに見つかりませんでした({name}{' ' + version if version else ''})"
        return [], None, version, f"PyPIへの問い合わせでエラー(HTTP {e.code})"
    except urllib.error.URLError as e:
        return [], None, version, f"PyPIへの接続に失敗しました({e.reason})"
    except (json.JSONDecodeError, TimeoutError, OSError) as e:
        return [], None, version, f"PyPIからの応答を読み取れませんでした({e})"

    info = data.get("info", {})
    classifiers = info.get("classifiers", []) or []
    license_field = (info.get("license") or "").strip() or None
    resolved_version = info.get("version", version)
    return classifiers, license_field, resolved_version, None


def audit_requirements(req_path: Path):
    """requirements.txt の各行を調査し、結果の一覧を返す。"""
    results = []
    entries = parse_requirements(req_path)
    for entry in entries:
        if entry["skip_reason"]:
            results.append({
                "name": entry["raw"].strip(), "version": "", "level": None,
                "matched": "", "note": entry["skip_reason"],
            })
            continue

        classifiers, license_field, resolved_version, err = fetch_package_info(
            entry["name"], entry["version"]
        )
        time.sleep(REQUEST_INTERVAL_SEC)

        if err:
            results.append({
                "name": entry["name"], "version": entry["version"] or "(最新)",
                "level": "gray", "matched": "", "note": err,
            })
            continue

        level, matched = classify_license(classifiers, license_field)
        note = LEVEL_REASON_JA[level]
        if entry["version"] is None:
            note += "(requirements.txtでバージョンが固定されていないため、最新版の情報で判定)"

        results.append({
            "name": entry["name"], "version": resolved_version or "(不明)",
            "level": level, "matched": matched, "note": note,
        })
    return results


def build_report(target: str, out_path: str):
    target_path = Path(target)
    req_file = None
    for name in ("requirements.txt", "requirements-prod.txt"):
        candidate = target_path / name
        if candidate.exists():
            req_file = candidate
            break

    if req_file is None:
        print(f"エラー: {target} に requirements.txt が見つかりません")
        sys.exit(1)

    print(f"検査対象: {req_file}")
    results = audit_requirements(req_file)
    print(f"  → {len(results)} 件のライブラリを調査しました")

    wb = Workbook()
    _write_summary_sheet(wb, str(req_file), results)
    _write_detail_sheet(wb, results)
    wb.save(out_path)
    print(f"\nレポートを作成しました: {out_path}")


def _write_summary_sheet(wb, target, results):
    ws = wb.active
    ws.title = "検査結果サマリー"
    ws.append(["依存ライブラリ・ライセンス監査結果"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append(["検査対象", target])
    ws.append(["検査日時", datetime.now().strftime("%Y-%m-%d %H:%M")])
    ws.append([])

    counts = {"red": 0, "yellow": 0, "green": 0, "gray": 0}
    skipped = 0
    for r in results:
        if r["level"] is None:
            skipped += 1
        else:
            counts[r["level"]] += 1

    ws.append(["判定", "件数"])
    for cell in ws[ws.max_row]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
    for level in ("red", "yellow", "green", "gray"):
        ws.append([LEVEL_LABEL_JA[level], counts[level]])
        ws.cell(row=ws.max_row, column=1).fill = LEVEL_FILL[level]
    if skipped:
        ws.append(["(調査対象外の行)", skipped])

    ws.append([])
    if counts["red"]:
        judge = "要注意あり(コピーレフトの強いライセンスを検出。配布方法を確認してください)"
    elif counts["yellow"]:
        judge = "要確認あり(条件付きライセンスを検出)"
    elif counts["gray"]:
        judge = "判定不能な項目があります(手動で確認してください)"
    else:
        judge = "自動チェックでは問題のあるライセンスは見つかりませんでした"
    ws.append(["総合判定", judge])

    ws.append([])
    ws.append(["※ 判定は、PyPIに登録されている公開情報(classifier・licenseフィールド)の"])
    ws.append(["　 キーワード一致によるものです。表記が無い・自由記述の場合は正しく判定できません。"])
    ws.append(["　 最終的な判断は、各ライブラリの配布ページでライセンス全文を確認してください。"])

    ws.column_dimensions["A"].width = 30
    ws.column_dimensions["B"].width = 55


def _write_detail_sheet(wb, results):
    ws = wb.create_sheet("依存ライブラリ一覧")
    headers = ["判定", "ライブラリ名", "バージョン", "検出したライセンス表記", "補足"]
    ws.append(headers)
    for cell in ws[1]:
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT

    order = {"red": 0, "yellow": 1, "gray": 2, "green": 3, None: 4}
    for r in sorted(results, key=lambda x: order.get(x["level"], 9)):
        level_label = LEVEL_LABEL_JA[r["level"]] if r["level"] else "—(対象外)"
        row = [level_label, r["name"], r["version"], r["matched"], r["note"]]
        ws.append(row)
        if r["level"]:
            ws.cell(row=ws.max_row, column=1).fill = LEVEL_FILL[r["level"]]

    widths = [14, 26, 14, 50, 55]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions


def main():
    parser = argparse.ArgumentParser(description="依存ライブラリ・ライセンス監査ツール")
    parser.add_argument("target", help="検査したいプロジェクトのフォルダ(requirements.txtを含む)")
    parser.add_argument("-o", "--output", default="license_report.xlsx", help="出力するExcelファイル名")
    args = parser.parse_args()

    if not Path(args.target).is_dir():
        print(f"エラー: フォルダが見つかりません: {args.target}")
        sys.exit(1)

    build_report(args.target, args.output)


if __name__ == "__main__":
    main()
