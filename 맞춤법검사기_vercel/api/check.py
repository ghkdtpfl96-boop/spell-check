# -*- coding: utf-8 -*-
"""Vercel 서버리스 함수: POST /api/check
브라우저(index.html)가 보낸 문장을 다음/바른한글/LanguageTool 로 검사해 JSON 반환."""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import requests
import spell_checker as sc
from http.server import BaseHTTPRequestHandler


def _apply(text, issues):
    out = text
    for it in issues:
        if it.original and it.suggestions:
            out = out.replace(it.original, it.suggestions[0])
    return out


def run_checks(text: str, lang: str, strict: bool) -> dict:
    text = (text or "").strip()
    if not text:
        return {"error": "빈 문장입니다."}

    session = requests.Session()
    session.verify = False
    try:
        import urllib3
        urllib3.disable_warnings()
    except Exception:
        pass

    if lang == "auto":
        lang = sc.detect_lang(text)
    result = {"lang": lang, "input": text}

    def dump(issues):
        return [{"original": i.original, "suggestions": i.suggestions,
                 "message": i.message,
                 "category": getattr(i, "category", "")} for i in issues]

    if lang == "ko":
        daum = sc.check_daum(text, session)
        pnu = sc.check_pnu(text, session, strict=strict)
        result["daum"] = dump(daum)
        result["pnu"] = dump(pnu)
        result["fixed"] = _apply(text, pnu or daum)   # 교정문: 바른한글 우선
    else:
        lt = sc.check_languagetool(text, session, lang="en-US")
        result["languagetool"] = dump(lt)
        result["fixed"] = _apply(text, lt)
    return result


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            n = int(self.headers.get("content-length", 0))
            payload = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
            res = run_checks(payload.get("text", ""),
                             payload.get("lang", "auto"),
                             bool(payload.get("strict", True)))
        except Exception as e:  # noqa: BLE001
            res = {"error": str(e)}
        body = json.dumps(res, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
