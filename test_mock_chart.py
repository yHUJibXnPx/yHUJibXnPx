#!/usr/bin/env python3
"""
test_mock_chart.py —— 不联网、不打补丁，直接把假数据喂给 render()。
输出到 mock_out/（建议加入 .gitignore，避免被 git add -A 提交）。
"""
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

import make_star_chart as m

OUT = Path("mock_out")
OUT.mkdir(exist_ok=True)
NOW = datetime(2026, 12, 20)
rng = random.Random(42)  # 固定种子：每次生成同样的图，便于对比


def scatter(n, start, days):
    return sorted(start + timedelta(days=rng.randint(0, days)) for _ in range(n))


SCENARIOS = {
    "1_zero":          {"zero-1": [], "zero-2": []},
    "2_single_star":   {"single": [datetime(2023, 5, 1)]},
    "3_normal":        {"normal": scatter(60, datetime(2023, 1, 1), 365)},
    "4_multi_30":      {f"repo-{i:02d}": scatter(rng.choice([0, 0, 0, 1, 2, 5, 12]),
                                                  datetime(2025, 6, 1), 400)
                        for i in range(1, 31)},
    "5_long_10y":      {"long": scatter(150, datetime(2015, 1, 1), 3650)},
    "6_same_day":      {"a": [datetime(2026, 12, 19, 10)] * 3,
                        "b": [datetime(2026, 12, 19, 11)]},
    "7_real_like":     {"BeautyFetcher": [datetime(2026, 9, 28)],
                        "DivinationMaster": [datetime(2026, 11, 18)],
                        **{f"zero-{i}": [] for i in range(14)}},
}


def test_render():
    for name, snap in SCENARIOS.items():
        out = m.render(f"Mock {name}", snap, OUT / f"mock_{name}.png", now=NOW)
        assert out.stat().st_size > 5_000, f"{name}: 图片异常小"


def test_inject():
    text = "a\n<!-- START_X -->\nold\n<!-- END_X -->\nb"
    new = m.inject_readme(text, "X", "x.png")
    assert "old" not in new and "![Star History Chart](./x.png)" in new
    assert "<!-- START_X -->" in new and "<!-- END_X -->" in new  # 锚点保留
    assert m.inject_readme(new, "X", "y.png").count("![Star") == 1  # 幂等，不叠加
    assert m.inject_readme(text, "NOPE", "x.png") is None


if __name__ == "__main__":
    print("➚ 开始 UI 极限测试...\n")
    test_inject()
    test_render()
    print(f"\n✓ 全部通过，图片在 {OUT}/")
    sys.exit(0)