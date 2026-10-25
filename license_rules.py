# -*- coding: utf-8 -*-
"""
ライセンス判定ルール。

PyPIから取得した「classifiers(License :: OSI Approved :: ...)」と
「license フィールド(自由記述、SPDX識別子のことも多い)」を組み合わせたテキストから、
4段階(🔴要注意 / 🟡要確認 / 🟢問題なし / ⚪不明)を判定する。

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
    (r"lesser general public|lgpl", "yellow"),
    (r"general public license|(?<![la])gpl", "red"),
    (r"mozilla public license|\bmpl\b", "yellow"),
    (r"eclipse public license|\bepl\b", "yellow"),
    (r"artistic license", "yellow"),
    (r"other/proprietary|proprietary", "yellow"),
    (r"creative commons|\bcc-by\b|\bcc by\b", "yellow"),
    (r"\bmit license\b|\bmit\b", "green"),
    (r"\bbsd\b", "green"),
    (r"\bapache\b", "green"),
    (r"\bisc license\b|\bisc\b", "green"),
    (r"python software foundation", "green"),
    (r"\bunlicense\b", "green"),
    (r"\bzlib\b", "green"),
    (r"public domain", "green"),
    (r"freely distributable", "green"),
)


def classify_license(classifiers: list, license_field: Optional[str]) -> Tuple[str, str]:
    """classifiers(PyPIのTrove classifier一覧)とlicenseフィールドから段階を判定する。

    戻り値: (level, matched_text)
        level: "red" / "yellow" / "green" / "gray"
        matched_text: 判定の根拠にした実際の文字列(レポートに表示用)。不明な場合は空文字。
    """
    license_classifiers = [c for c in classifiers if c.startswith("License ::")]
    combined_parts = list(license_classifiers)
    if license_field:
        combined_parts.append(license_field)

    combined_text = " / ".join(combined_parts)
    lowered = combined_text.lower()

    # licenseフィールドにライセンス全文(数百〜数千文字)がそのまま入っていることがあるため、
    # レポート表示用には短く切り詰める(判定自体は切り詰め前の全文に対して行う)
    display_text = combined_text.strip().replace("\n", " ")
    if len(display_text) > 120:
        display_text = display_text[:120] + "…(省略)"

    for pattern, level in _RULES:
        if re.search(pattern, lowered):
            return level, display_text if display_text else "(ライセンス表記なし)"

    return "gray", display_text if display_text else "(ライセンス情報が見つかりませんでした)"
