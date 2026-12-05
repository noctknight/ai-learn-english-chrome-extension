"""句子学习要点：剑桥 CEFR / 雅思 / GRE 难度分级，词汇与语法点。"""
import json

from sqlalchemy.orm import Session

from .. import llm
from ..config import settings
from ..models import SentenceBrief

_SYSTEM = """你是给中国小朋友讲电影台词的中英双语老师。严格输出 JSON：
{"cefr": "A1|A2|B1|B2|C1",
 "ielts": "4.0-4.5",
 "gre_words": ["仅 GRE 级难词，没有就给空数组"],
 "words": [{"word": "值得学的词", "cefr": "A2", "meaning": "给小朋友听的释义"}],
 "grammar": [{"point": "语法点名称", "explain": "一句话讲清楚，儿童能听懂"}],
 "literal": "",
 "movie_note": ""}

判定标准：
- CEFR：A1 极短日常句（3-5 词、现在时）；A2 简单完整句（常见时态、基础连词）；
  B1 复合句（从句、完成时、情态动词）；B2 复杂从句/被动/虚拟；C1 长难句与地道习语。
- ielts：该句难度对应的雅思口语分数区间，如 A1=3.5-4.0、A2=4.0-5.0、B1=5.0-6.0、B2=6.0-7.0、C1=7.0-8.0。
- words：挑 3-6 个本句最值得学的词（含短语中的核心词），给释义与各自 CEFR。
- grammar：1-3 条，覆盖本句最主要的语法结构（时态、从句、比较级、被动、情态等）。

释义规则（很重要，会直接念给 5 岁孩子听）：
1. 一律用最简单、最常用的中文词，儿童口语优先，不要书面语、成语、生僻字。
2. 一个词只给一个义项：挑最简单、最常用、5 岁孩子能懂的一个中文词（一般 2-4 个字），
   同义词只留一个，不要用「；」罗列多个意思。例如 prey 就写「猎物」，quit 就写「放弃」。
3. 优先给这句台词里的意思；只有这个词在电影里用的是不常见的引申义时，才写成
   「电影里指 X，通常指 Y」（X、Y 各不超过 6 个字），其余情况不要出现这种对比。
4. 整句翻译以片方中文字幕为准（输入会给），不要自己另造译法，也不要加解释。
5. literal / movie_note 只在“照字面理解会得到荒唐或完全错误的画面”时才填（真正的习语、俚语、反话、双关）：
   literal 填按字面直译出来的那种画面，movie_note 填这句实际想表达的意思，各自不超过 20 字；
   movie_note 直接写意思，不要以「指」「是指」「其实指」「意思是」开头。
   只是语气、强调、口语化，或者字面意思和字幕差不多，一律留空。
   - 要填：You are pulling my leg. → literal「你在拉我的腿」，movie_note「你在跟我开玩笑」
   - 要填：It's raining cats and dogs. → literal「天上下猫下狗」，movie_note「雨下得特别大」
   - 不要填：You don't know when to quit, do you?（字面就能懂，只是语气）
   - 不要填：A world where prey were scared of predators.（正常陈述）
不要输出 JSON 以外的内容。"""

_DEFAULT = {
    "cefr": "A2", "ielts": "4.0-5.0", "gre_words": [], "words": [], "grammar": [],
    "literal": "", "movie_note": "",
}

# 分析规则版本：升级后旧缓存会自动重算一次
BRIEF_VERSION = 4


def analyze_sentence(english: str, chinese: str = "") -> dict:
    """调文本模型给出难度与知识点；失败时返回保守默认值。"""
    try:
        result = llm.chat_json(
            _SYSTEM,
            [{"type": "text", "text": f"句子：{english}\n片方中文字幕：{chinese or '（无）'}"}],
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
        "literal": str(result.get("literal") or "").strip(),
        "movie_note": str(result.get("movie_note") or "").strip(),
    }


def get_brief(db: Session, english: str, chinese: str = "") -> dict:
    """优先读缓存；没有就分析一次并入库。同一句只花一次模型调用。"""
    row = db.query(SentenceBrief).filter(SentenceBrief.english == english).first()
    if row and int(row.version or 0) >= BRIEF_VERSION:
        return _to_dict(row)

    data = analyze_sentence(english, chinese)
    if row:                                    # 规则升级：原地刷新旧缓存
        row.chinese = chinese or row.chinese
        row.cefr, row.ielts = data["cefr"], data["ielts"]
        row.gre_words = json.dumps(data["gre_words"], ensure_ascii=False)
        row.words_json = json.dumps(data["words"], ensure_ascii=False)
        row.grammar_json = json.dumps(data["grammar"], ensure_ascii=False)
        row.literal, row.movie_note = data["literal"], data["movie_note"]
        row.version = BRIEF_VERSION
    else:
        row = SentenceBrief(
            english=english, chinese=chinese or "",
            cefr=data["cefr"], ielts=data["ielts"],
            gre_words=json.dumps(data["gre_words"], ensure_ascii=False),
            words_json=json.dumps(data["words"], ensure_ascii=False),
            grammar_json=json.dumps(data["grammar"], ensure_ascii=False),
            literal=data["literal"], movie_note=data["movie_note"],
            version=BRIEF_VERSION,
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
        "literal": row.literal or "",
        "movie_note": row.movie_note or "",
    }
