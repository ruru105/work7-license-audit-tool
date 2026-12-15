# -*- coding: utf-8 -*-
"""
license_audit.py / license_rules.py の自動テスト。

PyPIへの実際のネットワークアクセスは、環境によっては失敗したりタイムアウトしたりして
テストが不安定になるため、fetch_package_info はモック(擬似的な応答)に差し替えてテストする。
(実際のPyPIへの疎通自体は、開発時に sample_project で手動確認済み)
"""

import json
import urllib.error
from unittest.mock import MagicMock, patch

import pytest
from openpyxl import load_workbook

import license_audit
from license_rules import classify_license


# ─────────────────────────────────────────────
# license_rules.classify_license
# ─────────────────────────────────────────────

@pytest.mark.parametrize("classifiers,license_field,expected_level", [
    (["License :: OSI Approved :: MIT License"], "MIT License", "green"),
    (["License :: OSI Approved :: BSD License"], None, "green"),
    (["License :: OSI Approved :: Apache Software License"], "Apache-2.0", "green"),
    (["License :: OSI Approved :: GNU Lesser General Public License v3 (LGPLv3)"], None, "yellow"),
    (["License :: OSI Approved :: Mozilla Public License 2.0 (MPL 2.0)"], None, "yellow"),
    (["License :: OSI Approved :: GNU General Public License v3 (GPLv3)"], None, "red"),
    (["License :: OSI Approved :: GNU Affero General Public License v3"], None, "red"),
    ([], "GPL-3.0-or-later", "red"),
    ([], "LGPL-3.0", "yellow"),
    ([], "AGPL-3.0", "red"),
    ([], None, "gray"),
    ([], "何か独自のライセンス文面", "gray"),
])
def test_classify_license(classifiers, license_field, expected_level):
    level, _matched = classify_license(classifiers, license_field)
    assert level == expected_level


@pytest.mark.parametrize("expression,expected_level", [
    ("MIT", "green"),
    ("BSD-3-Clause", "green"),
    ("0BSD", "green"),
    ("Apache-2.0 OR BSD-3-Clause", "green"),
    ("MIT OR GPL-3.0-only", "green"),        # どちらかを選べる → ゆるい方(MIT)で判定
    ("MIT AND GPL-3.0-only", "red"),         # 両方に従う → 厳しい方で判定
    ("LGPL-2.1-or-later", "yellow"),
    ("GPL-2.0-only WITH Classpath-exception-2.0", "red"),
    ("MPL-2.0", "yellow"),
])
def test_classify_license_expression(expression, expected_level):
    level, matched = classify_license([], None, expression)
    assert level == expected_level
    assert matched == expression


@pytest.mark.parametrize("expression,expected_level", [
    # AND は OR より強く結びつく。括弧をはずして OR で先に分けると、GPLの義務を見落として緑になっていた
    ("(MIT OR GPL-3.0-only) AND GPL-3.0-only", "red"),
    ("GPL-3.0-only AND (MIT OR Apache-2.0)", "red"),
    ("(GPL-3.0-only OR AGPL-3.0-only) AND MIT", "red"),
    # 自動評価では緑になる複合式も、どの組み合わせを選ぶかで義務が変わるため要確認に回す
    ("MIT AND (GPL-3.0-only OR Apache-2.0)", "yellow"),
    ("(GPL-3.0-only AND MIT) OR Apache-2.0", "yellow"),
    ("MIT AND Apache-2.0 OR BSD-3-Clause", "yellow"),
    ("(LGPL-2.1-only OR MPL-2.0) AND MIT", "yellow"),
])
def test_classify_compound_license_expression(expression, expected_level):
    level, matched = classify_license([], None, expression)
    assert level == expected_level
    assert matched.startswith(expression)


def test_compound_expression_downgraded_to_yellow_explains_why():
    level, matched = classify_license([], None, "MIT AND (GPL-3.0-only OR Apache-2.0)")
    assert level == "yellow"
    assert "複合ライセンス式" in matched


@pytest.mark.parametrize("expression", ["(MIT OR Apache-2.0", "MIT OR Apache-2.0)", "MIT AND", "OR MIT", "()"])
def test_malformed_license_expression_is_yellow_not_green(expression):
    level, matched = classify_license([], None, expression)
    assert level == "yellow"
    assert "読み取れない" in matched


