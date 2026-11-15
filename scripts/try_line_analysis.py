"""手动测试 API1：看看大模型会给小朋友切出哪些词汇和句子。

用法：
    python scripts/try_line_analysis.py
前置：.env 中已配置方舟 API Key（VOCAB_LLM_API_KEY）。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.llm import analyze_line  # noqa: E402

KID_LINES = [
    "Instead, I can be an astronaut.",
    "I am going to be a police officer!",
    "But over time, we evolved.",
]


def main() -> None:
    for line in KID_LINES:
        print("=" * 64)
        print(f"台词：{line}")
        result = analyze_line(line)

        print("\n推荐学习的词汇：")
        for w in result["words"]:
            diff = "★" * int(w.get("difficulty", 1))
            print(f"  - {w.get('word', '')}  {w.get('pos', '')}  {w.get('meaning', '')}  {diff}")
            if w.get("reason"):
                print(f"      理由：{w['reason']}")

        print("\n推荐学习的句子：")
        for s in result["sentences"]:
            print(f"  - {s.get('text', '')}  （{s.get('note', '')}）")
        print()


if __name__ == "__main__":
    main()
