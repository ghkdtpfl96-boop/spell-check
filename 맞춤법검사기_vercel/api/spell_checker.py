#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
맞춤법 검사기 (Korean + English spell/grammar checker)
=====================================================

한국어  : 다음(Daum) 맞춤법 검사기를 기본으로, 바른한글(부산대 엔진)로 크로스체크
영어    : LanguageTool 공개 API 사용

사용 예)
    python spell_checker.py --text "외않되 나는 학생 이에요"
    python spell_checker.py --file memo.txt
    python spell_checker.py --text "I has a apple." --lang en
    echo "안되요" | python spell_checker.py
    python spell_checker.py --text "..." --json

설치)
    pip install requests beautifulsoup4

참고 사이트
    - 다음 맞춤법 검사기 : https://alldic.daum.net/grammar_checker.do
    - 바른한글(구 한국어 맞춤법/문법 검사기) : https://nara-speller.co.kr/speller/
    - LanguageTool : https://languagetool.org/
"""

from __future__ import annotations

import argparse
import html as _htmllib
import json
import re
import sys
from dataclasses import dataclass, field, asdict
from typing import List, Optional

try:
    import requests
except ImportError:
    sys.exit("requests 모듈이 필요합니다.  ->  pip install requests beautifulsoup4")

try:
    from bs4 import BeautifulSoup
    _HAS_BS4 = True
except ImportError:
    _HAS_BS4 = False


# --------------------------------------------------------------------------- #
#  설정
# --------------------------------------------------------------------------- #
DAUM_URL = "https://alldic.daum.net/grammar_checker.do"
# 바른한글(구 부산대 엔진) 신 API. JSON 요청/응답.
#   요청 : {"text": "...", "isStrictCheck": true}
#   응답 : {"str":..., "errInfo":[{orgStr, candWord, help, start, end,...}],
#          "totalPageCnt":N, "remaningText":"남은 글"}
PNU_URL = "https://nara-speller.co.kr/api/check"
LANGUAGETOOL_URL = "https://api.languagetool.org/v2/check"

DAUM_MAX = 1000     # 다음 검사기 1회 최대 글자수
PNU_MAX = 500       # 부산대 엔진 1회 권장 글자수

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
}
TIMEOUT = 20


# --------------------------------------------------------------------------- #
#  공통 자료구조
# --------------------------------------------------------------------------- #
@dataclass
class Issue:
    """검출된 하나의 교정 항목."""
    checker: str                       # 어느 검사기가 찾았는지
    original: str                      # 원래(틀린) 표현
    suggestions: List[str] = field(default_factory=list)   # 대안
    message: str = ""                  # 도움말/설명
    category: str = ""                 # 오류 종류(색상 구분용): spell/space/grammar 등

    def suggest_str(self) -> str:
        return " / ".join(s for s in self.suggestions if s) or "(제안 없음)"


# --------------------------------------------------------------------------- #
#  유틸
# --------------------------------------------------------------------------- #
def _strip_html(s: str) -> str:
    s = _htmllib.unescape(s or "")            # &apos; 등 엔티티 복원
    s = re.sub(r"<br\s*/?>", " ", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\s+", " ", s).strip()


def has_hangul(text: str) -> bool:
    return bool(re.search(r"[가-힣]", text))


def detect_lang(text: str) -> str:
    return "ko" if has_hangul(text) else "en"


def chunks(text: str, size: int) -> List[str]:
    """문장/공백 경계를 최대한 지키며 size 이하로 나눈다."""
    text = text.strip()
    if len(text) <= size:
        return [text] if text else []
    out, cur = [], ""
    for token in re.split(r"(\s+)", text):
        if len(cur) + len(token) > size and cur:
            out.append(cur)
            cur = token if not token.isspace() else ""
        else:
            cur += token
    if cur.strip():
        out.append(cur)
    # 그래도 너무 긴 조각은 강제 분할
    final = []
    for c in out:
        while len(c) > size:
            final.append(c[:size])
            c = c[size:]
        if c:
            final.append(c)
    return final


# --------------------------------------------------------------------------- #
#  1) 다음(Daum) 맞춤법 검사기
# --------------------------------------------------------------------------- #
def parse_daum_html(html: str) -> List[Issue]:
    """
    Daum grammar_checker.do 응답 HTML을 파싱한다.
    교정 항목은 <a class="txt_spell"> 요소에 data-* 속성으로 담긴다.
        data-error-input  : 원래(틀린) 표현
        data-error-output : 교정된 표현
        span[name=contents] 안의 <li> : 도움말
    """
    issues: List[Issue] = []
    if not _HAS_BS4:
        return issues
    soup = BeautifulSoup(html, "html.parser")

    for a in soup.select("a.txt_spell"):
        org = (a.get("data-error-input") or "").strip()
        out = (a.get("data-error-output") or "").strip()
        if not org and not out:
            continue
        help_items = [li.get_text(strip=True)
                      for li in a.select('span[name="contents"] li')]
        msg = " ".join(t for t in help_items if t)
        cat = (a.get("data-error-type") or "").strip()
        issues.append(Issue("다음", org, [out] if out else [], msg, cat))
    return issues


def check_daum(text: str, session: requests.Session, debug: bool = False) -> List[Issue]:
    issues: List[Issue] = []
    for part in chunks(text, DAUM_MAX):
        try:
            r = session.post(DAUM_URL, data={"sentence": part},
                             headers=HEADERS, timeout=TIMEOUT)
            r.encoding = r.apparent_encoding or "utf-8"
            if debug:
                with open("daum_debug.html", "w", encoding="utf-8") as f:
                    f.write(r.text)
                print("  [debug] 다음 응답을 daum_debug.html 에 저장했습니다.",
                      file=sys.stderr)
            issues.extend(parse_daum_html(r.text))
        except requests.RequestException as e:
            print(f"  [다음] 요청 실패: {e}", file=sys.stderr)
    return issues


# --------------------------------------------------------------------------- #
#  2) 바른한글 (부산대 엔진) - 크로스체크
# --------------------------------------------------------------------------- #
def parse_pnu_json(obj: dict) -> List[Issue]:
    """
    바른한글 /api/check 응답(JSON) 한 페이지를 파싱한다.
        errInfo: [{orgStr, candWord, help, start, end, ...}]
    candWord 안에 대안이 여러 개면 '|' 로 구분된다.
    """
    issues: List[Issue] = []
    for err in obj.get("errInfo", []):
        org = (err.get("orgStr") or "").strip()
        cand = err.get("candWord") or ""
        sug = [s.strip() for s in re.split(r"[|\n]", cand) if s.strip()]
        issues.append(Issue("바른한글", org, sug, _strip_html(err.get("help", ""))))
    return issues


def check_pnu(text: str, session: requests.Session,
              debug: bool = False, strict: bool = True) -> List[Issue]:
    """
    바른한글 신 API. 긴 글은 응답의 remaningText 를 이어서 다시 보낸다.
    """
    issues: List[Issue] = []
    remaining = text.strip()
    guard = 0
    headers = {**HEADERS, "Content-Type": "application/json",
               "Accept": "application/json"}
    while remaining and guard < 100:
        guard += 1
        try:
            r = session.post(PNU_URL,
                             data=json.dumps({"text": remaining,
                                              "isStrictCheck": strict}),
                             headers=headers, timeout=TIMEOUT)
            if debug:
                with open("pnu_debug.json", "w", encoding="utf-8") as f:
                    f.write(r.text)
                print("  [debug] 바른한글 응답 -> pnu_debug.json", file=sys.stderr)
            obj = r.json()
        except (requests.RequestException, ValueError) as e:
            print(f"  [바른한글] 요청 실패: {e}", file=sys.stderr)
            break
        issues.extend(parse_pnu_json(obj))
        nxt = (obj.get("remaningText") or "").strip()
        if nxt == remaining:      # 진행이 없으면 중단(무한루프 방지)
            break
        remaining = nxt
    return issues


# --------------------------------------------------------------------------- #
#  3) 영어 - LanguageTool
# --------------------------------------------------------------------------- #
def check_languagetool(text: str, session: requests.Session,
                       lang: str = "en-US") -> List[Issue]:
    issues: List[Issue] = []
    try:
        r = session.post(LANGUAGETOOL_URL,
                         data={"text": text, "language": lang},
                         headers=HEADERS, timeout=TIMEOUT)
        data = r.json()
    except (requests.RequestException, ValueError) as e:
        print(f"  [LanguageTool] 요청 실패: {e}", file=sys.stderr)
        return issues
    for m in data.get("matches", []):
        ctx = m.get("context", {})
        off = ctx.get("offset", 0)
        length = ctx.get("length", 0)
        original = ctx.get("text", "")[off:off + length] if ctx else ""
        sug = [rep.get("value", "") for rep in m.get("replacements", [])][:5]
        issues.append(Issue("LanguageTool", original or "(문맥)", sug,
                            m.get("message", "")))
    return issues


# --------------------------------------------------------------------------- #
#  출력
# --------------------------------------------------------------------------- #
def print_issue_list(title: str, issues: List[Issue]) -> None:
    print(f"\n■ {title}  ({len(issues)}건)")
    if not issues:
        print("   교정할 내용을 찾지 못했습니다.")
        return
    for i, it in enumerate(issues, 1):
        print(f"   {i}. '{it.original}'  ->  {it.suggest_str()}")
        if it.message:
            print(f"      · {it.message}")


def cross_check_summary(daum: List[Issue], pnu: List[Issue]) -> None:
    daum_words = {i.original for i in daum}
    pnu_words = {i.original for i in pnu}
    both = daum_words & pnu_words
    only_daum = daum_words - pnu_words
    only_pnu = pnu_words - daum_words
    print("\n■ 크로스체크 요약")
    print(f"   · 두 검사기 공통 지적 : {', '.join(sorted(both)) or '없음'}")
    print(f"   · 다음만 지적         : {', '.join(sorted(only_daum)) or '없음'}")
    print(f"   · 바른한글만 지적     : {', '.join(sorted(only_pnu)) or '없음'}")
    if both:
        print("   → 공통으로 지적된 항목은 실제 오류일 가능성이 높습니다.")


# --------------------------------------------------------------------------- #
#  메인
# --------------------------------------------------------------------------- #
def run(text: str, lang: str, as_json: bool, debug: bool,
        insecure: bool = False) -> None:
    text = text.strip()
    if not text:
        sys.exit("검사할 텍스트가 없습니다.")

    if lang == "auto":
        lang = detect_lang(text)

    session = requests.Session()
    if insecure:
        session.verify = False
        try:
            import urllib3
            urllib3.disable_warnings()
        except Exception:
            pass
    result = {"language": lang, "input": text}

    if lang == "ko":
        daum = check_daum(text, session, debug=debug)
        pnu = check_pnu(text, session, debug=debug)
        if as_json:
            result["daum"] = [asdict(i) for i in daum]
            result["barunhangeul"] = [asdict(i) for i in pnu]
        else:
            print(f"\n검사 언어: 한국어\n원문: {text}")
            print_issue_list("다음(Daum) 맞춤법 검사기", daum)
            print_issue_list("바른한글 (크로스체크)", pnu)
            cross_check_summary(daum, pnu)
    else:
        lt = check_languagetool(text, session, lang="en-US")
        if as_json:
            result["languagetool"] = [asdict(i) for i in lt]
        else:
            print(f"\n검사 언어: 영어\n원문: {text}")
            print_issue_list("LanguageTool", lt)

    if as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))


def main() -> None:
    p = argparse.ArgumentParser(
        description="한국어(다음+바른한글 크로스체크) / 영어(LanguageTool) 맞춤법 검사기")
    src = p.add_mutually_exclusive_group()
    src.add_argument("--text", "-t", help="검사할 문장")
    src.add_argument("--file", "-f", help="검사할 텍스트 파일 경로")
    p.add_argument("--lang", "-l", choices=["auto", "ko", "en"], default="auto",
                   help="언어 (기본 auto: 한글 포함이면 ko)")
    p.add_argument("--json", action="store_true", help="JSON으로 출력")
    p.add_argument("--debug", action="store_true",
                   help="다음 파싱 실패 시 응답 HTML을 daum_debug.html로 저장")
    p.add_argument("--insecure", "-k", action="store_true",
                   help="SSL 인증서 검증 끄기 (회사 프록시/SSL검사 환경용)")
    args = p.parse_args()

    if args.text is not None:
        text = args.text
    elif args.file:
        with open(args.file, encoding="utf-8") as fh:
            text = fh.read()
    elif not sys.stdin.isatty():
        text = sys.stdin.read()
    else:
        text = input("검사할 문장을 입력하세요: ")

    run(text, args.lang, args.json, args.debug, args.insecure)


if __name__ == "__main__":
    main()