def test_license_expression_takes_priority_over_other_fields():
    # license_expression があれば、それを正式なライセンスとして採用する
    level, _ = classify_license(["License :: OSI Approved :: GNU General Public License (GPL)"],
                                "GPL", "MIT")
    assert level == "green"


def test_classifier_takes_priority_over_long_license_text():
    # pandas 3.0.5 のように、license欄に同梱ソフトのライセンス全文(GPLへの言及を含む)が
    # 入っていても、公式の分類(classifier)がBSDならBSDとして判定する
    long_text = "BSD 3-Clause License\n" + "Copyright ...\n" * 50 + \
        "Python releases have also been GPL-compatible; ...\n"
    level, matched = classify_license(["License :: OSI Approved :: BSD License"], long_text)
    assert level == "green"
    assert "BSD" in matched


def test_license_field_uses_only_first_line():
    long_text = "BSD 3-Clause License\n" + "...\n" * 10 + "This bundles GNU General Public License code\n"
    level, _ = classify_license([], long_text)
    assert level == "green"


def test_gpl_compatible_is_not_gpl():
    level, _ = classify_license([], "PSF License (GPL-compatible)")
    assert level == "green"


def test_generic_classifier_falls_back_to_license_field():
    # "License :: OSI Approved" だけでは種類が分からないため、license欄で判定する
    level, _ = classify_license(["License :: OSI Approved"], "MIT")
    assert level == "green"


def test_classify_license_truncates_long_license_text():
    long_text = "LGPL " + ("x" * 500)
    level, matched = classify_license([], long_text)
    assert level == "yellow"
    assert len(matched) < 200
    assert matched.endswith("…(省略)")


# ─────────────────────────────────────────────
# parse_requirements
# ─────────────────────────────────────────────

def test_parse_requirements(tmp_path):
    req = tmp_path / "requirements.txt"
    req.write_text(
        "# コメント行\n"
        "\n"
        "requests==2.31.0\n"
        "flask>=2.0\n"
        "numpy\n"
        "-e git+https://example.com/foo.git\n"
        "-r other-requirements.txt\n",
        encoding="utf-8",
    )

    entries = license_audit.parse_requirements(req)
    by_raw = {e["raw"].strip(): e for e in entries}

    assert by_raw["requests==2.31.0"]["name"] == "requests"
    assert by_raw["requests==2.31.0"]["version"] == "2.31.0"
    assert by_raw["requests==2.31.0"]["skip_reason"] is None

    # >= はバージョンが確定しないため、pinned_versionはNone(最新版を見にいく)
    assert by_raw["flask>=2.0"]["name"] == "flask"
    assert by_raw["flask>=2.0"]["version"] is None
    assert by_raw["flask>=2.0"]["skip_reason"] is None

    assert by_raw["numpy"]["name"] == "numpy"
    assert by_raw["numpy"]["version"] is None

    assert by_raw["-e git+https://example.com/foo.git"]["skip_reason"] is not None
    assert by_raw["-r other-requirements.txt"]["skip_reason"] is not None

    # コメント・空行は結果に含まれない
    assert len(entries) == 5


# ─────────────────────────────────────────────
# parse_pyproject(PEP 621形式 / Poetry形式)
# ─────────────────────────────────────────────

def test_parse_pyproject_pep621(tmp_path):
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\n'
        'name = "demo"\n'
        'dependencies = [\n'
        '    "requests==2.31.0",\n'
        '    "flask>=2.0",\n'
        ']\n'
        '\n'
        '[project.optional-dependencies]\n'
        'db = ["psycopg2==2.9.9"]\n',
        encoding="utf-8",
    )
    entries = license_audit.parse_pyproject(pyproject)
    by_name = {e["name"]: e for e in entries if e["name"]}

    assert by_name["requests"]["version"] == "2.31.0"
    assert by_name["flask"]["version"] is None  # >= は固定されていない
    # optional-dependencies のグループも対象に含まれる
    assert by_name["psycopg2"]["version"] == "2.9.9"


