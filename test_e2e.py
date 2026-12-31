#!/usr/bin/env python3
"""수능 D-100: 수험생 생존기 — Playwright E2E 검증.

데스크톱(1440×900)과 모바일(390×844)에서 실제로 한 판을 끝까지 플레이하며
10턴 + D-DAY 선택, 게이지 변동·일기 피드백, 9모 중간 점검, 엔딩 도감 해금,
reload 후 기록 유지, 2회차 다른 루트·조기 하차 엔딩, 결과 복사(클립보드),
콘솔 에러 0, 외부 요청 0, 가로 오버플로 0 을 확인한다.

실행:
    python3 test_e2e.py                 # 로컬 검증
    python3 test_e2e.py --live          # 배포된 GitHub Pages 스모크 검증
스크린샷: CSAT_SHOTS_DIR (기본 test-artifacts/screenshots)
"""
import hashlib
import http.server
import json
import os
import pathlib
import re
import socketserver
import sys
import threading
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
ART_DIR = ROOT / "test-artifacts"
SHOTS_DIR = pathlib.Path(os.environ.get("CSAT_SHOTS_DIR", str(ART_DIR / "screenshots")))
SHOTS_DIR.mkdir(parents=True, exist_ok=True)
ART_DIR.mkdir(parents=True, exist_ok=True)

LIVE_URL = "https://zciop.github.io/csat-d100/"
STORE_KEY = "csat-d100.v1"

# Chromium 런타임 라이브러리를 기본 경로 밖에 따로 풀어 둔 환경이라면
# PLAYWRIGHT_EXTRA_LIBS=<경로> 로 알려 주면 자동으로 LD_LIBRARY_PATH에 붙인다. 일반 PC·CI에는 필요 없다.
_EXTRA_LIBS = os.environ.get("PLAYWRIGHT_EXTRA_LIBS")
if _EXTRA_LIBS and pathlib.Path(_EXTRA_LIBS).exists():
    _lib = pathlib.Path(_EXTRA_LIBS)
    _paths = [
        str(_lib / "usr" / "lib" / "x86_64-linux-gnu"),
        str(_lib / "lib" / "x86_64-linux-gnu"),
    ]
    _cur = os.environ.get("LD_LIBRARY_PATH")
    os.environ["LD_LIBRARY_PATH"] = ":".join(_paths + ([_cur] if _cur else []))

from playwright.sync_api import sync_playwright  # noqa: E402

STAT_KEYS = ["academic", "health", "mental", "focus"]
STAT_LABEL = {"academic": "실력", "health": "체력", "mental": "멘탈", "focus": "집중력"}
DAYS = ["D-100", "D-90", "D-80", "D-70", "D-60", "D-50", "D-40", "D-30", "D-20", "D-10", "D-DAY"]
INIT = {"academic": 42, "health": 70, "mental": 62, "focus": 58}

ENDING_META = {
    "top_scorer": ("전국 수석 입학", "전설"),
    "proud_choice": ("소신 지원 성공", "희귀"),
    "allnight_reversal": ("밤샘 역전극", "희귀"),
    "mental_defense": ("멘탈 방어 완주", "희귀"),
    "hidden_balance": ("수능은 체력전", "히든"),
    "retake": ("반수 결심", "일반"),
    "peaceful_retry": ("평화로운 재도전", "일반"),
    "burnout": ("체력 방전 조기 하차", "조기 하차"),
}

# 결정론적 플레이 루트 (선택지 인덱스 0/1/2)
ROUTES = {
    # 실력 94 · 체력 52 · 멘탈 93 · 집중력 82 -> 전국 수석 입학
    "top_scorer": [0, 0, 0, 1, 0, 1, 1, 0, 0, 0, 0],
    # 체력이 10턴째에 0 -> 체력 방전 조기 하차 (D-DAY 전에 종료)
    "burnout": [2, 0, 0, 2, 0, 2, 1, 0, 1, 1],
    # 실력 73 · 체력 93 · 멘탈 100 · 집중력 83 -> 숨은 엔딩 '수능은 체력전'
    "hidden_balance": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
    # 실력 82 · 체력 62 · 멘탈 91 · 집중력 84 -> 소신 지원 성공
    "proud_choice": [0, 0, 0, 2, 0, 1, 0, 0, 0, 0, 0],
}

PASS = 0
FAILS = []
REPORT = {"checks": [], "shots": [], "suites": {}}


def check(cond, label, detail=""):
    global PASS
    if cond:
        PASS += 1
        REPORT["checks"].append({"ok": True, "label": label})
    else:
        FAILS.append(f"{label} — {detail}")
        REPORT["checks"].append({"ok": False, "label": label, "detail": detail})
        print(f"  [FAIL] {label} — {detail}")


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=str(ROOT), **kw)

    def log_message(self, *a):
        pass


def start_server():
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), QuietHandler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def shot(page, name, full_page=False, selector=None):
    path = SHOTS_DIR / name
    if selector:
        page.locator(selector).screenshot(path=str(path))
    else:
        page.screenshot(path=str(path), full_page=full_page)
    REPORT["shots"].append(str(path))
    return str(path)


def overflow_px(page):
    return page.evaluate("document.documentElement.scrollWidth - window.innerWidth")


def read_store(page):
    raw = page.evaluate("(k) => localStorage.getItem(k)", STORE_KEY)
    return json.loads(raw) if raw else None


