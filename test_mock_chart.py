#!/usr/bin/env python3
"""
test_mock_chart.py —— 不联网、不打补丁，直接把假数据喂给 render()。
输出到 mock_out/（建议加入 .gitignore）。
"""
import random
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import make_star_chart as m
from make_star_chart import RepoData

OUT = Path("mock_out")
OUT.mkdir(exist_ok=True)
NOW = datetime(2026, 12, 20, 12)
rng = random.Random(42)  # 固定种子，每次出同样的图


def stars(n, start, days):
    return sorted(start + timedelta(days=rng.randint(0, days)) for _ in range(n))


def commits(n_days, density=3, within=364):
    out = {}
    for _ in range(n_days):
        d = NOW.date() - timedelta(days=rng.randint(0, within))
        out[d] = out.get(d, 0) + rng.randint(1, density)
    return out


LANGS = ["Python", "Shell", "Dockerfile", "JavaScript", None, "Go", "Rust", "C"]

SCENARIOS = {
    # 你的真实形态: 16 个项目，2 个 star，提交稀疏
    "1_real_like": [
        RepoData("BeautyFetcher", "Python", [datetime(2026, 9, 28)], commits(30)),
        RepoData("DivinationMaster", "Python", [datetime(2026, 11, 18)], commits(20)),
        *[RepoData(f"repo-{i}", rng.choice(["Shell", "Dockerfile", "Python", None]),
                   [], commits(rng.randint(0, 15))) for i in range(14)],
    ],
    # 单仓库、0 star（SELF 图的现状）
    "2_single_zero": [RepoData("MacMini-M4-QEMU-Lab", "Shell", [], commits(60))],
    # 单仓库、有 star
    "3_single_stars": [RepoData("normal", "Python", stars(25, datetime(2026, 2, 1), 300), commits(80))],
    # 30 个项目，语言很多，提交密集
    "4_multi_30": [RepoData(f"repo-{i:02d}", rng.choice(LANGS),
                            stars(rng.choice([0, 0, 1, 3, 9]), datetime(2025, 12, 1), 360),
                            commits(rng.randint(5, 90), 6)) for i in range(30)],
    # Star History 风格：长期平稳后突然爆发
    "5_spike": [RepoData("viral", "Python",
                         sorted(stars(1200, datetime(2026, 5, 19), 150) +
                                stars(5000, datetime(2026, 11, 20), 30)),
                         commits(120, 10))],
    # 全是 0：一切都为空时也不能崩
    "6_all_empty": [RepoData("a"), RepoData("b")],
    # 同一天多个 star
    "7_same_day": [RepoData("a", "Go", [datetime(2026, 12, 19, 10)] * 3, commits(5)),
                   RepoData("b", "Go", [datetime(2026, 12, 19, 11)], {})],
}


def test_heat_level():
    assert m.heat_level(0, 10) == 0
    assert m.heat_level(1, 100) == 1       # 有提交 -> 至少一档
    assert m.heat_level(10, 10) == 4
    assert m.heat_level(5, 0) == 0


def test_auto_commit_filter():
    assert m.AUTO_COMMIT_RE.match("commit: 2026-12-20 00:16:27.371554675")
    assert not m.AUTO_COMMIT_RE.match("fix: 修复 ttyAMA0 串口问题")


def test_inject():
    text = "a\n<!-- START_X -->\nold\n<!-- END_X -->\nb"
    new = m.inject_readme(text, "X", "x.png")
    assert "old" not in new and "![Dashboard](./x.png)" in new
    assert "<!-- START_X -->" in new and "<!-- END_X -->" in new
    assert m.inject_readme(new, "X", "y.png").count("![Dashboard") == 1   # 幂等
    assert m.inject_readme(text, "NOPE", "x.png") is None


def test_render():
    for name, repos in SCENARIOS.items():
        out = m.render(f"Mock {name}", repos, OUT / f"mock_{name}.png", now=NOW)
        assert out.stat().st_size > 10_000, f"{name}: 图片异常小"


if __name__ == "__main__":
    print("➚ 开始 UI 极限测试...\n")
    test_heat_level()
    test_auto_commit_filter()
    test_inject()
    test_render()
    print(f"\n✓ 全部通过，图片在 {OUT}/")
    sys.exit(0)