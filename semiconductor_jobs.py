#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
반도체 산업 신입/인턴 공고 일일 수집기 (사람인 Open API 기반)
- 조건: 학사 이상 / 신입 or 인턴(채용전환형 포함)
- 매일 실행하면 '새로 뜬 공고'만 날짜별 CSV로 저장합니다.

[준비]
1) https://oapi.saramin.co.kr 에서 회원가입 → 앱 등록 → access-key 발급
2) 아래 ACCESS_KEY 에 발급받은 키를 넣기
3) (선택) 이메일 알림을 쓰려면 EMAIL 설정 채우기
4) 실행:  python semiconductor_jobs.py
"""

import os
import csv
import json
import time
import smtplib
import datetime
import urllib.parse
import urllib.request
from email.mime.text import MIMEText

# =========================================================
# 1. 설정 (여기만 바꾸면 됩니다)
# =========================================================

ACCESS_KEY = "여기에_발급받은_사람인_ACCESS_KEY_입력"

# 검색 키워드 (공백/쉼표로 여러 개. 하나라도 매칭되면 검색됨)
KEYWORDS = "반도체"

# 결과 저장 폴더
OUTPUT_DIR = "./job_results"

# --- 필터 조건 ---------------------------------------------------------
# 학력: 사람인 코드표(code-table1) 기준
#   0=학력무관, 8=대학교졸업(4년), 9=석사, 10=박사 (정확한 코드는 코드표 확인)
# '학사 이상'을 원하므로 학력무관 + 4년제이상을 통과시킴
ALLOWED_EDU_CODES = {"0", "8", "9", "10"}

# 경력: 1=신입, 2=경력, 3=신입/경력, 0=경력무관
# 신입/인턴을 원하므로 신입 계열만 통과
ALLOWED_EXP_CODES = {"1", "3", "0"}

# 인턴 키워드 (제목/직무 키워드에 포함되면 '인턴'으로 인정)
INTERN_HINTS = ["인턴", "체험형", "채용전환", "채용연계", "intern"]

# True 면: 신입 또는 인턴이면 통과 (둘 다 받기)
# False 면: 인턴 공고만 통과
INCLUDE_NEW_GRAD = True
# ----------------------------------------------------------------------

# 오늘 등록된 공고만 받을지 여부 (매일 돌릴 때 권장)
ONLY_TODAY = True

# --- 이메일 알림 (선택, 안 쓰면 ENABLE=False) --------------------------
EMAIL = {
    "ENABLE": False,
    "SMTP_HOST": "smtp.gmail.com",
    "SMTP_PORT": 587,
    "USER": "your_email@gmail.com",
    "PASSWORD": "앱_비밀번호",        # Gmail은 '앱 비밀번호' 사용
    "TO": "받는사람@example.com",
}
# ----------------------------------------------------------------------

API_URL = "https://oapi.saramin.co.kr/job-search"
SEEN_FILE = os.path.join(OUTPUT_DIR, "_seen_ids.json")


# =========================================================
# 2. 사람인 API 호출
# =========================================================
def fetch_jobs():
    """조건에 맞는 공고를 페이지 단위로 모두 가져온다."""
    all_jobs = []
    start = 0
    count = 110  # API 최대값

    while True:
        params = {
            "access-key": ACCESS_KEY,
            "keywords": KEYWORDS,
            "edu_lv": ",".join(sorted(ALLOWED_EDU_CODES)),
            "fields": "posting-date",
            "sort": "pd",          # 게시일 역순(최신순)
            "start": start,
            "count": count,
        }
        if ONLY_TODAY:
            today = datetime.date.today().isoformat()
            params["published"] = today

        url = API_URL + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"Accept": "application/json"})

        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            print(f"[오류] API 호출 실패: {e}")
            break

        # 에러 응답 처리
        if "code" in data and "message" in data and "jobs" not in data:
            print(f"[API 에러] code={data['code']} {data['message']}")
            break

        jobs = data.get("jobs", {})
        page_jobs = jobs.get("job", [])
        if isinstance(page_jobs, dict):  # 결과가 1건이면 dict로 올 수 있음
            page_jobs = [page_jobs]

        if not page_jobs:
            break

        all_jobs.extend(page_jobs)

        total = int(jobs.get("total", 0))
        start += 1
        if start * count >= total or len(page_jobs) < count:
            break

        time.sleep(0.3)  # 과도한 호출 방지

    return all_jobs


# =========================================================
# 3. 필터링
# =========================================================
def is_intern(title, keyword):
    text = f"{title} {keyword}".lower()
    return any(h.lower() in text for h in INTERN_HINTS)


def passes_filter(job):
    pos = job.get("position", {})
    title = pos.get("title", "") or ""
    keyword = job.get("keyword", "") or ""

    edu = (pos.get("required-education-level") or {}).get("code", "")
    exp = (pos.get("experience-level") or {}).get("code", "")
    exp = str(exp)

    # 학력 필터
    if str(edu) not in ALLOWED_EDU_CODES:
        return False

    intern = is_intern(title, keyword)
    new_grad = exp in ALLOWED_EXP_CODES

    if INCLUDE_NEW_GRAD:
        return intern or new_grad
    else:
        return intern


# =========================================================
# 4. 중복 제거 + 저장
# =========================================================
def load_seen():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, encoding="utf-8") as f:
            return set(json.load(f))
    return set()


def save_seen(seen):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(seen), f, ensure_ascii=False)


def to_row(job):
    pos = job.get("position", {})
    return {
        "공고번호": job.get("id", ""),
        "기업명": (job.get("company", {}).get("detail", {}) or {}).get("name", ""),
        "공고제목": pos.get("title", ""),
        "지역": (pos.get("location") or {}).get("name", ""),
        "고용형태": (pos.get("job-type") or {}).get("name", ""),
        "경력": (pos.get("experience-level") or {}).get("name", ""),
        "학력": (pos.get("required-education-level") or {}).get("name", ""),
        "직무": (pos.get("job-code") or {}).get("name", ""),
        "게시일": job.get("posting-date", ""),
        "링크": job.get("url", ""),
    }


def save_csv(rows):
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    today = datetime.date.today().isoformat()
    path = os.path.join(OUTPUT_DIR, f"semiconductor_jobs_{today}.csv")
    fields = ["공고번호", "기업명", "공고제목", "지역", "고용형태",
              "경력", "학력", "직무", "게시일", "링크"]
    # utf-8-sig: 엑셀에서 한글 안 깨짐
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return path


# =========================================================
# 5. 이메일 알림 (선택)
# =========================================================
def send_email(rows):
    if not EMAIL["ENABLE"] or not rows:
        return
    lines = [f"오늘 새 반도체 공고 {len(rows)}건\n"]
    for r in rows:
        lines.append(f"- [{r['기업명']}] {r['공고제목']} ({r['고용형태']}/{r['경력']})\n  {r['링크']}")
    body = "\n".join(lines)

    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = f"[반도체 공고] {datetime.date.today()} 새 공고 {len(rows)}건"
    msg["From"] = EMAIL["USER"]
    msg["To"] = EMAIL["TO"]

    with smtplib.SMTP(EMAIL["SMTP_HOST"], EMAIL["SMTP_PORT"]) as s:
        s.starttls()
        s.login(EMAIL["USER"], EMAIL["PASSWORD"])
        s.send_message(msg)
    print("[알림] 이메일 발송 완료")


# =========================================================
# 6. 메인
# =========================================================
def main():
    if "여기에" in ACCESS_KEY:
        print("먼저 ACCESS_KEY 를 설정하세요. (https://oapi.saramin.co.kr)")
        return

    print(f"[{datetime.datetime.now():%Y-%m-%d %H:%M}] 공고 수집 시작...")
    jobs = fetch_jobs()
    print(f"  API 응답 공고 수: {len(jobs)}")

    filtered = [j for j in jobs if passes_filter(j)]
    print(f"  조건 통과(학사이상/신입·인턴): {len(filtered)}")

    seen = load_seen()
    new_jobs = [j for j in filtered if str(j.get("id")) not in seen]
    print(f"  신규 공고: {len(new_jobs)}")

    if not new_jobs:
        print("  새 공고 없음. 종료.")
        return

    rows = [to_row(j) for j in new_jobs]
    path = save_csv(rows)
    print(f"  저장 완료: {path}")

    for j in new_jobs:
        seen.add(str(j.get("id")))
    save_seen(seen)

    try:
        send_email(rows)
    except Exception as e:
        print(f"[알림 오류] {e}")


if __name__ == "__main__":
    main()