# --------------------------------------------------------------------------
# 정적 검사 (파일 자체)
# --------------------------------------------------------------------------
def run_static_checks():
    print("\n=== static file checks ===")
    html_path = ROOT / "index.html"
    html = html_path.read_text(encoding="utf-8")
    check(html_path.exists() and len(html) > 20000, "index.html 존재·분량", f"{len(html)} chars")
    check("<title>수능 D-100: 수험생 생존기</title>" in html, "title 태그 = 수능 D-100: 수험생 생존기")
    check('lang="ko"' in html and "viewport" in html, "lang=ko · viewport 메타")
    check("csat-d100.v1" in html, "localStorage 키 csat-d100.v1")
    # 외부 리소스 0 (단일 파일)
    ext_tags = re.findall(r"<(?:script|link|img|iframe|video|audio|source|object|embed)\b[^>]*(?:src|href)\s*=\s*[\"']https?://", html, flags=re.I)
    check(len(ext_tags) == 0, "외부 리소스 태그 0", str(ext_tags[:3]))
    check("@import" not in html and "url(http" not in html, "CSS @import·url(http 0")
    check(len(re.findall(r"<script\b[^>]*\bsrc=", html, flags=re.I)) == 0, "외부 script src 0")
    # growth hook v1(#gh-hub)이 인라인 스크립트 1개(본체 + #gh-hub-script)를 추가한다.
    check(len(re.findall(r"<script\b", html, flags=re.I)) == 2, "인라인 script 2개 (본체 + growth hook)")
    for api in ("fetch(", "XMLHttpRequest", "WebSocket", "sendBeacon", "EventSource"):
        check(api not in html, f"{api} 미사용 (외부 요청 0)")
    for kw in ["9월 모의평가", "치킨", "볼펜", "수험표", "도시락", "넌 할 수 있어", "멈춘 시계", "중간 점검"]:
        check(kw in html, f"콘텐츠 키워드 포함: {kw}")
    ws = "/work" + "space"
    fu = "file:" + "//"
    for leak in [ws, fu, "zciop" + "-nk", "konagyeong", "고나" + "경", "010-", "2108" + "-1501"]:
        check(leak not in html, f"index.html 내부 경로·개인정보 미노출: {leak}")
    check((ROOT / "LICENSE").exists() and "MIT License" in (ROOT / "LICENSE").read_text(encoding="utf-8"), "LICENSE (MIT) 존재")
    check((ROOT / "README.md").exists() and len((ROOT / "README.md").read_text(encoding="utf-8")) > 500, "README.md 존재")
    for pub in ("README.md", "test_e2e.py"):
        txt = (ROOT / pub).read_text(encoding="utf-8")
        check(ws not in txt and fu not in txt, f"{pub} 내부 경로 미노출")
    REPORT["indexSha256"] = hashlib.sha256(html_path.read_bytes()).hexdigest()
    REPORT["indexBytes"] = html_path.stat().st_size


# --------------------------------------------------------------------------
# 로직 단위 검사 (?test=1 훅 사용)
# --------------------------------------------------------------------------
def run_logic_checks(page, name):
    print(f"\n=== [{name}] logic checks via __csat ===")
    turns = page.evaluate("window.__csat.turns()")
    endings = page.evaluate("window.__csat.endings()")
    init = page.evaluate("window.__csat.init()")
    check(len(turns) == 11, f"[{name}] 턴 11개 (10턴 + D-DAY)", str(len(turns)))
    check([t["day"] for t in turns] == DAYS, f"[{name}] 날짜 순서 D-100→D-DAY", str([t["day"] for t in turns]))
    check(all(2 <= len(t["choices"]) <= 3 for t in turns), f"[{name}] 모든 턴 선택지 2~3개", str([len(t["choices"]) for t in turns]))
    check(all(all(c["diary"] for c in t["choices"]) for t in turns), f"[{name}] 모든 선택지에 한 줄 일기")
    check(all(any(v != 0 for v in c["delta"].values()) for t in turns for c in t["choices"]), f"[{name}] 모든 선택지에 게이지 변동")
    scenes = [t["scene"] for t in turns]
    check(len(set(scenes)) == 11, f"[{name}] 장면 일러스트 11종 고유", str(len(set(scenes))))
    check(sum(1 for t in turns for c in t["choices"] if c["blind"]) >= 2, f"[{name}] 블라인드 선택지 2개 이상")
    check(sum(1 for t in turns for c in t["choices"] if c["hide"]) >= 2, f"[{name}] 부분 블라인드 선택지 2개 이상")
    check(sum(1 for t in turns for c in t["choices"] if c["hasCond"]) >= 2, f"[{name}] 조건부 결과 선택지 2개 이상")
    check(init == INIT, f"[{name}] 초기 게이지 42/70/62/58", str(init))
    check(len(endings) == 8 and set(e["id"] for e in endings) == set(ENDING_META), f"[{name}] 엔딩 8종 정의", str([e["id"] for e in endings]))
    for e in endings:
        title, tier = ENDING_META[e["id"]]
        check(e["title"] == title and e["tier"] == tier and len(e["desc"]) > 30, f"[{name}] 엔딩 메타 {e['id']}")

    # evaluate 경계값
    cases = [
        ({"academic": 93, "health": 35, "mental": 68, "focus": 10}, {}, "top_scorer", "top 경계 통과"),
        ({"academic": 94, "health": 52, "mental": 93, "focus": 82}, {}, "top_scorer", "전설이 히든보다 우선"),
        ({"academic": 92, "health": 65, "mental": 65, "focus": 65}, {}, "hidden_balance", "히든: 전부 65"),
        ({"academic": 85, "health": 65, "mental": 65, "focus": 65}, {}, "hidden_balance", "히든이 소신보다 우선"),
        ({"academic": 80, "health": 30, "mental": 40, "focus": 40}, {}, "allnight_reversal", "밤샘 역전 경계"),
        ({"academic": 79, "health": 50, "mental": 44, "focus": 50}, {}, "retake", "반수 경계(멘탈 44)"),
        ({"academic": 80, "health": 50, "mental": 45, "focus": 50}, {}, "proud_choice", "소신 경계(실력 80)"),
        ({"academic": 60, "health": 50, "mental": 90, "focus": 50}, {}, "mental_defense", "멘탈 방어 경계(90)"),
        ({"academic": 60, "health": 50, "mental": 89, "focus": 50}, {}, "peaceful_retry", "기본 엔딩"),
        ({"academic": 100, "health": 0, "mental": 100, "focus": 100}, {"burnout": True}, "burnout", "조기 하차 플래그"),
    ]
    for st, flags, exp, label in cases:
        got = page.evaluate("([s,f]) => window.__csat.evaluate(s,f)", [st, flags])
        check(got == exp, f"[{name}] evaluate · {label}", f"got={got} exp={exp}")

    # 전수 분석: 3^11 = 177,147 경로에서 모든 엔딩 도달 가능
    a = page.evaluate("window.__csat.analyze()")
    check(a["total"] == 177147, f"[{name}] 전수 경로 3^11", str(a["total"]))
    for eid in ENDING_META:
        check(a["counts"][eid] > 0 and a["samples"][eid] is not None, f"[{name}] 엔딩 도달 가능 · {eid}", str(a["counts"].get(eid)))
    REPORT["suites"].setdefault(name, {})["endingCounts"] = a["counts"]
    REPORT["suites"][name]["endingSamples"] = {k: v["picks"] for k, v in a["samples"].items()}

    # 루트 시뮬레이션 일치
    for eid, picks in ROUTES.items():
        sim = page.evaluate("(p) => window.__csat.simulate(p)", picks)
        check(sim["endingId"] == eid, f"[{name}] simulate 루트 → {eid}", str(sim["endingId"]))
    sim_b = page.evaluate("(p) => window.__csat.simulate(p)", ROUTES["burnout"])
    check(sim_b["early"] is True and sim_b["turnsPlayed"] < 11 and sim_b["stats"]["health"] == 0,
          f"[{name}] 조기 하차 루트: D-DAY 전 종료·체력 0", str(sim_b["turnsPlayed"]))
    return turns


