"""字幕源的三处坑：片名带噪声搜不到、剧集被当成 movie 404、只有单语中英配不上。"""
from app.subtitles import service as sub


def test_clean_title_strips_site_noise():
    assert sub.clean_title("老友记第一季-电视剧") == "老友记"
    assert sub.clean_title("老友记第一季\n电视剧\n1994/豆瓣高分") == "老友记"
    assert sub.clean_title("疯狂动物城 (2016) 1080P 中字") == "疯狂动物城"
    # 保留季号时只去类型 / 年份 / 评分
    assert sub.clean_title("老友记第一季-电视剧", drop_episode=False) == "老友记第一季"


def test_normalize_kind_maps_series_to_tv():
    assert sub.normalize_kind("episode") == "tv"
    assert sub.normalize_kind("series") == "tv"
    assert sub.normalize_kind("TV") == "tv"
    assert sub.normalize_kind(None) == "movie"
    assert sub.normalize_kind("movie") == "movie"


def test_episode_token_from_release_name():
    assert sub.episode_token("friends.s02e13.720p.bluray") == "S02E13"
    assert sub.episode_token("Friends 1x05") == "S01E05"
    assert sub.episode_token("Friends Seasons 1 to 10 Complete Box Set") == ""


def test_pick_single_pair_requires_same_episode_for_tv():
    def c(i, lang, name):
        return sub.SubtitleCandidate(id=i, language=lang, release_name=name, cues=100, download_url="")

    cands = [c(1, "zh", "老友记 S01E01"), c(2, "en", "friends.s01e01"), c(3, "en", "friends.s02e05")]
    pair = sub.pick_single_pair(cands, same_episode=True)
    assert pair and pair[0].id == 1 and pair[1].id == 2      # 同集才配

    only_cross = [c(1, "zh", "老友记 S01E01"), c(2, "en", "friends.s02e05")]
    assert sub.pick_single_pair(only_cross, same_episode=True) is None
    # 电影不要求集号
    assert sub.pick_single_pair(only_cross, same_episode=False)[1].id == 2


class _Resp:
    def __init__(self, data):
        self._data = data

    def raise_for_status(self):
        return None

    def json(self):
        return self._data


class _Client:
    def __init__(self, mapping, calls):
        self.mapping = mapping
        self.calls = calls

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def get(self, path, params=None):
        q = (params or {}).get("q")
        self.calls.append(q)
        return _Resp(self.mapping.get(q, {"results": []}))


def test_search_titles_retries_with_cleaned_names(monkeypatch):
    calls: list[str] = []
    mapping = {"老友记": {"results": [{"tmdb_id": 1668, "name": "Friends", "year": 1994, "kind": "episode"}]}}
    monkeypatch.setattr(sub, "_client", lambda: _Client(mapping, calls))

    out = sub.search_titles("老友记第一季-电视剧")
    assert out[0]["tmdb_id"] == 1668
    # 原串 → 去类型年份 → 再去季集，逐级降级
    assert calls == ["老友记第一季-电视剧", "老友记第一季", "老友记"]