def test_parse_pyproject_poetry(tmp_path):
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[tool.poetry]\n'
        'name = "demo"\n'
        '\n'
        '[tool.poetry.dependencies]\n'
        'python = "^3.9"\n'
        'requests = "^2.31.0"\n'
        'mysql-connector-python = {version = "^8.0.33"}\n'
        'local-lib = {path = "../local-lib"}\n',
        encoding="utf-8",
    )
    entries = license_audit.parse_pyproject(pyproject)
    by_name = {e["name"]: e for e in entries if e["name"]}

    # "python" キー自体はPyPIパッケージではないため対象に含まれない
    assert "python" not in by_name
    # Poetryのバージョン指定(^, ~)は範囲指定のため、常に最新版判定(version=None)
    assert by_name["requests"]["version"] is None
    assert by_name["mysql-connector-python"]["version"] is None

    # path指定のローカルパッケージは対象外として扱う
    skipped = [e for e in entries if e["name"] is None]
    assert any("git/path/url" in e["skip_reason"] for e in skipped)


# ─────────────────────────────────────────────
# fetch_package_info (urlopenをモック)
# ─────────────────────────────────────────────

def _fake_response(payload: dict):
    """urllib.request.urlopen(...) の with 文に対応する偽のレスポンスを作る。"""
    resp = MagicMock()
    resp.read.return_value = json.dumps(payload).encode("utf-8")
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = False
    return resp


def test_fetch_package_info_success():
    payload = {
        "info": {
            "classifiers": ["License :: OSI Approved :: MIT License"],
            "license": "MIT",
            "version": "2.31.0",
        }
    }
    with patch("license_audit.urllib.request.urlopen", return_value=_fake_response(payload)):
        classifiers, license_field, license_expr, version, err = license_audit.fetch_package_info("requests", "2.31.0")

    assert err is None
    assert "License :: OSI Approved :: MIT License" in classifiers
    assert license_field == "MIT"
    assert license_expr is None
    assert version == "2.31.0"


def test_fetch_package_info_reads_license_expression():
    payload = {"info": {"classifiers": [], "license": None,
                        "license_expression": "BSD-3-Clause", "version": "3.1.0"}}
    with patch("license_audit.urllib.request.urlopen", return_value=_fake_response(payload)):
        classifiers, license_field, license_expr, version, err = license_audit.fetch_package_info("pandas", None)
    assert err is None
    assert license_expr == "BSD-3-Clause"


def test_fetch_package_info_not_found():
    http_error = urllib.error.HTTPError(url="x", code=404, msg="Not Found", hdrs=None, fp=None)
    with patch("license_audit.urllib.request.urlopen", side_effect=http_error):
        classifiers, license_field, license_expr, version, err = license_audit.fetch_package_info("no-such-pkg", None)

    assert classifiers == []
    assert license_field is None
    assert err is not None
    assert "見つかりません" in err


def test_fetch_package_info_connection_error():
    url_error = urllib.error.URLError("接続できません")
    with patch("license_audit.urllib.request.urlopen", side_effect=url_error):
        classifiers, license_field, license_expr, version, err = license_audit.fetch_package_info("requests", None)

    assert err is not None
    assert "接続" in err


# ─────────────────────────────────────────────
# audit_dependency_file / build_report (fetch_package_infoをモック)
# ─────────────────────────────────────────────

def _stub_fetch(name, version=None):
    table = {
        "good-lib": (["License :: OSI Approved :: MIT License"], "MIT", None, "1.0.0", None),
        "copyleft-lib": (["License :: OSI Approved :: GNU General Public License v3 (GPLv3)"], None, None, "2.0.0", None),
        "weak-copyleft-lib": (["License :: OSI Approved :: GNU Lesser General Public License v3 (LGPLv3)"], None, None, "3.0.0", None),
        "missing-lib": ([], None, None, None, "PyPIに見つかりませんでした(missing-lib)"),
        "modern-lib": ([], None, "BSD-3-Clause", "4.0.0", None),
    }
    return table.get(name, ([], None, None, version, f"PyPIに見つかりませんでした({name})"))


