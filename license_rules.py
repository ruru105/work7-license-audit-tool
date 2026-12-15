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


class _SpdxSyntaxError(ValueError):
    """SPDX式として解釈できない(括弧の対応が取れない等)。"""


_SPDX_TOKEN = re.compile(r"\(|\)|[^\s()]+")


def _worse(a: str, b: str) -> str:
    return a if _SEVERITY[a] >= _SEVERITY[b] else b


def _evaluate_spdx(expression: str) -> str:
    """SPDX式を、演算子の優先順位(WITH > AND > OR)と括弧を守って評価する。

    - "A OR B": 利用者がどちらかを選べる → 条件のゆるい方
      (ただし判定できない選択肢しか残らなければ「不明」)
    - "A AND B": 両方の条件に従う必要がある → 条件の厳しい方
      (判定できない部分は「不明」として扱い、安全側に倒す)
    戻り値は "red" / "yellow" / "green" / "gray"。構文が壊れていれば _SpdxSyntaxError。
    """
    tokens = _SPDX_TOKEN.findall(expression)
    pos = 0

    def peek() -> Optional[str]:
        return tokens[pos] if pos < len(tokens) else None

    def parse_or() -> str:
        nonlocal pos
        options = [parse_and()]
        while (peek() or "").upper() == "OR":
            pos += 1
            options.append(parse_and())
        known = [lv for lv in options if lv != "gray"]
        if not known:
            return "gray"
        return min(known, key=lambda lv: _SEVERITY[lv])

    def parse_and() -> str:
        nonlocal pos
        level = parse_term()
        while (peek() or "").upper() == "AND":
            pos += 1
            level = _worse(level, parse_term())
        return level

    def parse_term() -> str:
        nonlocal pos
        tok = peek()
        if tok is None or tok == ")" or tok.upper() in ("AND", "OR", "WITH"):
            raise _SpdxSyntaxError(expression)
        if tok == "(":
            pos += 1
            level = parse_or()
            if peek() != ")":
                raise _SpdxSyntaxError(expression)
            pos += 1
            return level
        words = [tok]
        pos += 1
        # "GPL-2.0-only WITH Classpath-exception-2.0" のような例外付きの指定は1つのライセンスとして扱う
        while (peek() or "").upper() == "WITH":
            pos += 1
            nxt = peek()
            if nxt is None or nxt in ("(", ")"):
                raise _SpdxSyntaxError(expression)
            words += ["WITH", nxt]
            pos += 1
        level = _match_rules(" ".join(words))
        return level if level is not None else "gray"

    result = parse_or()
    if pos != len(tokens):
        raise _SpdxSyntaxError(expression)
    return result


# 括弧を含む式や、AND と OR が混ざった式は、自動判定の結果が
# 「問題なし」でも人の確認に回す(どの組み合わせを選ぶかで義務が変わるため)
_COMPLEX_NOTE = "(括弧や AND/OR が組み合わさった複合ライセンス式のため、自動判定せず要確認にしています)"
_SYNTAX_NOTE = "(括弧の対応などが崩れていて式として読み取れないため、要確認にしています)"


def _is_complex_spdx(expression: str) -> bool:
    upper = expression.upper()
    has_and = re.search(r"\bAND\b", upper) is not None
    has_or = re.search(r"\bOR\b", upper) is not None
    return "(" in expression or ")" in expression or (has_and and has_or)


def _classify_spdx(expression: str) -> Tuple[Optional[str], str]:
    """SPDX形式のライセンス式を判定する。

    戻り値: (level, note)
        level: 判定結果。どの部分も判定できなければNone
        note: 要確認に引き上げた理由(レポートの表示に添える)。引き上げなければ空文字
    """
    try:
        level = _evaluate_spdx(expression)
    except _SpdxSyntaxError:
        # 括弧の対応が取れないなど、式として読めない場合は推測せず要確認にする
        return "yellow", _SYNTAX_NOTE
    if level == "gray":
        return None, ""
    if _is_complex_spdx(expression) and level == "green":
        return "yellow", _COMPLEX_NOTE
    return level, ""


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
        level, note = _classify_spdx(license_expression)
        if level is not None:
            shown = _shorten(license_expression)
            if note:
                shown = f"{shown} {note}"
            return level, shown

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
