"""学习教练：音频打分（快、准）+ 方舟 Managed Agents 多轮教学决策。

分工：
- 音频理解（听清念了什么、发音/流利/语调分项）没法走 MA（其 user.message 只收文本），
  仍然直连 `doubao-seed-2-1-lite` 的 `/chat/completions`，2~3 秒出结果；
- 教学决策（这句过不过、要不要回头补单词、怎么鼓励、有没有在同一个坑里反复摔）
  交给 MA 上的 `movie-english-coach`，一个学习会话对应一个 MA 会话，天然带多轮记忆。

MA 不可用时自动退回纯音频打分，功能不受影响。
"""
import json
import re

from sqlalchemy.orm import Session

from ..config import settings
from ..llm import evaluate_speech, evaluate_word_speech
from ..models import LearningMemory, StudySession
from . import ma

_DECISION_RULES = """你负责一次跟读后的判读与教学决策。输入里已经给出音频模型的听写和分项分，
分数与分项以它为准，你最多上下浮动 10 分，不要凭空重打。

只输出 JSON：
{"score": 0-100, "grade": "retry|pass|good|perfect",
 "corrections": [{"type": "", "detail": "≤30字", "tip": "≤20字"}],
 "overall_feedback": "一句中文鼓励+提示，≤40字",
 "next_action": "drill_word|repeat_sentence|advance",
 "focus_word": "这轮最该补的那个单词，没有就空字符串"}

判定口径：
- 句子念完整、没错词 → 至少 60 分（pass），可以 advance；
- 漏词/错词/只念半句 → 60 以下，next_action=repeat_sentence；
- 某个单词反复念错 → next_action=drill_word，focus_word 填它；
- 用户只念英文，不要求念中文意思，不要因此扣分。"""


def _payload_text(
    target_text: str,
    base: dict,
    history: list[dict],
    word: str | None = None,
) -> str:
    lines = []
    if word:
        lines.append(f"本轮跟读的是单词：{word}")
    else:
        lines.append(f"本轮跟读的台词：{target_text}")
    lines.append(f"音频模型听写：{base['recognized_english'] or '（没听清）'}")
    lines.append(
        "分项：准确 {a} / 流利 {f} / 发音 {p} / 语调 {s}；完整={c}".format(
            a=base["accuracy"], f=base["fluency"], p=base["pronunciation"],
            s=base["prosody"], c=base["complete"],
        )
    )
    if history:
        lines.append("本会话最近记录（从早到晚）：")
        for i, h in enumerate(history, 1):
            issues = "；".join(x for x in h["issues"] if x) or "无明显问题"
            lines.append(f"{i}. 「{h['english']}」{h['score']} 分 {h['grade']}，问题：{issues}")
        lines.append("同一类问题反复出现时要点出来，并说明这次比上次好在哪。")
    else:
        lines.append("这是本会话第一句。")
    lines.append(_DECISION_RULES)
    return "\n".join(lines)


def _history(db: Session, session_id: int, limit: int) -> list[dict]:
    rows = (
        db.query(LearningMemory)
        .filter(LearningMemory.session_id == session_id)
        .order_by(LearningMemory.id.desc())
        .limit(limit)
        .all()
    )
    rows.reverse()
    out = []
    for r in rows:
        try:
            fixes = json.loads(r.corrections_json or "[]")
        except (ValueError, TypeError):
            fixes = []
        out.append(
            {
                "english": r.english,
                "score": r.score,
                "grade": r.grade,
                "passed": bool(r.passed),
                "issues": [c.get("detail") for c in fixes if isinstance(c, dict)][:2],
            }
        )
    return out


def _ma_session(db: Session, session: StudySession) -> str:
    """一个本地学习会话对应一个 MA 会话，保证多轮记忆连续。"""
    if session.ma_session_id:
        return session.ma_session_id
    ma_id = ma.create_session(title=f"learn-{session.id}")
    session.ma_session_id = ma_id
    db.commit()
    return ma_id


def _decision(db: Session, session: StudySession, text: str, attempts: int = 2) -> dict | None:
    for _ in range(attempts):
        try:
            sid = _ma_session(db, session)
            reply = ma.turn(sid, text, settings.agent_timeout_seconds)
        except Exception:
            return None
        data = _parse_json(reply)
        if data is not None:
            return data
    return None


def _parse_json(text: str) -> dict | None:
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    candidates = [fenced.group(1)] if fenced else []
    brace = re.search(r"\{.*\}", text, re.S)
    if brace:
        candidates.append(brace.group(0))
    for raw in candidates:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    return None


def _merge(base: dict, decision: dict) -> dict:
    out = dict(base)
    if not isinstance(decision, dict):
        return out

    try:
        score = int(decision.get("score", base["score"]))
    except (TypeError, ValueError):
        score = base["score"]
    score = max(0, min(100, score))
    # 音频模型说没念完整时，不允许 agent 抬分
    out["score"] = score if base["complete"] else 0

    grade = str(decision.get("grade") or base["grade"])
    if grade not in {"retry", "pass", "good", "perfect"}:
        grade = base["grade"]
    out["grade"] = grade if base["complete"] else "retry"

    if isinstance(decision.get("corrections"), list) and decision["corrections"]:
        fixes = []
        for c in decision["corrections"][:2]:
            if isinstance(c, dict):
                fixes.append(
                    {
                        "type": str(c.get("type", "")),
                        "detail": str(c.get("detail", "")),
                        "tip": str(c.get("tip", "")),
                    }
                )
            elif isinstance(c, str):
                fixes.append({"type": "", "detail": c, "tip": ""})
        out["corrections"] = fixes or base["corrections"]

    if decision.get("overall_feedback"):
        out["overall_feedback"] = str(decision["overall_feedback"])
    out["next_action"] = str(decision.get("next_action") or "")
    out["focus_word"] = str(decision.get("focus_word") or "")
    return out


def listen(target_text: str, audio_bytes: bytes, audio_format: str) -> dict:
    """只跑音频模型：听清念了什么、给分项。有效性由调用方先判，无效就不叫 MA。"""
    return evaluate_speech(target_text, audio_bytes, audio_format)


def listen_word(word: str, audio_bytes: bytes, audio_format: str) -> dict:
    return evaluate_word_speech(word, audio_bytes, audio_format)


def decide(db: Session, session_id: int, target_text: str, base: dict) -> dict:
    """把音频模型的结果交给 MA 教练，拿到下一步教学决策。"""
    if not ma.enabled():
        return base
    session = db.get(StudySession, session_id)
    if not session:
        return base
    history = _history(db, session_id, settings.agent_history_turns)
    decision = _decision(db, session, _payload_text(target_text, base, history))
    return _merge(base, decision or {})


def evaluate(
    db: Session,
    session_id: int,
    target_text: str,
    audio_bytes: bytes,
    audio_format: str,
) -> dict:
    """整句跟读：先音频打分，再让 MA 教练决定下一步（不判有效性，兼容旧调用）。"""
    return decide(db, session_id, target_text, listen(target_text, audio_bytes, audio_format))


def evaluate_word(
    db: Session,
    session_id: int,
    word: str,
    audio_bytes: bytes,
    audio_format: str,
) -> dict:
    """单词跟读：只判这个词，走快的音频模型（单词不需要多轮推理）。"""
    return listen_word(word, audio_bytes, audio_format)