def test_audit_dependency_file_requirements(tmp_path, monkeypatch):
    req = tmp_path / "requirements.txt"
    req.write_text(
        "good-lib==1.0.0\n"
        "copyleft-lib==2.0.0\n"
        "weak-copyleft-lib==3.0.0\n"
        "missing-lib==9.9.9\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(license_audit, "fetch_package_info", _stub_fetch)
    monkeypatch.setattr(license_audit.time, "sleep", lambda *_: None)

    results = license_audit.audit_dependency_file(req, "requirements")
    levels = {r["name"]: r["level"] for r in results}

    assert levels["good-lib"] == "green"
    assert levels["copyleft-lib"] == "red"
    assert levels["weak-copyleft-lib"] == "yellow"
    assert levels["missing-lib"] == "gray"


def test_audit_uses_license_expression(tmp_path, monkeypatch):
    req = tmp_path / "requirements.txt"
    req.write_text("modern-lib==4.0.0\n", encoding="utf-8")
    monkeypatch.setattr(license_audit, "fetch_package_info", _stub_fetch)
    monkeypatch.setattr(license_audit.time, "sleep", lambda *_: None)
    results = license_audit.audit_dependency_file(req, "requirements")
    assert results[0]["level"] == "green"
    assert results[0]["matched"] == "BSD-3-Clause"


def test_audit_dependency_file_pyproject(tmp_path, monkeypatch):
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\n'
        'name = "demo"\n'
        'dependencies = ["good-lib==1.0.0", "copyleft-lib==2.0.0"]\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(license_audit, "fetch_package_info", _stub_fetch)
    monkeypatch.setattr(license_audit.time, "sleep", lambda *_: None)

    results = license_audit.audit_dependency_file(pyproject, "pyproject")
    levels = {r["name"]: r["level"] for r in results}

    assert levels["good-lib"] == "green"
    assert levels["copyleft-lib"] == "red"


def test_find_dependency_file_prefers_requirements(tmp_path):
    (tmp_path / "requirements.txt").write_text("good-lib==1.0.0\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text('[project]\ndependencies = []\n', encoding="utf-8")

    path, kind = license_audit.find_dependency_file(tmp_path)
    assert kind == "requirements"
    assert path.name == "requirements.txt"


def test_find_dependency_file_falls_back_to_pyproject(tmp_path):
    (tmp_path / "pyproject.toml").write_text('[project]\ndependencies = []\n', encoding="utf-8")

    path, kind = license_audit.find_dependency_file(tmp_path)
    assert kind == "pyproject"
    assert path.name == "pyproject.toml"


def test_find_dependency_file_none(tmp_path):
    path, kind = license_audit.find_dependency_file(tmp_path)
    assert path is None
    assert kind is None


def test_build_report_creates_expected_sheets(tmp_path, monkeypatch):
    project_dir = tmp_path / "proj"
    project_dir.mkdir()
    (project_dir / "requirements.txt").write_text(
        "good-lib==1.0.0\ncopyleft-lib==2.0.0\n", encoding="utf-8"
    )
    monkeypatch.setattr(license_audit, "fetch_package_info", _stub_fetch)
    monkeypatch.setattr(license_audit.time, "sleep", lambda *_: None)

    out_path = tmp_path / "report.xlsx"
    license_audit.build_report(str(project_dir), str(out_path))

    assert out_path.exists()
    wb = load_workbook(out_path)
    assert wb.sheetnames == ["検査結果サマリー", "依存ライブラリ一覧"]

    detail_ws = wb["依存ライブラリ一覧"]
    rows = list(detail_ws.iter_rows(values_only=True))
    header = rows[0]
    assert header == ("判定", "ライブラリ名", "バージョン", "検出したライセンス表記", "補足")
    names_in_report = {row[1] for row in rows[1:]}
    assert names_in_report == {"good-lib", "copyleft-lib"}


def test_build_report_missing_requirements_file_exits(tmp_path, capsys):
    empty_dir = tmp_path / "empty"
    empty_dir.mkdir()
    with pytest.raises(SystemExit):
        license_audit.build_report(str(empty_dir), str(tmp_path / "out.xlsx"))
    assert "見つかりません" in capsys.readouterr().out