# --------------------------------------------------------------------------
# 한 판 플레이 (DOM 클릭)
# --------------------------------------------------------------------------
def play_route(page, name, turns, picks, expect_ending, shots=None, capture=None):
    """picks를 따라 DOM을 클릭해 플레이한다. 엔딩 화면 도달 시 반환."""
    shots = shots or {}
    capture = capture or {}
    bonus_seen = False
    dday_seen = False
    for i, pick in enumerate(picks):
        st = page.evaluate("window.__csat.get()")
        check(st["turnIndex"] == i and st["phase"] == "event", f"[{name}] 턴 {i + 1} 진입 상태", str(st["phase"]))
        page.wait_for_selector("#choices:not([hidden]) .choice")
        t = turns[i]
        day_got = page.inner_text("#countBig").strip()
        if day_got == "D-DAY":
            dday_seen = True
        check(day_got == t["day"], f"[{name}] 턴 {i + 1} 카운트다운 {t['day']}", day_got)
        check(page.inner_text("#eventTitle").strip() == t["title"], f"[{name}] 턴 {i + 1} 제목", page.inner_text("#eventTitle"))
        check(t["day"] in page.inner_text("#cardMeta"), f"[{name}] 턴 {i + 1} 카드 메타에 날짜")
        check(page.locator("#scene svg").count() == 1, f"[{name}] 턴 {i + 1} 일러스트 SVG 렌더")
        n_choices = page.locator("#choices .choice").count()
        check(n_choices == len(t["choices"]), f"[{name}] 턴 {i + 1} 선택지 {len(t['choices'])}개", str(n_choices))

        # 힌트 칩 검증 (블라인드/부분 블라인드 포함)
        hints_dom = page.evaluate(
            """() => Array.from(document.querySelectorAll('#choices .choice')).map(b => ({
                key: b.dataset.choice,
                hints: Array.from(b.querySelectorAll('.hint')).map(h => h.textContent.trim()),
                hasTri: !!b.querySelector('.tri'),
                blind: !!b.querySelector('.hint.blind')
            }))"""
        )
        for j, c in enumerate(t["choices"]):
            h = hints_dom[j]
            if c["blind"]:
                check(h["blind"] and "결과 ?" in h["hints"][0], f"[{name}] 턴 {i + 1} 선택 {j + 1} 블라인드 칩", str(h["hints"]))
            else:
                check(len(h["hints"]) == len(c["delta"]) and h["hasTri"], f"[{name}] 턴 {i + 1} 선택 {j + 1} 증감 힌트 칩", str(h["hints"]))
                for k in c["hide"]:
                    check(any(STAT_LABEL[k] in s and "?" in s for s in h["hints"]), f"[{name}] 턴 {i + 1} 선택 {j + 1} {STAT_LABEL[k]} ? 부분 블라인드", str(h["hints"]))

        if i == 0:
            bb = page.locator("#choices .choice").first.bounding_box()
            check(bb and bb["height"] >= 52, f"[{name}] 선택 버튼 높이 52px+", str(bb and bb["height"]))
            check(overflow_px(page) <= 1, f"[{name}] 턴 1 가로 오버플로 0", f"{overflow_px(page)}px")
            page.wait_for_timeout(480)  # 등장 애니메이션 완료 후 캡처
            shot(page, shots.get("turn", f"{name}-turn.png"))
        if i == 3:
            # 선택 C(인덱스 2)는 블라인드
            check(page.locator('#choices .choice[data-choice="2"] .hint.blind').count() == 1, f"[{name}] D-70 선택 C 블라인드 칩")
            page.wait_for_timeout(420)
            shot(page, shots.get("turn4", f"{name}-turn4.png"))

        before = st["stats"]
        page.click(f'#choices .choice[data-choice="{pick}"]')
        page.wait_for_selector("#feedback:not([hidden])")
        page.wait_for_timeout(680)  # 게이지 카운트 애니메이션 완료 대기

        st2 = page.evaluate("window.__csat.get()")
        check(st2["phase"] == "feedback", f"[{name}] 턴 {i + 1} 피드백 단계")
        diary = page.inner_text("#feedback .diary p").strip()
        check(len(diary) >= 8 and diary == st2["diary"][-1]["text"], f"[{name}] 턴 {i + 1} 한 줄 일기 표시", diary)
        picked_line = page.inner_text("#feedback .picked-line")
        check(t["choices"][pick]["label"] in picked_line, f"[{name}] 턴 {i + 1} 내 선택 라벨 표시")

        # 수치 변동 칩 + 실제 게이지 변화 일치
        changed = [k for k in STAT_KEYS if before[k] != st2["stats"][k]]
        chips = page.evaluate(
            "() => Array.from(document.querySelectorAll('#feedback .delta-chip')).map(e => e.textContent.trim())"
        )
        check(len(chips) == len(changed), f"[{name}] 턴 {i + 1} 변동 칩 개수 = 변한 게이지 수", f"{chips} vs {changed}")
        for k in changed:
            d = st2["stats"][k] - before[k]
            lab = STAT_LABEL[k]
            exp_sign = "+" if d > 0 else "−"
            check(any(lab in c and f"{exp_sign}{abs(d)}" in c for c in chips), f"[{name}] 턴 {i + 1} 변동 칩 {lab} {exp_sign}{abs(d)}", str(chips))
        # DOM 게이지 숫자 = 상태
        dom_stats = {k: int(page.inner_text("#val-" + k)) for k in STAT_KEYS}
        check(dom_stats == st2["stats"], f"[{name}] 턴 {i + 1} DOM 게이지 = 상태", f"{dom_stats} vs {st2['stats']}")
        bar_w = page.evaluate("() => parseFloat(document.getElementById('bar-academic').style.width)")
        check(abs(bar_w - st2["stats"]["academic"]) < 0.01, f"[{name}] 턴 {i + 1} 게이지 바 너비 동기화", str(bar_w))
        check(all(0 <= st2["stats"][k] <= 100 for k in STAT_KEYS), f"[{name}] 턴 {i + 1} 게이지 0~100 범위")
        check(overflow_px(page) <= 1, f"[{name}] 턴 {i + 1} 피드백 가로 오버플로 0", f"{overflow_px(page)}px")

        next_label = page.inner_text("#btnNext")
        if st2["early"]:
            check(page.locator("#feedback .notice").count() == 1 and "체력이 바닥" in page.inner_text("#feedback .notice"),
                  f"[{name}] 턴 {i + 1} 체력 방전 안내 표시")
            check("성적표" in next_label, f"[{name}] 턴 {i + 1} 조기 하차 다음 버튼 라벨", next_label)
        elif i == 3:
            check("9모" in next_label and "중간 점검" in next_label, f"[{name}] D-70 다음 버튼 = 9모 중간 점검", next_label)
        elif i == len(picks) - 1:
            check("성적표" in next_label, f"[{name}] 마지막 턴 다음 버튼 = 성적표 받기", next_label)
        else:
            check("다음 날로" in next_label, f"[{name}] 턴 {i + 1} 다음 버튼 = 다음 날로", next_label)

        if capture.get("feedback_turn") == i:
            shot(page, capture["feedback_shot"], selector="#eventCard")

        page.click("#btnNext")

        if st2["early"] or i == len(picks) - 1:
            page.wait_for_selector("#screenEnding.is-active")
            break

        if i == 3:
            page.wait_for_selector("#modalBonus.is-open")
            bonus_seen = True
            page.wait_for_timeout(400)  # 모달 팝 애니메이션 완료 후
            btext = page.inner_text("#bonusBody")
            check("9월 모의평가" in page.inner_text("#modalBonus") and "예상" in btext and "등급" in btext,
                  f"[{name}] 9모 중간 점검 성적표 모달", btext[:80])
            g = page.evaluate("(a) => a>=85?1:a>=72?2:a>=58?3:a>=45?4:5", st2["stats"]["academic"])
            check(f"{g}등급" in btext, f"[{name}] 9모 예상 등급 계산 ({st2['stats']['academic']} -> {g}등급)", btext[:120])
            check(page.locator("#bonusBody .bonus-stat").count() == 4, f"[{name}] 9모 게이지 4개 요약")
            check(overflow_px(page) <= 1, f"[{name}] 9모 모달 가로 오버플로 0", f"{overflow_px(page)}px")
            shot(page, f"{name}-bonus.png")
            page.click("#btnBonusContinue")
            page.wait_for_timeout(120)
            check(page.locator("#modalBonus.is-open").count() == 0, f"[{name}] 9모 모달 닫힘")
        else:
            page.wait_for_selector("#choices:not([hidden]) .choice")

    # ---- 엔딩 화면 검증 ----
    page.wait_for_timeout(520)  # 엔딩 화면 등장 애니메이션 완료 후
    st3 = page.evaluate("window.__csat.get()")
    check(st3["screen"] == "ending" and st3["endingId"] == expect_ending, f"[{name}] 엔딩 id = {expect_ending}", str(st3["endingId"]))
    title, tier = ENDING_META[expect_ending]
    check(page.inner_text("#endingTitle").strip() == title, f"[{name}] 엔딩 제목 표시", page.inner_text("#endingTitle"))
    check(page.inner_text("#endingStamp").strip() == tier, f"[{name}] 성적표 도장 = {tier}", page.inner_text("#endingStamp"))
    check(tier in page.inner_text("#endingTier"), f"[{name}] 엔딩 등급 라벨")
    check(len(page.inner_text("#endingDesc").strip()) > 30, f"[{name}] 엔딩 서사 문단")
    check(page.locator("#repTable .rep-row").count() == 4, f"[{name}] 성적표 게이지 4행")
    for k in STAT_KEYS:
        v = int(page.inner_text(f'[data-rep="{k}"]'))
        check(v == st3["stats"][k], f"[{name}] 성적표 {STAT_LABEL[k]} 값", f"{v} vs {st3['stats'][k]}")
    check(page.inner_text("#endingDiary").strip() == st3["diary"][-1]["text"], f"[{name}] 오늘의 한 줄 = 마지막 일기")
    check(page.locator("#endingNew").is_visible(), f"[{name}] NEW 엔딩 배지 표시")
    check(f"{expect_ending}" not in page.inner_text("#endingCodexFoot"), f"[{name}] 엔딩 푸터에 내부 id 비노출")
    check("엔딩 도감" in page.inner_text("#endingCodexFoot"), f"[{name}] 엔딩 푸터 도감 카운트", page.inner_text("#endingCodexFoot"))
    check(overflow_px(page) <= 1, f"[{name}] 엔딩 화면 가로 오버플로 0", f"{overflow_px(page)}px")
    shot(page, shots.get("ending", f"{name}-ending.png"))
    shot(page, shots.get("ending_full", f"{name}-ending-full.png"), full_page=True)
    shot(page, shots.get("paper", f"{name}-ending-paper.png"), selector="#endingPaper")

    # 진행 타임라인: 엔딩 시 전부 완료 처리
    done = page.locator("#timeline .tl.done").count()
    return {"state": st3, "bonus_seen": bonus_seen, "dday_seen": dday_seen, "timeline_done": done}


