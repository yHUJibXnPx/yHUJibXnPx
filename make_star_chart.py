#!/usr/bin/env python3
"""
make_star_chart.py —— 生成 Star 统计图并注入 README 锚点

分层设计（每层都能单独测试）:
  数据层  GitHubSource  : 自动发现仓库 + 本地增量缓存（star 数没变就 0 次 stargazers 请求）
  绘图层  render()      : 纯函数，输入 {repo: [star 时间]}，不碰网络
  注入层  inject_readme(): 只做 README 锚点替换
  入口    main()        : 把三层串起来

README 锚点（有哪个就生成哪个，没有就跳过）:
  <!-- START_STAR_HISTORY_SELF --> ... <!-- END_STAR_HISTORY_SELF -->
  <!-- START_STAR_HISTORY_ALL -->  ... <!-- END_STAR_HISTORY_ALL -->

Token: 环境变量 METADATA_TOKEN，没有才交互输入。
"""
from __future__ import annotations

import getpass
import json
import logging
import os
import re
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Protocol

import matplotlib

matplotlib.use("Agg")  # 无显示环境（容器 / 服务器）也能出图
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import requests
from matplotlib import font_manager
from matplotlib.ticker import MaxNLocator

logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)

# ============================ 配置 ============================
USERNAME = "yHUJibXnPx"
README_FILE = Path("README.md")
CACHE_FILE = Path(".star_cache.json")  # 建议加入 .gitignore
EXCLUDE_REPOS = {USERNAME}             # 个人主页仓库本身不参与统计
MAX_BARS = 12                          # 排行榜最多显示几个项目
MAX_LABELS = 12                        # 时间线上最多给几个点标注仓库名


@dataclass(frozen=True)
class ChartSpec:
    anchor: str                         # README 锚点名
    output: str                         # 输出 PNG
    title: str
    repos: tuple[str, ...] | None = None  # None = 自动发现全部公开仓库


CHARTS = [
    ChartSpec("STAR_HISTORY_SELF", "star_history_self.png",
              "MacMini-M4-QEMU-Lab", ("MacMini-M4-QEMU-Lab",)),
    ChartSpec("STAR_HISTORY_ALL", "star_history_all.png", "All Projects"),
]

# ============================ 样式 ============================
BG, FG, MUTED, GREEN = "#0d1117", "#ffffff", "#8b949e", "#3fb950"
PALETTE = ["#f85149", "#58a6ff", "#d29922", "#f0883e", "#bc8cff",
           "#79c0ff", "#3fb950", "#ff7b72", "#a5d6ff", "#e3b341"]

Stars = dict[str, list[datetime]]  # repo -> 升序的 star 时间（UTC, naive）


def pick_fonts(candidates=("Comic Neue", "Comic Sans MS", "xkcd Script", "Humor Sans")):
    """只返回系统里真实存在的字体；DejaVu Sans 永远垫底（提供 ★ 等符号）。"""
    have = {f.name for f in font_manager.fontManager.ttflist}
    return [c for c in candidates if c in have] + ["DejaVu Sans"]


# ============================ 数据层 ============================
class StarSource(Protocol):
    def snapshot(self, names: list[str] | None) -> Stars: ...


