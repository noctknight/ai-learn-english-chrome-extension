"""句子学习要点：剑桥 CEFR / 雅思 / GRE 难度分级，词汇与语法点。"""
import json

from sqlalchemy.orm import Session

from .. import llm
from ..config import settings
from ..models import SentenceBrief

_SYSTEM = """你是英语教学大纲专家，为一句电影台词标注学习要点。严格输出 JSON：
{"cefr": "A1|A2|B1|B2|C1",
 "ielts": "4.0-4.5",
 "gre_words": ["仅 GRE 级难词，没有就给空数组"],
 "words": [{"word": "值得学的词", "cefr": "A2", "meaning": "中文释义"}],
 "grammar": [{"point": "语法点名称", "explain": "一句话讲清楚，儿童能听懂"}]}

判定标准：
- CEFR：A1 极短日常句（3-5 词、现在时）；A2 简单完整句（常见时态、基础连词）；
  B1 复合句（从句、完成时、情态动词）；B2 复杂从句/被动/虚拟；C1 长难句与地道习语。
- ielts：该句难度对应的雅思口语分数区间，如 A1=3.5-4.0、A2=4.0-5.0、B1=5.0-6.0、B2=6.0-7.0、C1=7.0-8.0。
- words：挑 3-6 个本句最值得学的词（含短语中的核心词），给中文释义与各自 CEFR。
- grammar：1-3 条，覆盖本句最主要的语法结构（时态、从句、比较级、被动、情态等）。
不要输出 JSON 以外的内容。"""

_DEFAULT = {
    "cefr": "A2", "ielts": "4.0-5.0", "gre_words": [], "words": [], "grammar": [],
}


def analyze_sentence(english: str, chinese: str = "") -> dict:
    """调文本模型给出难度与知识点；失败时返回保守默认值。"""
    try:
        result = llm.chat_json(
            _SYSTEM,
            [{"type": "text", "text": f"句子：{english}\n中文字幕：{chinese}"}],
            model=settings.chat_model,
        )
    except Exception:
        return dict(_DEFAULT)

    def _list(key: str) -> list:
        value = result.get(key)
        return value if isinstance(value, list) else []

    cefr = str(result.get("cefr") or "A2").upper()
    if cefr not in {"A1", "A2", "B1", "B2", "C1"}:
        cefr = "A2"

    return {
        "cefr": cefr,
        "ielts": str(result.get("ielts") or _DEFAULT["ielts"]),
        "gre_words": [str(w) for w in _list("gre_words") if w],
        "words": [
            {"word": str(w.get("word", "")), "cefr": str(w.get("cefr", "")),
             "meaning": str(w.get("meaning", ""))}
            for w in _list("words") if isinstance(w, dict) and w.get("word")
        ],
        "grammar": [
            {"point": str(g.get("point", "")), "explain": str(g.get("explain", ""))}
            for g in _list("grammar") if isinstance(g, dict) and g.get("point")
        ],
    }


def get_brief(db: Session, english: str, chinese: str = "") -> dict:
    """优先读缓存；没有就分析一次并入库。同一句只花一次模型调用。"""
    row = db.query(SentenceBrief).filter(SentenceBrief.english == english).first()
    if row:
        return _to_dict(row)

    data = analyze_sentence(english, chinese)
    row = SentenceBrief(
        english=english, chinese=chinese or "",
        cefr=data["cefr"], ielts=data["ielts"],
        gre_words=json.dumps(data["gre_words"], ensure_ascii=False),
        words_json=json.dumps(data["words"], ensure_ascii=False),
        grammar_json=json.dumps(data["grammar"], ensure_ascii=False),
    )
    db.add(row)
    try:
        db.commit()
    except Exception:      # 并发下可能撞唯一索引，回滚后读已有行
        db.rollback()
        row = db.query(SentenceBrief).filter(SentenceBrief.english == english).first()
    return _to_dict(row) if row else dict(_DEFAULT)


def _to_dict(row: SentenceBrief) -> dict:
    def _load(raw: str) -> list:
        try:
            value = json.loads(raw or "[]")
            return value if isinstance(value, list) else []
        except json.JSONDecodeError:
            return []

    return {
        "cefr": row.cefr,
        "ielts": row.ielts,
        "gre_words": _load(row.gre_words),
        "words": _load(row.words_json),
        "grammar": _load(row.grammar_json),
    }