def verify_copy(page, name, expect_ending, expect_count):
    exp_text = page.evaluate("window.__csat.resultText()")
    page.click("#btnCopy")
    page.wait_for_timeout(250)
    st = page.evaluate("window.__csat.get()")
    label = page.inner_text("#btnCopyLabel")
    check("복사됨" in label, f"[{name}] 복사 버튼 완료 피드백", label)
    try:
        clip = page.evaluate("navigator.clipboard.readText()")
    except Exception as e:  # noqa: BLE001
        clip = f"<err {e}>"
    check(clip == exp_text, f"[{name}] 클립보드 = 결과 텍스트", f"clip={str(clip)[:80]!r}")
    check(st["lastCopiedText"] == exp_text, f"[{name}] 결과 텍스트 상태 기록")
    title, tier = ENDING_META[expect_ending]
    check(title in exp_text and tier in exp_text, f"[{name}] 복사 텍스트에 엔딩 제목·등급")
    check("실력 " in exp_text and "체력 " in exp_text and "멘탈 " in exp_text and "집중력 " in exp_text, f"[{name}] 복사 텍스트에 4게이지")
    check(f"엔딩 도감 {expect_count}/8" in exp_text, f"[{name}] 복사 텍스트에 도감 {expect_count}/8", exp_text[-40:])
    check(LIVE_URL in exp_text, f"[{name}] 복사 텍스트에 공개 URL")
    shot(page, f"{name}-ending-copied.png")