class GitHubSource:
    """
    效率要点:
      1. /users/{u}/repos 一次拿到所有仓库的 stargazers_count
      2. count == 0 的仓库不请求 stargazers
      3. 本地缓存: count 与上次相同 -> 直接复用，不请求
         （极端情况：同一时间段内 1 个 star + 1 个 unstar 数量不变，下次有变化时自动修正）
    """

    API = "https://api.github.com"

    def __init__(self, token: str, cache_path: Path = CACHE_FILE):
        self.http = requests.Session()
        self.http.headers.update({
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
        })
        self.cache_path = cache_path
        self.cache: dict = self._load_cache()
        self._counts: dict[str, int] | None = None
        self.requests_made = 0

    # ---- 缓存 ----
    def _load_cache(self) -> dict:
        try:
            return json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_cache(self) -> None:
        tmp = self.cache_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.cache, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.cache_path)

    # ---- 请求 ----
    def _paged(self, url: str, accept: str):
        page = 1
        while True:
            r = self.http.get(url, params={"per_page": 100, "page": page},
                              headers={"Accept": accept}, timeout=30)
            self.requests_made += 1
            r.raise_for_status()
            yield from r.json()
            if "next" not in r.links:
                return
            page += 1
            time.sleep(0.3)

    def repo_counts(self) -> dict[str, int]:
        if self._counts is None:
            rows = self._paged(f"{self.API}/users/{USERNAME}/repos?type=owner",
                               "application/vnd.github+json")
            self._counts = {r["name"]: r["stargazers_count"]
                            for r in rows if not r["fork"] and r["name"] not in EXCLUDE_REPOS}
        return self._counts

    def _fetch_dates(self, repo: str) -> list[datetime]:
        rows = self._paged(f"{self.API}/repos/{USERNAME}/{repo}/stargazers",
                           "application/vnd.github.star+json")
        return sorted(datetime.strptime(i["starred_at"], "%Y-%m-%dT%H:%M:%SZ") for i in rows)

    # ---- 对外接口 ----
    def snapshot(self, names: list[str] | None) -> Stars:
        counts = self.repo_counts()
        names = sorted(counts) if names is None else list(names)
        result: Stars = {}
        for name in names:
            count = counts.get(name)
            if count is None:
                print(f"! 仓库 {name} 不在公开仓库列表中，按 0 star 处理")
                result[name] = []
                continue
            if count == 0:
                result[name] = []
                continue
            cached = self.cache.get(name)
            if cached and cached["count"] == count:
                result[name] = [datetime.fromisoformat(d) for d in cached["dates"]]
                continue
            print(f"拉取 {name} 的 Star 数据 ({count})...")
            try:
                dates = self._fetch_dates(name)
            except requests.RequestException as e:
                print(f"! 拉取 {name} 失败: {e}；改用旧缓存")
                dates = [datetime.fromisoformat(d) for d in cached["dates"]] if cached else []
            else:
                self.cache[name] = {"count": count, "dates": [d.isoformat() for d in dates]}
            result[name] = dates
        self._save_cache()
        return result


# ============================ 绘图层 ============================
def _short(name: str, n: int = 30) -> str:
    return name if len(name) <= n else name[: n - 1] + "…"


def _style_axes(ax) -> None:
    ax.set_facecolor(BG)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(FG)
    ax.tick_params(colors=FG, labelsize=9)
    ax.yaxis.set_major_locator(MaxNLocator(integer=True))  # Star 永远是整数


def _draw_ranking(ax, starred: list[tuple[str, int]], hidden_starred: int,
                  zero_count: int, colors: dict[str, str]) -> None:
    shown = starred[:MAX_BARS][::-1]
    names = [_short(n) for n, _ in shown]
    vals = [v for _, v in shown]
    ax.barh(range(len(vals)), vals, color=[colors[n] for n, _ in shown], height=0.6)
    ax.set_yticks(range(len(vals)))          # 每个条形都显示项目名，不被隔行省略
    ax.set_yticklabels(names, fontsize=8)
    for y, v in enumerate(vals):
        ax.text(v, y, f" {v}", color=FG, va="center", fontsize=9)
    ax.set_xlim(0, max(vals) * 1.25)
    ax.set_ylim(-0.6, max(len(vals), 5) - 0.4)  # 条目很少时也保持条形粗细合理
    ax.xaxis.set_major_locator(MaxNLocator(integer=True))
    ax.set_title("Stars by repo", color=FG, fontsize=11)

    notes = []
    if hidden_starred:
        notes.append(f"+ {hidden_starred} more with stars")
    if zero_count:
        notes.append(f"+ {zero_count} with 0 stars")
    if notes:
        ax.text(0, -0.14, "   ".join(notes), color=MUTED, fontsize=8,
                transform=ax.transAxes)


def _draw_timeline(ax, events: list[tuple[datetime, str]], now: datetime,
                   colors: dict[str, str], label_points: bool) -> None:
    first = events[0][0]
    span_days = max((now - first).days, 1)
    start = first - timedelta(days=span_days * 0.04)
    end = now + timedelta(days=span_days * 0.10)

    xs = [start] + [d for d, _ in events] + [now]
    n = len(events)
    ys = [0] + list(range(1, n + 1)) + [n]
    ax.step(xs, ys, where="post", color=GREEN, linewidth=2)
    ax.fill_between(xs, ys, step="post", color=GREEN, alpha=0.12)

    for i, (d, repo) in enumerate(events, 1):
        ax.plot(d, i, "o", color=colors[repo], markersize=6 if n > 30 else 8)
        if label_points:
            ax.annotate(_short(repo, 24), (d, i), xytext=(8, 6 + (i % 2) * 13),
                        textcoords="offset points", color=FG, fontsize=8)

    ax.set_xlim(start, end)
    ax.set_ylim(0, n * 1.2 + 1)
    loc = mdates.AutoDateLocator(minticks=3, maxticks=7)
    ax.xaxis.set_major_locator(loc)
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(loc))
    ax.grid(axis="y", color=FG, alpha=0.12, linewidth=0.8)
    ax.set_title("Total stars over time", color=FG, fontsize=11)


