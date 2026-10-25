# -*- coding: utf-8 -*-
"""
run_all_checks.py(作品6・作品7をまとめて実行する補助スクリプト)の自動テスト。

実際のbandit/pip-audit等は呼ばず、擬似的な security_check.py を用意して
「モジュールとして正しく読み込めるか」「正しい順番・引数で呼び出されるか」を確認する。
"""

from pathlib import Path

import run_all_checks
import license_audit


def _make_fake_security_tool(tmp_path: Path) -> Path:
    """checklist_data.py への依存も含めた、擬似的な作品6を用意する。"""
    tool_dir = tmp_path / "security-self-check-tool"
    tool_dir.mkdir()
    (tool_dir / "checklist_data.py").write_text(
        "CHECKLIST_SIZE = 100\n", encoding="utf-8"
    )
    (tool_dir / "security_check.py").write_text(
        "from checklist_data import CHECKLIST_SIZE\n"
        "\n"
        "calls = []\n"
        "\n"
        "def build_report(target, out_path):\n"
        "    calls.append((target, out_path, CHECKLIST_SIZE))\n"
        "    with open(out_path, 'w', encoding='utf-8') as f:\n"
        "        f.write(f'dummy report for {target}, checklist={CHECKLIST_SIZE}')\n",
        encoding="utf-8",
    )
    return tool_dir / "security_check.py"


def test_find_security_check_script_found(tmp_path):
    _make_fake_security_tool(tmp_path)
    found = run_all_checks.find_security_check_script(tmp_path)
    assert found is not None
    assert found.name == "security_check.py"


def test_find_security_check_script_not_found(tmp_path):
    found = run_all_checks.find_security_check_script(tmp_path)
    assert found is None


def test_load_module_from_path_resolves_sibling_import(tmp_path):
    sec_path = _make_fake_security_tool(tmp_path)
    module = run_all_checks.load_module_from_path(sec_path, "fake_security_check_for_test")

    out_file = tmp_path / "out.txt"
    module.build_report("some-target", str(out_file))

    assert out_file.exists()
    content = out_file.read_text(encoding="utf-8")
    assert "some-target" in content
    assert "checklist=100" in content  # checklist_data.py からの値が読めている


def test_run_all_with_security_tool_found(tmp_path, monkeypatch):
    sec_path = _make_fake_security_tool(tmp_path)

    license_calls = []
    monkeypatch.setattr(
        license_audit, "build_report",
        lambda target, out: license_calls.append((target, out))
    )

    sec_out = tmp_path / "security_report.xlsx"
    lic_out = tmp_path / "license_report.xlsx"
    ran = run_all_checks.run_all(
        "my-project", str(sec_out), str(lic_out), security_script=sec_path
    )

    assert ran == ["security", "license"]
    assert sec_out.exists()
    assert sec_out.read_text(encoding="utf-8") == "dummy report for my-project, checklist=100"
    assert license_calls == [("my-project", str(lic_out))]


def test_run_all_without_security_tool(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(run_all_checks, "find_security_check_script", lambda *a, **k: None)

    license_calls = []
    monkeypatch.setattr(
        license_audit, "build_report",
        lambda target, out: license_calls.append((target, out))
    )

    lic_out = tmp_path / "license_report.xlsx"
    ran = run_all_checks.run_all("my-project", "unused_security_report.xlsx", str(lic_out))

    assert ran == ["license"]
    assert license_calls == [("my-project", str(lic_out))]
    out = capsys.readouterr().out
    assert "見つかりませんでした" in out
