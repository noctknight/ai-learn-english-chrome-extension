"""导入外部高频词表 CSV。

用法：
    python scripts/import_words.py path/to/wordlist.csv

CSV 列：word,phonetic,pos,meaning（首行为表头，rank 按行号自动分配）。
已存在的单词按 word 去重跳过，rank 取当前最大 rank 之后顺延。
"""
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database import SessionLocal  # noqa: E402
from app.models import Word  # noqa: E402


def main(csv_path: str) -> None:
    db = SessionLocal()
    try:
        existing = {w.word for w in db.query(Word).all()}
        next_rank = db.query(Word).count() + 1
        inserted = 0
        with open(csv_path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                word = (row.get("word") or "").strip().lower()
                if not word or word in existing:
                    continue
                db.add(
                    Word(
                        word=word,
                        rank=next_rank,
                        phonetic=(row.get("phonetic") or "").strip(),
                        pos=(row.get("pos") or "").strip(),
                        meaning=(row.get("meaning") or "").strip(),
                    )
                )
                existing.add(word)
                next_rank += 1
                inserted += 1
        db.commit()
        print(f"导入完成：新增 {inserted} 个单词，词表总量 {db.query(Word).count()}")
    finally:
        db.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(1)
    main(sys.argv[1])