# --------------------------------------------------------------------------
# 로컬 스위트 (데스크톱 / 모바일)
# --------------------------------------------------------------------------
def run_local_suite(browser, base, cfg):
    name = cfg["name"]
    vp = cfg["viewport"]
    print(f"\n================ [{name}] {vp['width']}x{vp['height']} ================")
    suite = {"viewport": vp, "name": name}
    REPORT["suites"][name] = suite

    ctx = browser.new_context(
        viewport=vp,
        device_scale_factor=cfg.get("dsf", 1),
        is_mobile=cfg.get("is_mobile", False),
        has_touch=cfg.get("is_mobile", False),
        locale="ko-KR",
    )
    try:
        ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=base)
    except Exception:
        pass
    page = ctx.new_page()
    console_errors, page_errors, requests = [], [], []
    page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: page_errors.append(str(e)))
    page.on("request", lambda r: requests.append(r.url))

    page.goto(f"{base}/index.html?test=1", wait_until="load")
    page.wait_for_selector("#screenStart.is-active")
    page.wait_for_timeout(480)
    page.evaluate("() => window.scrollTo(0, 0)")

    # ---------- 시작 화면 ----------
    check(page.title() == "수능 D-100: 수험생 생존기", f"[{name}] 페이지 title", page.title())
    hero = page.inner_text(".hero")
    check("수능" in hero and "D-100" in hero and "수험생 생존기" in hero, f"[{name}] 히어로 타이틀")
    check("아직 없음" in page.inner_text("#bestCard"), f"[{name}] 첫 방문 최고 기록 빈 상태", page.inner_text("#bestCard"))
    check(page.inner_text("#codexCount").strip() == "0/8", f"[{name}] 첫 방문 도감 0/8")
    check(page.locator(".legend li").count() == 4, f"[{name}] 시작 화면 4게이지 범례")
    sb = page.locator("#btnStart").bounding_box()
    check(sb and sb["height"] >= 56, f"[{name}] 시작 버튼 높이 56px+", str(sb and sb["height"]))
    fsz = page.evaluate("parseFloat(getComputedStyle(document.querySelector('.hero-tagline')).fontSize)")
    check(fsz >= 16, f"[{name}] 본문 폰트 16px+ (히어로)", str(fsz))
    ov = overflow_px(page)
    check(ov <= 1, f"[{name}] 시작 화면 가로 오버플로 0", f"{ov}px")
    shot(page, f"{name}-start.png")
    shot(page, f"{name}-start-full.png", full_page=True)
    REPORTSHOT = page.screenshot(path=str(SHOTS_DIR / f"{name}-viewport.png"))

    # ---------- 로직 검사 ----------
    turns = run_logic_checks(page, name)

    # ---------- 1회차: 주 루트 ----------
    primary = cfg["primary_route"]
    primary_ending = cfg["primary_ending"]
    page.click("#btnStart")
    page.wait_for_selector("#screenGame.is-active")
    page.wait_for_selector("#choices:not([hidden]) .choice")
    page.wait_for_timeout(480)
    st0 = page.evaluate("window.__csat.get()")
    check(st0["turnIndex"] == 0 and st0["stats"] == INIT, f"[{name}] 새 게임 초기 상태")
    card_fs = page.evaluate("parseFloat(getComputedStyle(document.querySelector('.event-text')).fontSize)")
    check(16 <= card_fs <= 18, f"[{name}] 이벤트 본문 폰트 16~18px", str(card_fs))

    res1 = play_route(
        page, name, turns, primary, primary_ending,
        shots={"turn": f"{name}-turn.png", "turn4": f"{name}-turn4.png", "ending": f"{name}-ending.png", "ending_full": f"{name}-ending-full.png"},
        capture={"feedback_turn": 1, "feedback_shot": f"{name}-feedback.png"},
    )
    check(res1["bonus_seen"], f"[{name}] 9모 중간 점검 경유")
    check(res1["dday_seen"], f"[{name}] D-DAY 카드 경유")
    check(res1["timeline_done"] == 11, f"[{name}] 엔딩 시 타임라인 11개 완료", str(res1["timeline_done"]))

    store = read_store(page)
    check(store and store.get("v") == 1, f"[{name}] localStorage v1 저장", str(store and store.get("v")))
    check(store and list(store["unlocked"].keys()) == [primary_ending], f"[{name}] 도감 해금 = {primary_ending}", str(store and list(store.get("unlocked", {}).keys())))
    check(store and store["unlocked"][primary_ending].get("at"), f"[{name}] 해금 시각 저장")
    check(store and store["plays"] == 1, f"[{name}] 플레이 1판 기록", str(store and store.get("plays")))
    check(store and store["best"]["endingId"] == primary_ending and store["best"]["academic"] == res1["state"]["stats"]["academic"],
          f"[{name}] 최고 기록 저장", str(store and store.get("best")))
    check("엔딩 도감 1/8" in page.inner_text("#endingCodexFoot"), f"[{name}] 엔딩 도감 1/8 표기")

    verify_copy(page, name, primary_ending, 1)

    # ---------- reload 후 기록 유지 ----------
    page.reload(wait_until="load")
    page.wait_for_selector("#screenStart.is-active")
    page.wait_for_timeout(480)
    check(page.inner_text("#codexCount").strip() == "1/8", f"[{name}] reload 후 도감 1/8 유지", page.inner_text("#codexCount"))
    best_text = page.inner_text("#bestCard")
    check(ENDING_META[primary_ending][0] in best_text and f"{res1['state']['stats']['academic']}" in best_text and "플레이 1판" in best_text,
          f"[{name}] reload 후 최고 기록 카드 유지", best_text)
    check(ENDING_META[primary_ending][0] in page.inner_text("#unlockedRow"), f"[{name}] 시작 화면 해금 칩 표시")
    shot(page, f"{name}-start-record.png")

    # ---------- 도감 모달 ----------
    page.click("#btnCodexStart")
    page.wait_for_selector("#modalCodex.is-open")
    page.wait_for_timeout(380)
    check(page.inner_text("#codexMeta").strip() == "1/8", f"[{name}] 도감 모달 1/8")
    unlocked_cards = page.locator("#codexGrid .cx-card.unlocked").count()
    locked_cards = page.locator("#codexGrid .cx-card.locked").count()
    check(unlocked_cards == 1 and locked_cards == 7, f"[{name}] 도감 카드 1 해금 + 7 잠금", f"{unlocked_cards}/{locked_cards}")
    check(ENDING_META[primary_ending][0] in page.inner_text("#codexGrid .cx-card.unlocked"), f"[{name}] 도감 해금 카드 제목")
    locked_texts = page.locator("#codexGrid .cx-card.locked").all_inner_texts()
    check(all("???" in s for s in locked_texts), f"[{name}] 잠금 카드 ??? 표기")
    if primary_ending != "hidden_balance":
        hidden_locked = page.locator('#codexGrid .cx-card.locked[data-tier="hidden"]').inner_text()
        check("숨은 엔딩" in hidden_locked, f"[{name}] 히든 잠금 카드 힌트", hidden_locked[:60])
        check(all("조건 ·" in s for s in page.locator('#codexGrid .cx-card.locked:not([data-tier="hidden"])').all_inner_texts()),
              f"[{name}] 잠금 카드 조건 힌트 표시")
    else:
        hidden_card = page.locator('#codexGrid .cx-card.unlocked[data-ending="hidden_balance"]').inner_text()
        check("히든" in hidden_card and "수능은 체력전" in hidden_card, f"[{name}] 히든 해금 카드 표시", hidden_card[:60])
        check(all("조건 ·" in s for s in locked_texts), f"[{name}] 잠금 카드 조건 힌트 표시")
    check(not page.locator("#codexComplete").is_visible(), f"[{name}] 미완성 시 컬렉션 완료 문구 숨김")
    ov = overflow_px(page)
    check(ov <= 1, f"[{name}] 도감 모달 가로 오버플로 0", f"{ov}px")
    shot(page, f"{name}-codex.png")
    page.click("#btnCodexClose")
    page.wait_for_timeout(120)
    check(page.locator("#modalCodex.is-open").count() == 0, f"[{name}] 도감 모달 닫힘")

    # ---------- 2회차 (데스크톱): 다른 루트 → 조기 하차 엔딩 ----------
    if cfg.get("second_route"):
        page.click("#btnStart")
        page.wait_for_selector("#screenGame.is-active")
        page.wait_for_selector("#choices:not([hidden]) .choice")
        st_s = page.evaluate("window.__csat.get()")
        check(st_s["turnIndex"] == 0 and st_s["stats"] == INIT and len(st_s["diary"]) == 0, f"[{name}] 2회차 새 게임 초기화")
        route2 = cfg["second_route"]
        ending2 = cfg["second_ending"]
        res2 = play_route(
            page, name, turns, route2, ending2,
            shots={"turn": f"{name}-run2-turn.png", "turn4": f"{name}-run2-turn4.png", "ending": f"{name}-ending-second.png", "ending_full": f"{name}-ending-second-full.png", "paper": f"{name}-ending-second-paper.png"},
        )
        check(not res2["dday_seen"], f"[{name}] 2회차 조기 하차: D-DAY 미도달", "D-DAY shown")
        check(res2["state"]["early"] is True and res2["state"]["stats"]["health"] == 0, f"[{name}] 2회차 체력 0 조기 하차 상태")
        check(res2["state"]["turnIndex"] == len(route2) - 1 and len(route2) < 11, f"[{name}] 2회차 10턴째 종료", str(res2["state"]["turnIndex"]))
        check(res2["bonus_seen"], f"[{name}] 2회차도 9모 중간 점검 경유")
        store2 = read_store(page)
        check(set(store2["unlocked"].keys()) == {primary_ending, ending2}, f"[{name}] 2회차 후 도감 2종", str(list(store2["unlocked"].keys())))
        check(store2["plays"] == 2, f"[{name}] 플레이 2판 기록", str(store2["plays"]))
        check(store2["best"]["endingId"] == primary_ending and store2["best"]["academic"] == res1["state"]["stats"]["academic"],
              f"[{name}] 최고 기록은 1회차 그대로", str(store2["best"]))
        check("엔딩 도감 2/8" in page.inner_text("#endingCodexFoot"), f"[{name}] 2회차 엔딩 도감 2/8")
        verify_copy(page, name, ending2, 2)

        page.reload(wait_until="load")
        page.wait_for_selector("#screenStart.is-active")
        page.wait_for_timeout(400)
        check(page.inner_text("#codexCount").strip() == "2/8", f"[{name}] 2회차 reload 후 도감 2/8", page.inner_text("#codexCount"))
        check("플레이 2판" in page.inner_text("#bestCard"), f"[{name}] 2회차 reload 후 플레이 2판", page.inner_text("#bestCard"))
        page.click("#btnCodexStart")
        page.wait_for_selector("#modalCodex.is-open")
        check(page.locator("#codexGrid .cx-card.unlocked").count() == 2, f"[{name}] 2회차 도감 해금 카드 2장")
        page.click("#btnCodexClose")

    # ---------- 에러·외부 요청 ----------
    ext = [u for u in requests if not (u.startswith(base) or u.startswith("data:"))]
    check(len(console_errors) == 0, f"[{name}] 콘솔 에러 0", str(console_errors[:3]))
    check(len(page_errors) == 0, f"[{name}] 페이지 에러 0", str(page_errors[:3]))
    check(len(ext) == 0, f"[{name}] 외부 요청 0", str(ext[:5]))
    local_non_index = [u for u in requests if u.startswith(base) and "/index.html" not in u]
    check(len(local_non_index) == 0, f"[{name}] index.html 외 로컬 리소스 요청 0", str(local_non_index[:3]))
    check(len(requests) > 0, f"[{name}] 요청 기록 수집 동작", str(len(requests)))
    suite["consoleErrors"] = console_errors
    suite["pageErrors"] = page_errors
    suite["externalRequests"] = ext
    suite["requestCount"] = len(requests)
    ctx.close()


