# -*- coding: utf-8 -*-
"""
ライセンス判定ルール。

PyPIから取得した次の3種類の情報から、4段階(🔴要注意 / 🟡要確認 / 🟢問題なし / ⚪不明)を判定する。
信頼できる順に調べ、最初に判定できた情報を採用する。

1. license_expression(SPDX形式のライセンス式。例: "MIT", "Apache-2.0 OR BSD-3-Clause")
   近年のパッケージはこちらに正式なライセンスを書く(PEP 639)
2. classifiers の "License :: ..." の行(PyPIの公式な分類)
3. license フィールド(自由記述)。ライセンス全文や、同梱している他のソフトの
   ライセンス文がまるごと入っていることがあるため、先頭の1行だけを使う

判定は "既知のキーワードに部分一致するか" という単純なルールであり、
法的なライセンス解釈を保証するものではない。最終判断は人が行うことを前提にしている。
"""

from __future__ import annotations

import re
from typing import Optional, Tuple

LEVEL_LABEL_JA = {
    "red": "🔴 要注意",
    "yellow": "🟡 要確認",
    "green": "🟢 問題なし",
    "gray": "⚪ 不明",
}

# 判定理由の日本語説明(レポートに添える)
LEVEL_REASON_JA = {
    "red": "コピーレフトが強いライセンスです。自分のコードに組み込んで配布する場合、ソースコード公開義務が生じる可能性があります",
    "yellow": "条件付きのライセンスです。組み込み方(リンクの形態・改変の有無など)によっては注意が必要です",
    "green": "商用利用・改変・再配布に関する制約が比較的少ないライセンスです",
    "gray": "ライセンス情報を自動判定できませんでした。ライブラリの配布ページ等で手動確認してください",
}

# 優先順位つきのキーワードルール。上から順に調べ、最初にマッチした段階を採用する。
# (LGPL/AGPLは"GPL"という文字列を含むため、先に判定する必要がある)
_RULES: Tuple[Tuple[str, str], ...] = (
    (r"affero|agpl", "red"),
    (r"lesser general public|library general public|lgpl", "yellow"),
    # 「GPL-compatible(GPLと両立できる)」はGPLそのものではないため除外する
    (r"general public license|(?<![la])gpl(?![- ]?compatible)", "red"),
    (r"mozilla public license|\bmpl\b", "yellow"),
    (r"eclipse public license|\bepl\b", "yellow"),
    (r"artistic license", "yellow"),
    (r"other/proprietary|proprietary", "yellow"),
    (r"creative commons|\bcc-by\b|\bcc by\b", "yellow"),
    (r"\bmit license\b|\bmit\b", "green"),
    (r"\bbsd\b|\b0bsd\b", "green"),
    (r"\bapache\b", "green"),
    (r"\bisc license\b|\bisc\b", "green"),
    (r"python software foundation|\bpsf\b", "green"),
    (r"\bunlicense\b", "green"),
    (r"\bzlib\b", "green"),
    (r"public domain|\bcc0\b", "green"),
    (r"freely distributable", "green"),
)

# 厳しさの順(数字が大きいほど注意が必要)
_SEVERITY = {"green": 0, "yellow": 1, "gray": 2, "red": 3}

_DISPLAY_MAX = 120


def _match_rules(text: str) -> Optional[str]:
    """テキストをルールに当てはめ、段階を返す。どれにも当たらなければNone。"""
    lowered = text.lower()
    for pattern, level in _RULES:
        if re.search(pattern, lowered):
            return level
    return None


def _classify_spdx(expression: str) -> Optional[str]:
    """SPDX形式のライセンス式を判定する。

    - "A OR B": 利用者がどちらかを選べる → 条件のゆるい方で判定
    - "A AND B": 両方の条件に従う必要がある → 条件の厳しい方で判定
    どの部分も判定できなければNone。
    """
    expr = expression.replace("(", " ").replace(")", " ")
    or_parts = re.split(r"\s+OR\s+", expr, flags=re.IGNORECASE)
    or_levels = []
    for part in or_parts:
        and_parts = re.split(r"\s+AND\s+", part, flags=re.IGNORECASE)
        and_levels = [_match_rules(p) for p in and_parts if p.strip()]
        if not and_levels:
            continue
        # AND の中に判定できない部分があれば、その組み合わせは「不明」扱いにする
        levels = [lv if lv is not None else "gray" for lv in and_levels]
        or_levels.append(max(levels, key=lambda lv: _SEVERITY[lv]))

    known = [lv for lv in or_levels if lv != "gray"]
    if known:
        return min(known, key=lambda lv: _SEVERITY[lv])
    return None


def _shorten(text: str) -> str:
    text = " ".join(text.split())
    if len(text) > _DISPLAY_MAX:
        return text[:_DISPLAY_MAX] + "…(省略)"
    return text


def _first_line(text: str) -> str:
    for line in text.splitlines():
        if line.strip():
            return line.strip()[:200]
    return ""


def classify_license(classifiers: list, license_field: Optional[str],
                     license_expression: Optional[str] = None) -> Tuple[str, str]:
    """ライセンス情報から段階を判定する。

    戻り値: (level, matched_text)
        level: "red" / "yellow" / "green" / "gray"
        matched_text: 判定の根拠にした情報(レポートに表示用)
    """
    # 1. license_expression(SPDX)
    if license_expression and license_expression.strip():
        level = _classify_spdx(license_expression)
        if level is not None:
            return level, _shorten(license_expression)

    # 2. classifiers(License :: ...)。複数ある場合は厳しい方を優先する(安全側)
    license_classifiers = [c for c in (classifiers or []) if c.startswith("License ::")]
    if license_classifiers:
        level = _match_rules(" / ".join(license_classifiers))
        if level is not None:
            return level, _shorten(" / ".join(license_classifiers))

    # 3. license フィールド(自由記述)。全文が入っていることがあるため先頭の1行だけを見る
    if license_field and license_field.strip():
        head = _first_line(license_field)
        level = _match_rules(head)
        if level is not None:
            return level, _shorten(head)

    # どこからも判定できなかった
    shown = [t for t in (license_expression, " / ".join(license_classifiers),
                         _first_line(license_field or "")) if t]
    if shown:
        return "gray", _shorten(" / ".join(shown))
    return "gray", "(ライセンス情報が見つかりませんでした)"
