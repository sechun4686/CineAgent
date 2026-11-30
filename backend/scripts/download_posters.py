"""
download_posters.py
설문(구글 폼)에 넣을 작품 포스터를 TMDB에서 받아 폴더에 저장한다. LLM 호출 없음.

실행 (backend 폴더에서, .env에 TMDB_API_KEY가 있는 상태)
    python scripts/download_posters.py \
        --raw scripts/results/compare_final_20261128_1708_multi_raw.csv \
              scripts/results/compare_final_20261128_1708_single_raw.csv

    작품 목록은 기본으로 설문 정답표(../user_study/compare_final_20261128_1708_survey_key.csv)에서 읽는다.
    --titles "퍼펙트 데이즈" "에이리언" 처럼 직접 줄 수도 있다.

결과
    scripts/results/posters/<제목>.jpg   한국어 포스터 우선 (없으면 원어 포스터), 폭 500px
"""

import argparse
import asyncio
import re
import sys
from pathlib import Path

import httpx
from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))
sys.path.insert(0, str(Path(__file__).resolve().parent))
load_dotenv(BACKEND_DIR / ".env")

from fetch_tmdb_facts import keys_from_raw, titles_from_key  # noqa: E402
from services.tmdb_details import TMDB_BASE_URL, tmdb_headers  # noqa: E402

IMAGE_BASE = "https://image.tmdb.org/t/p/w500"
DEFAULT_KEY = BACKEND_DIR.parent / "user_study" / "compare_final_20261128_1708_survey_key.csv"


def safe_name(title: str) -> str:
    return re.sub(r'[\\/:*?"<>|]', "_", title).strip() or "poster"


async def poster_path(client: httpx.AsyncClient, item_key: str) -> str | None:
    media_type, item_id = item_key.split(":")
    for lang in ("ko-KR", None):   # 한국어 포스터가 없으면 기본(원어) 포스터
        params = {"language": lang} if lang else {}
        r = await client.get(f"{TMDB_BASE_URL}/{media_type}/{item_id}", headers=tmdb_headers(), params=params)
        r.raise_for_status()
        path = r.json().get("poster_path")
        if path:
            return path
    return None


async def run(args) -> None:
    titles = args.titles or titles_from_key(args.key)
    keys = keys_from_raw(args.raw)
    out_dir = BACKEND_DIR / "scripts" / "results" / "posters"
    out_dir.mkdir(parents=True, exist_ok=True)

    async with httpx.AsyncClient(timeout=30) as client:
        for title in titles:
            key = keys.get(" ".join(title.split()))
            if not key:
                print(f"✗ {title}: 원자료 CSV에서 작품 id를 찾지 못함")
                continue
            try:
                path = await poster_path(client, key)
                if not path:
                    print(f"✗ {title}: TMDB에 포스터 없음")
                    continue
                img = await client.get(IMAGE_BASE + path)
                img.raise_for_status()
                dest = out_dir / f"{safe_name(title)}.jpg"
                dest.write_bytes(img.content)
                print(f"✓ {title} -> {dest}")
            except Exception as e:  # noqa: BLE001
                print(f"✗ {title}: {e!r}")


def main_cli() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--raw", nargs="+", required=True, help="compare_*_multi_raw.csv, compare_*_single_raw.csv")
    parser.add_argument("--key", default=str(DEFAULT_KEY), help="설문 정답표 CSV (작품 목록)")
    parser.add_argument("--titles", nargs="*", help="작품 제목을 직접 지정 (생략하면 정답표의 모든 작품)")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main_cli()
