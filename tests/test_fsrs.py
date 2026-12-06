"""句子级记忆调度：纯函数行为固定下来，避免以后改参数悄悄改坏复习节奏。"""
from datetime import datetime, timedelta

from app.learning import fsrs

NOW = datetime(2026, 12, 6, 20, 0, 0)


def test_normalize_strips_punctuation_and_case():
    assert fsrs.normalize("  I'm   Gonna Be a Police Officer!  ") == "i'm gonna be a police officer"
    assert fsrs.normalize("“Try Everything.”") == "try everything"
    assert fsrs.normalize("") == ""


def test_grade_boundaries():
    assert fsrs.grade_of(100) == "easy"
    assert fsrs.grade_of(90) == "easy"
    assert fsrs.grade_of(89) == "good"
    assert fsrs.grade_of(75) == "good"
    assert fsrs.grade_of(74) == "hard"
    assert fsrs.grade_of(60) == "hard"
    assert fsrs.grade_of(59) == "again"


def test_first_pass_is_due_tomorrow():
    state = fsrs.review(fsrs.ReviewState(), 80, NOW)
    assert state.reps == 1
    assert state.stability == 1.0
    assert state.due_at == NOW + timedelta(days=1)
    assert state.lapses == 0


def test_repeated_success_stretches_interval():
    state = fsrs.ReviewState()
    intervals = []
    for i in range(4):
        state = fsrs.review(state, 85, NOW + timedelta(days=i))
        intervals.append(state.stability)
    assert intervals == sorted(intervals)
    assert intervals[0] < intervals[-1]
    assert state.difficulty < 5.0           # 连续答对会变简单
    assert state.stability <= fsrs.MAX_STABILITY_DAYS


def test_failure_shrinks_interval_and_raises_difficulty():
    grown = fsrs.ReviewState()
    for i in range(3):
        grown = fsrs.review(grown, 90, NOW + timedelta(days=i))
    before = grown.stability

    failed = fsrs.review(grown, 30, NOW + timedelta(days=5))
    assert failed.stability < before
    assert failed.stability >= fsrs.MIN_STABILITY_DAYS
    assert failed.difficulty > grown.difficulty
    assert failed.lapses == 1
    gap_hours = (failed.due_at - (NOW + timedelta(days=5))).total_seconds() / 3600
    assert abs(gap_hours - failed.stability * 24) < 0.1


def test_fail_then_pass_recovers():
    state = fsrs.review(fsrs.ReviewState(), 70, NOW)
    state = fsrs.review(state, 20, NOW + timedelta(days=1))
    shrunk = state.stability
    state = fsrs.review(state, 95, NOW + timedelta(days=2))
    assert state.stability > shrunk


def test_retention_decays():
    state = fsrs.review(fsrs.ReviewState(), 85, NOW)
    assert fsrs.retention(state, NOW) == 1.0
    week_later = fsrs.retention(state, NOW + timedelta(days=7))
    assert 0 < week_later < 0.1


def test_bucket_due_puts_overdue_in_first_day():
    due = [NOW - timedelta(days=3), NOW, NOW + timedelta(days=2), NOW + timedelta(days=9)]
    buckets = fsrs.bucket_due(due, NOW, days=7)
    assert buckets[0] == 2          # 逾期 + 今天
    assert buckets[2] == 1
    assert sum(buckets) == 3        # 第 9 天超出 7 天窗口，不统计