# --------------------------------------------------------------------------
# 라이브 스모크 (배포된 GitHub Pages, ?test 없이)
# --------------------------------------------------------------------------
def run_live_smoke(browser, name, vp, dsf, is_mobile, shot_prefix):
    print(f"\n=== [live:{name}] {vp['width']}x{vp['height']} ===")
    ctx = browser.new_context(viewport=vp, device_scale_factor=dsf, is_mobile=is_mobile, has_touch=is_mobile, locale="ko-KR")
    page = ctx.new_page()
    console_errors, page_errors, requests, responses = [], [], [], []
    page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
    page.on("pageerror", lambda e: page_errors.append(str(e)))
    page.on("request", lambda r: requests.append(r.url))
    page.on("response", lambda r: responses.append(r.status) if r.url.startswith(LIVE_URL) else None)

    resp = page.goto(LIVE_URL, wait_until="load")
    check(resp is not None and resp.status == 200, f"[live:{name}] HTTP 200", str(resp and resp.status))
    page.wait_for_selector("#screenStart.is-active")
    page.wait_for_timeout(480)
    check(page.title() == "수능 D-100: 수험생 생존기", f"[live:{name}] title", page.title())
    check(page.evaluate("typeof window.__csat") == "undefined", f"[live:{name}] 프로덕션에 테스트 훅 비노출")
    check(overflow_px(page) <= 1, f"[live:{name}] 시작 화면 오버플로 0", f"{overflow_px(page)}px")
    shot(page, f"{shot_prefix}-start.png")

    page.click("#btnStart")
    page.wait_for_selector("#screenGame.is-active")
    page.wait_for_selector("#choices:not([hidden]) .choice")
    page.wait_for_timeout(480)
    check(page.inner_text("#countBig").strip() == "D-100", f"[live:{name}] 첫 턴 D-100", page.inner_text("#countBig"))
    check(page.locator("#choices .choice").count() == 3, f"[live:{name}] 첫 턴 선택지 3개")
    check(page.locator("#scene svg").count() == 1, f"[live:{name}] 첫 턴 일러스트")
    check(overflow_px(page) <= 1, f"[live:{name}] 게임 화면 오버플로 0", f"{overflow_px(page)}px")
    shot(page, f"{shot_prefix}-turn.png")

    # 중간 루트: D-70(4번째 턴)까지 실제 클릭 → 9모 모달 확인
    picks = [0, 0, 0, 1]
    for i, pick in enumerate(picks):
        page.wait_for_selector("#choices:not([hidden]) .choice")
        page.click(f'#choices .choice[data-choice="{pick}"]')
        page.wait_for_selector("#feedback:not([hidden])")
        page.wait_for_timeout(650)
        check(len(page.inner_text("#feedback .diary p").strip()) >= 8, f"[live:{name}] 턴 {i + 1} 일기 피드백")
        check(page.locator("#feedback .delta-chip").count() >= 1, f"[live:{name}] 턴 {i + 1} 변동 칩")
        if i == 0:
            shot(page, f"{shot_prefix}-feedback.png")
        page.click("#btnNext")
        if i == 3:
            page.wait_for_selector("#modalBonus.is-open")
            page.wait_for_timeout(380)
            check("9월 모의평가" in page.inner_text("#modalBonus"), f"[live:{name}] 9모 중간 점검 모달")
            shot(page, f"{shot_prefix}-bonus.png")
            page.click("#btnBonusContinue")
        page.wait_for_timeout(450)
    page.wait_for_selector("#choices:not([hidden]) .choice")
    check(page.inner_text("#countBig").strip() == "D-60", f"[live:{name}] D-60 진행", page.inner_text("#countBig"))
    check(overflow_px(page) <= 1, f"[live:{name}] D-60 오버플로 0", f"{overflow_px(page)}px")

    ext = [u for u in requests if not (u.startswith(LIVE_URL) or u.startswith("data:"))]
    check(len(console_errors) == 0, f"[live:{name}] 콘솔 에러 0", str(console_errors[:3]))
    check(len(page_errors) == 0, f"[live:{name}] 페이지 에러 0", str(page_errors[:3]))
    check(len(ext) == 0, f"[live:{name}] 외부 도메인 요청 0", str(ext[:5]))
    check(len(responses) > 0 and all(s == 200 for s in responses), f"[live:{name}] 모든 응답 200", str(responses[:5]))
    ctx.close()