def render(title: str, snap: Stars, output: str | Path, now: datetime | None = None) -> Path:
    """纯绘图：不访问网络。布局由数据形态自动决定，不需要任何开关参数。"""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)

    starred = sorted(((r, len(d)) for r, d in snap.items() if d), key=lambda x: -x[1])
    zero_count = len(snap) - len(starred)
    colors = {r: PALETTE[i % len(PALETTE)] for i, (r, _) in enumerate(starred)}
    events = sorted((d, r) for r, ds in snap.items() for d in ds)

    with plt.xkcd(scale=1, length=100, randomness=2):
        plt.rcParams["path.effects"] = []        # xkcd 默认的白色描边在深色背景上很难看
        plt.rcParams["font.family"] = pick_fonts()  # 必须在 xkcd() 之后设置
        plt.rcParams["axes.linewidth"] = 1.5

        multi = len(snap) > 1 and events
        if multi:
            fig, (a1, a2) = plt.subplots(
                1, 2, figsize=(11, 5), facecolor=BG,
                gridspec_kw={"width_ratios": [1, 1.5]})
            axes = (a1, a2)
        else:
            fig, a2 = plt.subplots(figsize=(8, 4.8), facecolor=BG)
            axes = (a2,)
        for ax in axes:
            _style_axes(ax)

        if not events:
            for ax in axes:
                ax.set_xticks([]); ax.set_yticks([])
            a2.text(0.5, 0.5, f"No stars yet  ({len(snap)} repos)", color=MUTED,
                    ha="center", va="center", transform=a2.transAxes, fontsize=13)
        else:
            if multi:
                _draw_ranking(a1, starred, max(len(starred) - MAX_BARS, 0),
                              zero_count, colors)
            _draw_timeline(a2, events, now, colors,
                           label_points=multi and len(events) <= MAX_LABELS)
            a2.set_ylabel("GitHub Stars", color=FG, fontsize=10)

        fig.patch.set_linewidth(0)
        fig.patch.set_sketch_params(None)  # 画布本身不抖动，去掉图片边缘的小碎线
        fig.suptitle(f"★ Star History - {title}", color=GREEN, fontsize=16, fontweight="bold")
        fig.text(0.98, 0.01, "★ star-history", color=GREEN, fontsize=9, ha="right")
        fig.tight_layout()
        out = Path(output)
        fig.savefig(out, dpi=150, bbox_inches="tight", facecolor=BG)
        plt.close(fig)
    print(f"渲染成功: {out}")
    return out


# ============================ 注入层 ============================
def inject_readme(text: str, anchor: str, image: str) -> str | None:
    """锚点存在返回新文本，不存在返回 None。锚点本身永远保留。"""
    pat = re.compile(rf"(<!-- START_{anchor} -->).*?(<!-- END_{anchor} -->)", re.S)
    if not pat.search(text):
        return None
    block = f"\n![Star History Chart](./{image})\n"
    return pat.sub(lambda m: m.group(1) + block + m.group(2), text, count=1)


# ============================ 入口 ============================
def get_token() -> str:
    token = (os.environ.get("METADATA_TOKEN") or "").strip()
    if token:
        return token
    print("需要 fine-grained token: Contents(Read and write) + Metadata(Read-only)")
    return getpass.getpass("请输入 GitHub Token: ").strip()


def main() -> int:
    if not README_FILE.exists():
        print(f"未找到 {README_FILE}")
        return 1
    readme = README_FILE.read_text(encoding="utf-8")

    todo = [c for c in CHARTS if f"<!-- START_{c.anchor} -->" in readme]
    for c in CHARTS:
        if c not in todo:
            print(f"跳过 [{c.anchor}]：README 中没有此锚点")
    if not todo:
        return 0

    token = get_token()
    if not token:
        print("错误: Token 不能为空")
        return 1

    source = GitHubSource(token)
    try:
        for spec in todo:
            snap = source.snapshot(list(spec.repos) if spec.repos else None)
            render(spec.title, snap, spec.output)
            readme = inject_readme(readme, spec.anchor, spec.output) or readme
    except requests.HTTPError as e:
        print(f"GitHub API 错误: {e}\n{e.response.text[:300] if e.response is not None else ''}")
        return 1

    README_FILE.write_text(readme, encoding="utf-8")
    print(f"完成，本次共 {source.requests_made} 次 API 请求")
    return 0


if __name__ == "__main__":
    sys.exit(main())