# -*- coding: utf-8 -*-
"""
依存ライブラリ・ライセンス監査ツール(License Audit Tool)

AIにコードを書いてもらった(バイブコーディングした)あと、公開・納品する前に
「使っているライブラリのライセンス的に問題ないか」を確認するツールです。

requirements.txt または pyproject.toml(PEP 621形式 / Poetry形式)に書かれた
各ライブラリについて、PyPI(Python Package Index)の公開情報からライセンスを調べ、
4段階(🔴要注意 / 🟡要確認 / 🟢問題なし / ⚪不明)で判定し、日本語のExcelレポートに
まとめます。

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

try:
    import tomllib  # Python 3.11以降は標準ライブラリ
except ModuleNotFoundError:  # Python 3.9/3.10用のバックポート(requirements.txtに記載)
    import tomli as tomllib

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

# PEP 508形式の依存指定(例: "requests==2.31.0", "flask[async]>=2.0")から
# パッケージ名 / バージョン指定子 / バージョン を取り出す
_REQ_LINE_RE = re.compile(
    r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:\[[^\]]*\])?\s*(==|>=|<=|~=|!=|>|<)?\s*([^\s;,#]*)?"
)


def _parse_requirement_string(raw: str):
    """PEP 508形式の依存指定1件を解析する(requirements.txtの1行・pyproject.tomlの1要素で共通利用)。

    戻り値: dict {raw, name, version, skip_reason} または、空行・コメントの場合はNone。
    """
    line = raw.strip()
    if not line or line.startswith("#"):
        return None
    if line.startswith(("-r", "-c", "--")):
        return {"raw": raw, "name": None, "version": None,
                "skip_reason": "他ファイルの参照・オプション行のため対象外"}
    if line.startswith("-e") or "git+" in line or "://" in line:
        return {"raw": raw, "name": None, "version": None,
                "skip_reason": "PyPI以外(git/URL指定など)のため対象外"}

    m = _REQ_LINE_RE.match(line)
    if not m or not m.group(1):
        return {"raw": raw, "name": None, "version": None,
                "skip_reason": "行の形式を解釈できませんでした"}

    name = m.group(1)
    specifier = m.group(2)
    version = m.group(3) or None
    # ==以外(>=, ~= など)は「この値以上」等であり、実際に入るバージョンが確定しないため
    # 最新バージョンの情報を参照する(目安としての判定であることをレポートに明記する)
    pinned_version = version if specifier == "==" else None

    return {"raw": raw, "name": name, "version": pinned_version, "skip_reason": None}


def parse_requirements(path: Path):
    """requirements.txt を解析し、パッケージごとの情報を返す。

    戻り値: list of dict。各要素は {raw, name, version, skip_reason} を持つ。
    skip_reason が None でない行は、調査対象外(コメント・空行・-e 指定など)。
    """
    entries = []
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        entry = _parse_requirement_string(raw_line)
        if entry is not None:
            entries.append(entry)
    return entries


def parse_pyproject(path: Path):
    """pyproject.toml を解析し、パッケージごとの情報を返す。

    対応している書き方:
    - PEP 621形式: [project] の dependencies / optional-dependencies
    - Poetry形式: [tool.poetry.dependencies]

    Poetryのバージョン指定(^2.0, ~1.0 など)は範囲指定であり実際に入るバージョンが
    確定しないため、常に最新版の情報で判定する(補足にその旨を記載)。
    """
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    entries = []

    project = data.get("project", {}) or {}
    for raw in project.get("dependencies", []) or []:
        entry = _parse_requirement_string(str(raw))
        if entry is not None:
            entries.append(entry)
    for group_deps in (project.get("optional-dependencies") or {}).values():
        for raw in group_deps or []:
            entry = _parse_requirement_string(str(raw))
            if entry is not None:
                entries.append(entry)

    poetry_deps = (
        data.get("tool", {}).get("poetry", {}).get("dependencies", {}) or {}
    )
    for name, spec in poetry_deps.items():
        if name.lower() == "python":
            continue  # Python自体のバージョン指定であり、PyPIパッケージではない

        if isinstance(spec, dict):
            if any(k in spec for k in ("git", "path", "url")):
                entries.append({"raw": f"{name} (git/path/url指定)", "name": None, "version": None,
                                 "skip_reason": "PyPI以外(git/path/url指定)のため対象外"})
                continue
            version_spec = spec.get("version")
        else:
            version_spec = spec

        raw_display = f'{name} = "{version_spec}"' if version_spec else str(name)
        entries.append({
            "raw": raw_display, "name": name, "version": None, "skip_reason": None,
        })

    return entries


def find_dependency_file(target_path: Path):
    """検査対象フォルダから、対応している依存関係ファイルを探す。

    戻り値: (ファイルパス, 種別("requirements" または "pyproject")) または (None, None)
    requirements.txt / requirements-prod.txt を優先し、無ければ pyproject.toml を見る。
    """
    for name in ("requirements.txt", "requirements-prod.txt"):
        candidate = target_path / name
        if candidate.exists():
            return candidate, "requirements"
    candidate = target_path / "pyproject.toml"
    if candidate.exists():
        return candidate, "pyproject"
    return None, None


def fetch_package_info(name: str, version: str = None):
    """PyPIの公開APIからパッケージのメタデータを取得する。

    戻り値: (classifiers, license_field, license_expression, resolved_version, error_message)
    取得に失敗した場合は classifiers=[], license_field=None, license_expression=None とし、
    error_messageに理由を入れる。
    """
    if version:
        url = f"https://pypi.org/pypi/{name}/{version}/json"
    else:
        url = f"https://pypi.org/pypi/{name}/json"

    req = urllib.request.Request(url, headers={"User-Agent": "work7-license-audit-tool/0.1"})
    try:
        # URLは常に https://pypi.org/ で始まり、パッケージ名は英数字と . _ - だけに限定して
        # 取り出しているため、file:// などの想定外の通信にはならない(banditのB310は該当しない)
        with urllib.request.urlopen(req, timeout=PYPI_TIMEOUT_SEC) as resp:  # nosec B310
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return [], None, None, version, f"PyPIに見つかりませんでした({name}{' ' + version if version else ''})"
        return [], None, None, version, f"PyPIへの問い合わせでエラー(HTTP {e.code})"
    except urllib.error.URLError as e:
        return [], None, None, version, f"PyPIへの接続に失敗しました({e.reason})"
    except (json.JSONDecodeError, TimeoutError, OSError) as e:
        return [], None, None, version, f"PyPIからの応答を読み取れませんでした({e})"

    info = data.get("info", {})
    classifiers = info.get("classifiers", []) or []
    license_field = (info.get("license") or "").strip() or None
    # 近年のパッケージは、正式なライセンスを license_expression(SPDX形式)に書く(PEP 639)
    license_expression = (info.get("license_expression") or "").strip() or None
    resolved_version = info.get("version", version)
    return classifiers, license_field, license_expression, resolved_version, None


def audit_dependency_file(dep_path: Path, kind: str):
    """依存関係ファイル(requirements.txt または pyproject.toml)の各項目を調査し、結果の一覧を返す。"""
    results = []
    if kind == "pyproject":
        entries = parse_pyproject(dep_path)
        unpinned_note_suffix = "(pyproject.tomlでバージョンが固定されていないため、最新版の情報で判定)"
    else:
        entries = parse_requirements(dep_path)
        unpinned_note_suffix = "(requirements.txtでバージョンが固定されていないため、最新版の情報で判定)"

    for entry in entries:
        if entry["skip_reason"]:
            results.append({
                "name": str(entry["raw"]).strip(), "version": "", "level": None,
                "matched": "", "note": entry["skip_reason"],
            })
            continue

        classifiers, license_field, license_expression, resolved_version, err = fetch_package_info(
            entry["name"], entry["version"]
        )
        time.sleep(REQUEST_INTERVAL_SEC)

        if err:
            results.append({
                "name": entry["name"], "version": entry["version"] or "(最新)",
                "level": "gray", "matched": "", "note": err,
            })
            continue

        level, matched = classify_license(classifiers, license_field, license_expression)
        note = LEVEL_REASON_JA[level]
        if entry["version"] is None:
            note += unpinned_note_suffix

        results.append({
            "name": entry["name"], "version": resolved_version or "(不明)",
            "level": level, "matched": matched, "note": note,
        })
    return results


def build_report(target: str, out_path: str):
    target_path = Path(target)
    dep_file, kind = find_dependency_file(target_path)

    if dep_file is None:
        print(f"エラー: {target} に requirements.txt / pyproject.toml が見つかりません")
        sys.exit(1)

    print(f"検査対象: {dep_file}")
    results = audit_dependency_file(dep_file, kind)
    print(f"  → {len(results)} 件のライブラリを調査しました")

    wb = Workbook()
    _write_summary_sheet(wb, str(dep_file), results)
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
    ws.append(["※ 判定は、PyPIに登録されている公開情報(license_expression・classifier・license欄)の"])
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
