# -*- coding: utf-8 -*-
"""
作品6(セキュリティ公開前チェックツール)と作品7(ライセンス監査ツール)を
1コマンドでまとめて実行するための補助スクリプト。

それぞれのツールは完全に独立したリポジトリ・Excelレポートのままです(コードそのものを
1つに統合しているわけではありません)。このスクリプトは、両方が同じ親フォルダに
並んでクローンされている場合に、1回のコマンドで両方を順番に実行する「便利スクリプト」です。
作品6が見つからない場合は、作品7(ライセンス監査)だけを実行します。

想定するフォルダ構成:
    GitHub/
      work6-security-self-check-tool/   ← 作品6
      work7-license-audit-tool/         ← 作品7(このファイルがある場所)
        run_all_checks.py

使い方:
    python run_all_checks.py <検査したいプロジェクトのフォルダ>

出力:
    security_report.xlsx (作品6が見つかった場合のみ)
    license_report.xlsx
"""

import argparse
import importlib.util
import sys
from pathlib import Path

THIS_DIR = Path(__file__).resolve().parent

# 兄弟フォルダとして想定するフォルダ名の候補(手動でリネームしているケースも考慮)
_SECURITY_TOOL_CANDIDATES = (
    "work6-security-self-check-tool",
    "security-self-check-tool",  # 旧名(リネーム前のクローン用)
)


def find_security_check_script(base_dir: Path = None) -> Path:
    """兄弟フォルダから作品6(security_check.py)を探す。見つからなければNone。"""
    base_dir = base_dir or THIS_DIR.parent
    for name in _SECURITY_TOOL_CANDIDATES:
        candidate = base_dir / name / "security_check.py"
        if candidate.exists():
            return candidate
    return None


def load_module_from_path(module_path: Path, module_name: str):
    """他リポジトリのPythonファイルを、パッケージ化せずにモジュールとして読み込む。

    security_check.py は同じフォルダの checklist_data.py を import するため、
    実行中だけそのフォルダを sys.path の先頭に追加する。
    """
    spec = importlib.util.spec_from_file_location(module_name, module_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module

    sys.path.insert(0, str(module_path.parent))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.pop(0)
    return module


def run_all(target: str, security_output: str, license_output: str,
            security_script: Path = None):
    """作品6・作品7を順番に実行する。戻り値: 実行できたツール名のリスト。"""
    import license_audit  # 同じフォルダのモジュール(作品7本体)

    ran = []

    sec_path = security_script if security_script is not None else find_security_check_script()
    if sec_path is None:
        print("─ 作品6(セキュリティ公開前チェックツール)が見つかりませんでした。")
        print("  このフォルダ(work7-license-audit-tool)と同じ階層に 'work6-security-self-check-tool'")
        print("  という名前でクローンしてあると、セキュリティチェックも一緒に実行されます。")
        print("  (https://github.com/ruru105/work6-security-self-check-tool)")
        print()
    else:
        print("=" * 60)
        print("① セキュリティチェック(作品6)を実行します")
        print("=" * 60)
        sec_module = load_module_from_path(sec_path, "work6_security_check")
        sec_module.build_report(target, security_output)
        ran.append("security")
        print()

    print("=" * 60)
    print("② ライセンス監査(作品7)を実行します")
    print("=" * 60)
    license_audit.build_report(target, license_output)
    ran.append("license")

    print()
    if "security" in ran:
        print(f"すべて完了しました: {security_output} / {license_output}")
    else:
        print(f"ライセンス監査のみ完了しました(作品6は未検出): {license_output}")

    return ran


def main():
    parser = argparse.ArgumentParser(
        description="作品6(セキュリティ公開前チェック)と作品7(ライセンス監査)を1コマンドでまとめて実行"
    )
    parser.add_argument("target", help="検査したいプロジェクトのフォルダ")
    parser.add_argument("--security-output", default="security_report.xlsx",
                         help="作品6のレポート出力ファイル名")
    parser.add_argument("--license-output", default="license_report.xlsx",
                         help="作品7のレポート出力ファイル名")
    args = parser.parse_args()

    if not Path(args.target).is_dir():
        print(f"エラー: フォルダが見つかりません: {args.target}")
        sys.exit(1)

    run_all(args.target, args.security_output, args.license_output)


if __name__ == "__main__":
    main()