def run_live():
    print("\n=== live deploy checks ===")
    url_resp = None
    body = b""
    try:
        req = urllib.request.Request(LIVE_URL, headers={"User-Agent": "csat-d100-e2e/1.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            url_resp = r.status
            body = r.read()
    except Exception as e:  # noqa: BLE001
        check(False, "[live] LIVE_URL HTTP 200", str(e))
    check(url_resp == 200, "[live] LIVE_URL HTTP 200", str(url_resp))
    local = (ROOT / "index.html").read_bytes()
    live_sha = hashlib.sha256(body).hexdigest()
    local_sha = hashlib.sha256(local).hexdigest()
    check(live_sha == local_sha, "[live] 라이브 HTML SHA-256 = 로컬 index.html", f"live={live_sha[:16]} local={local_sha[:16]}")
    check(len(body) == len(local), "[live] 라이브 HTML 바이트 길이 일치", f"{len(body)} vs {len(local)}")
    REPORT["liveSha256"] = live_sha
    REPORT["localSha256"] = local_sha
    print(f"  live sha256: {live_sha}")

    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--font-render-hinting=none"])
        try:
            run_live_smoke(browser, "desktop", {"width": 1440, "height": 900}, 1, False, "live-desktop")
            run_live_smoke(browser, "mobile", {"width": 390, "height": 844}, 2, True, "live-mobile")
        finally:
            browser.close()


def main():
    live_only = "--live" in sys.argv
    if live_only:
        run_live()
    else:
        run_static_checks()
        srv, base = start_server()
        print("serving:", ROOT, "->", base)
        desktop = {
            "name": "desktop",
            "viewport": {"width": 1440, "height": 900},
            "dsf": 1,
            "is_mobile": False,
            "primary_route": ROUTES["top_scorer"],
            "primary_ending": "top_scorer",
            "second_route": ROUTES["burnout"],
            "second_ending": "burnout",
        }
        mobile = {
            "name": "mobile",
            "viewport": {"width": 390, "height": 844},
            "dsf": 2,
            "is_mobile": True,
            "primary_route": ROUTES["hidden_balance"],
            "primary_ending": "hidden_balance",
        }
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--font-render-hinting=none"])
            try:
                run_local_suite(browser, base, desktop)
                run_local_suite(browser, base, mobile)
            finally:
                browser.close()
        srv.shutdown()

    REPORT["pass"] = PASS
    REPORT["fails"] = FAILS
    report_name = "test-report-live.json" if live_only else "test-report.json"
    (ART_DIR / report_name).write_text(json.dumps(REPORT, ensure_ascii=False, indent=2), encoding="utf-8")
    (SHOTS_DIR / report_name).write_text(json.dumps(REPORT, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nRESULT: {PASS} passed · {len(FAILS)} failed · shots in {SHOTS_DIR}")
    if FAILS:
        for f in FAILS:
            print(" -", f)
        sys.exit(1)


if __name__ == "__main__":
    main()
