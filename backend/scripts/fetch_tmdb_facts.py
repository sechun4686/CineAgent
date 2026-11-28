"""
fetch_tmdb_facts.py
근거 충실도 라벨링용: 설문(A/B)에 나온 작품들의 TMDB 사실 데이터를 한 파일로 모은다.
LLM을 호출하지 않는다 (TMDB API만 사용, 1분 이내).

실행 (backend 폴더에서, .env에 TMDB_API_KEY가 있는 상태)
    python scripts/fetch_tmdb_facts.py \
        --key ../user_study/compare_final_20261128_1708_survey_key.csv \
        --raw scripts/results/compare_final_20261128_1708_multi_raw.csv \
              scripts/results/compare_final_20261128_1708_single_raw.csv

결과
    scripts/results/tmdb_facts_<시각>.json   작품별 평점·투표 수·상영 시간·감독(과 감독 필모그래피)·출연진·
                                              제작사·키워드·장르·태그라인·리뷰 요약
"""

import argparse
import asyncio
import csv
import json
import sys
from datetime import datetime
from pathlib import Path

import httpx
from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))
load_dotenv(BACKEND_DIR / ".env")

from services.tmdb_details import (  # noqa: E402
    director_people,
    fetch_details,
    fetch_person_crew,
    fetch_reviews,
)

REVIEW_CHARS = 400
FILMO_MIN_VOTES = 50     # 서비스의 감독 필모그래피 평균과 같은 기준
FILMO_TOP = 20


def norm(s: str) -> str:
    return " ".join((s or "").split())


def titles_from_key(path: str) -> list[str]:
    titles = []
    for r in csv.DictReader(open(path, encoding="utf-8-sig")):
        for t in (r["A_title"], r["B_title"]):
            if norm(t) not in titles:
                titles.append(norm(t))
    return titles


def keys_from_raw(paths: list[str]) -> dict:
    """제목 -> item_key ("movie:123")"""
    found = {}
    for p in paths:
        for r in csv.DictReader(open(p, encoding="utf-8-sig")):
            found.setdefault(norm(r["title"]), r["item_key"])
    return found


def summarize_reviews(reviews: list[dict]) -> list[dict]:
    out = []
    for r in reviews[:5]:
        text = " ".join((r.get("content") or "").split())
        out.append({"rating": (r.get("author_details") or {}).get("rating"), "text": text[:REVIEW_CHARS]})
    return out


async def director_filmography(client, people: list[dict]) -> list[dict]:
    result = []
    for p in people:
        try:
            crew = await fetch_person_crew(client, p["id"])
        except Exception as e:  # noqa: BLE001
            result.append({"name": p["name"], "error": repr(e)})
            continue
        works = {}
        for c in crew:
            if c.get("job") not in ("Director", "Creator", "Executive Producer") and c.get("department") != "Directing":
                continue
            key = (c.get("media_type"), c.get("id"))
            works[key] = {
                "title": c.get("title") or c.get("name"),
                "year": (c.get("release_date") or c.get("first_air_date") or "")[:4],
                "job": c.get("job"),
                "vote_average": c.get("vote_average"),
                "vote_count": c.get("vote_count"),
            }
        voted = [w for w in works.values() if (w["vote_count"] or 0) >= FILMO_MIN_VOTES and w["job"] == "Director"]
        avg = round(sum(w["vote_average"] for w in voted) / len(voted), 2) if voted else None
        top = sorted(works.values(), key=lambda w: -(w["vote_count"] or 0))[:FILMO_TOP]
        result.append({"name": p["name"], "directed_with_50plus_votes": len(voted),
                       "avg_rating_directed_50plus_votes": avg, "top_works": top})
    return result


async def collect(client, title: str, item_key: str) -> dict:
    media_type, item_id = item_key.split(":")
    d = await fetch_details(client, {"media_type": media_type, "id": int(item_id)})
    if not d:
        return {"title": title, "item_key": item_key, "error": "details not found"}
    reviews = d.get("reviews", {}).get("results", [])
    review_lang = "ko"
    if not reviews:
        try:
            reviews = await fetch_reviews(client, media_type, int(item_id), "en-US")
            review_lang = "en"
        except Exception:  # noqa: BLE001
            reviews = []
    kw_block = d.get("keywords", {})
    keywords = kw_block.get("keywords", []) if media_type == "movie" else kw_block.get("results", [])
    return {
        "title": title,
        "item_key": item_key,
        "original_title": d.get("original_title") or d.get("original_name"),
        "release": d.get("release_date") or d.get("first_air_date"),
        "vote_average": d.get("vote_average"),
        "vote_count": d.get("vote_count"),
        "popularity": d.get("popularity"),
        "runtime": d.get("runtime") or d.get("episode_run_time"),
        "seasons": d.get("number_of_seasons"),
        "episodes": d.get("number_of_episodes"),
        "genres": [g["name"] for g in d.get("genres", [])],
        "tagline": d.get("tagline"),
        "overview": d.get("overview"),
        "budget": d.get("budget"),
        "revenue": d.get("revenue"),
        "production_companies": [c["name"] for c in d.get("production_companies", [])],
        "networks": [n["name"] for n in d.get("networks", [])],
        "created_by": [p["name"] for p in d.get("created_by", [])],
        "directors": [c["name"] for c in d.get("credits", {}).get("crew", []) if c.get("job") == "Director"][:10],
        "cast_top10": [c["name"] for c in d.get("credits", {}).get("cast", [])[:10]],
        "keywords": [k["name"] for k in keywords],
        "reviews_lang": review_lang,
        "reviews_count": len(reviews),
        "reviews": summarize_reviews(reviews),
        "director_filmography": await director_filmography(client, director_people(d, media_type)),
    }


async def run(args) -> None:
    titles = titles_from_key(args.key)
    keys = keys_from_raw(args.raw)
    missing = [t for t in titles if t not in keys]
    if missing:
        print("원자료 CSV에서 찾지 못한 작품:", missing)
    async with httpx.AsyncClient(timeout=30) as client:
        facts = [await collect(client, t, keys[t]) for t in titles if t in keys]
    out_dir = BACKEND_DIR / "scripts" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"tmdb_facts_{datetime.now():%Y%m%d_%H%M}.json"
    out.write_text(json.dumps(facts, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"작품 {len(facts)}편 저장: {out}")


def main_cli() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--key", required=True, help="설문 정답표 CSV (compare_*_survey_key.csv)")
    parser.add_argument("--raw", nargs="+", required=True, help="compare_*_multi_raw.csv, compare_*_single_raw.csv")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main_cli()
