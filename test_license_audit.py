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
        classifiers, license_field, version, err = license_audit.fetch_package_info("requests", "2.31.0")

    assert err is None
    assert "License :: OSI Approved :: MIT License" in classifiers
    assert license_field == "MIT"
    assert version == "2.31.0"


def test_fetch_package_info_not_found():
    http_error = urllib.error.HTTPError(url="x", code=404, msg="Not Found", hdrs=None, fp=None)
    with patch("license_audit.urllib.request.urlopen", side_effect=http_error):
        classifiers, license_field, version, err = license_audit.fetch_package_info("no-such-pkg", None)

    assert classifiers == []
    assert license_field is None
    assert err is not None
    assert "見つかりません" in err


def test_fetch_package_info_connection_error():
    url_error = urllib.error.URLError("接続できません")
    with patch("license_audit.urllib.request.urlopen", side_effect=url_error):
        classifiers, license_field, version, err = license_audit.fetch_package_info("requests", None)

    assert err is not None
    assert "接続" in err


# ─────────────────────────────────────────────
# audit_requirements / build_report (fetch_package_infoをモック)
# ─────────────────────────────────────────────

def _stub_fetch(name, version=None):
    table = {
        "good-lib": (["License :: OSI Approved :: MIT License"], "MIT", "1.0.0", None),
        "copyleft-lib": (["License :: OSI Approved :: GNU General Public License v3 (GPLv3)"], None, "2.0.0", None),
        "weak-copyleft-lib": (["License :: OSI Approved :: GNU Lesser General Public License v3 (LGPLv3)"], None, "3.0.0", None),
        "missing-lib": ([], None, None, "PyPIに見つかりませんでした(missing-lib)"),
    }
    return table.get(name, ([], None, version, f"PyPIに見つかりませんでした({name})"))


def test_audit_requirements(tmp_path, monkeypatch):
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

    results = license_audit.audit_requirements(req)
    levels = {r["name"]: r["level"] for r in results}

    assert levels["good-lib"] == "green"
    assert levels["copyleft-lib"] == "red"
    assert levels["weak-copyleft-lib"] == "yellow"
    assert levels["missing-lib"] == "gray"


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
