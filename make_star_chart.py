#!/usr/bin/env python3
"""
make_star_chart.py —— 生成项目仪表盘图（KPI + 提交点阵 + 语言环形图 + Star 曲线）并注入 README

分层设计:
  数据层  GitHubSource  : 自动发现仓库；Star / 提交都带本地增量缓存
  绘图层  render()      : 纯函数，输入 [RepoData]，不碰网络
  注入层  inject_readme(): 只做 README 锚点替换
  入口    main()

README 锚点（有哪个生成哪个）:
  <!-- START_STAR_HISTORY_SELF --> ... <!-- END_STAR_HISTORY_SELF -->
  <!-- START_STAR_HISTORY_ALL -->  ... <!-- END_STAR_HISTORY_ALL -->

Token: 环境变量 METADATA_TOKEN，没有才交互输入。
"""
from __future__ import annotations

import getpass
import json
import math
import os
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Protocol

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import requests
from matplotlib.colors import to_rgb
from matplotlib.patches import FancyBboxPatch, Polygon
from matplotlib.ticker import FuncFormatter, MaxNLocator

# ============================ 配置 ============================
USERNAME = "yHUJibXnPx"
README_FILE = Path("README.md")
CACHE_FILE = Path(".star_cache.json")            # 建议加入 .gitignore
EXCLUDE_REPOS = {USERNAME}                       # 个人主页仓库不参与统计
COMMIT_WINDOW_DAYS = 371                         # 点阵图覆盖约 53 周
# 自动化脚本生成的提交（commit: 2026-12-20 00:16:27.xxx）不计入活跃度
AUTO_COMMIT_RE = re.compile(r"^commit: \d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}")


@dataclass(frozen=True)
class ChartSpec:
    anchor: str
    output: str
    title: str
    repos: tuple[str, ...] | None = None         # None = 自动发现全部公开仓库


CHARTS = [
    ChartSpec("STAR_HISTORY_SELF", "star_history_self.png",
              "MacMini-M4-QEMU-Lab", ("MacMini-M4-QEMU-Lab",)),
    ChartSpec("STAR_HISTORY_ALL", "star_history_all.png",
              f"{USERNAME} · Projects"),
]

# ============================ 样式 ============================
BG, CARD = "#0d1117", "#161b22"
FG, MUTED, GRID = "#e6edf3", "#8b949e", "#30363d"
ACCENT = "#3fb950"
HEAT = ["#161b22", "#0e4429", "#006d32", "#26a641", "#39d353"]
PALETTE = ["#58a6ff", "#f0883e", "#bc8cff", "#3fb950", "#f85149", "#d29922", "#79c0ff"]
LANG_COLORS = {
    "Python": "#3572A5", "Shell": "#89e051", "JavaScript": "#f1e05a",
    "TypeScript": "#3178c6", "Dockerfile": "#4b8bab", "Go": "#00ADD8",
    "C": "#7a7a7a", "Rust": "#dea584", "HTML": "#e34c26", "Other": "#6e7681",
}


@dataclass
class RepoData:
    name: str
    language: str | None = None
    stars: list[datetime] = field(default_factory=list)   # 升序，UTC naive
    commits: dict[date, int] = field(default_factory=dict)


# ============================ 数据层 ============================
class StarSource(Protocol):
    def snapshot(self, names: list[str] | None) -> list[RepoData]: ...


class GitHubSource:
    """
    请求量控制:
      * /users/{u}/repos 一次拿到 star 数 / 语言 / pushed_at
      * star 数为 0 -> 不请求 stargazers；star 数没变 -> 用缓存
      * pushed_at 没变 -> 提交数据用缓存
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
        self._info: dict[str, dict] | None = None
        self.requests_made = 0

    def _load_cache(self) -> dict:
        try:
            return json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_cache(self) -> None:
        tmp = self.cache_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.cache, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.cache_path)

    def _paged(self, url: str, accept: str, **params):
        page = 1
        while True:
            r = self.http.get(url, params={**params, "per_page": 100, "page": page},
                              headers={"Accept": accept}, timeout=30)
            self.requests_made += 1
            r.raise_for_status()
            yield from r.json()
            if "next" not in r.links:
                return
            page += 1
            time.sleep(0.3)

    def repo_info(self) -> dict[str, dict]:
        if self._info is None:
            rows = self._paged(f"{self.API}/users/{USERNAME}/repos",
                               "application/vnd.github+json", type="owner")
            self._info = {r["name"]: r for r in rows
                          if not r["fork"] and r["name"] not in EXCLUDE_REPOS}
        return self._info

    def _fetch_stars(self, repo: str) -> list[datetime]:
        rows = self._paged(f"{self.API}/repos/{USERNAME}/{repo}/stargazers",
                           "application/vnd.github.star+json")
        return sorted(datetime.strptime(i["starred_at"], "%Y-%m-%dT%H:%M:%SZ") for i in rows)

    def _fetch_commits(self, repo: str) -> dict[str, int]:
        since = (datetime.now(timezone.utc) - timedelta(days=COMMIT_WINDOW_DAYS))
        rows = self._paged(f"{self.API}/repos/{USERNAME}/{repo}/commits",
                           "application/vnd.github+json",
                           since=since.strftime("%Y-%m-%dT%H:%M:%SZ"))
        days: Counter[str] = Counter()
        for c in rows:
            info = c["commit"]
            if AUTO_COMMIT_RE.match(info["message"]):
                continue
            days[info["author"]["date"][:10]] += 1
        return dict(days)

    def snapshot(self, names: list[str] | None) -> list[RepoData]:
        info = self.repo_info()
        names = sorted(info) if names is None else list(names)
        out: list[RepoData] = []
        for name in names:
            meta = info.get(name)
            if meta is None:
                print(f"! 仓库 {name} 不在公开仓库列表中，已跳过")
                continue
            entry = self.cache.setdefault(name, {})

            # --- stars ---
            count = meta["stargazers_count"]
            if count == 0:
                stars: list[datetime] = []
            elif entry.get("count") == count and "dates" in entry:
                stars = [datetime.fromisoformat(d) for d in entry["dates"]]
            else:
                print(f"拉取 {name} 的 Star ({count})...")
                try:
                    stars = self._fetch_stars(name)
                    entry["count"], entry["dates"] = count, [d.isoformat() for d in stars]
                except requests.RequestException as e:
                    print(f"! Star 拉取失败 {name}: {e}；使用旧缓存")
                    stars = [datetime.fromisoformat(d) for d in entry.get("dates", [])]

            # --- commits ---
            pushed = meta["pushed_at"]
            if entry.get("pushed_at") != pushed or "commits" not in entry:
                print(f"拉取 {name} 的提交记录...")
                try:
                    entry["commits"] = self._fetch_commits(name)
                    entry["pushed_at"] = pushed
                except requests.RequestException as e:
                    print(f"! 提交拉取失败 {name}: {e}；使用旧缓存")
            commits = {date.fromisoformat(k): v for k, v in entry.get("commits", {}).items()}

            out.append(RepoData(name, meta.get("language"), stars, commits))
        self._save_cache()
        return out


# ============================ 绘图层 ============================
def heat_level(v: int, mx: int) -> int:
    """0 = 无提交；其余按最大值分 4 档，保证有提交的格子至少是第 1 档。"""
    return 0 if v <= 0 or mx <= 0 else max(1, math.ceil(4 * v / mx))


def _panel_title(ax, text: str) -> None:
    ax.set_title(text.upper(), loc="left", color=MUTED, fontsize=8.5,
                 fontweight="bold", pad=10)


def _draw_kpis(ax, items: list[tuple[str, str]]) -> None:
    ax.axis("off")
    ax.set_xlim(0, len(items))
    ax.set_ylim(0, 1)
    for i, (value, label) in enumerate(items):
        ax.text(i + 0.02, 0.52, value, color=FG, fontsize=26, fontweight="bold", va="bottom")
        ax.text(i + 0.02, 0.38, label, color=MUTED, fontsize=9.5, va="top")


def _draw_heatmap(ax, commits: dict[date, int], today: date) -> None:
    ax.axis("off")
    first = today - timedelta(days=364)
    first -= timedelta(days=(first.weekday() + 1) % 7)       # 回到周日
    ncol = (today - first).days // 7 + 1
    mx = max((c for d, c in commits.items() if first <= d <= today), default=0)

    last_m, last_col = None, -9
    for col in range(ncol):
        week = first + timedelta(days=7 * col)
        if week.month != last_m:
            last_m = week.month
            if col - last_col >= 3:
                ax.text(col, -0.7, week.strftime("%b"), color=MUTED, fontsize=8, va="bottom")
                last_col = col
        for row in range(7):
            d = week + timedelta(days=row)
            if d > today:
                break
            lvl = heat_level(commits.get(d, 0), mx)
            ax.add_patch(FancyBboxPatch(
                (col + 0.07, row + 0.07), 0.78, 0.78,
                boxstyle="round,pad=0,rounding_size=0.14",
                fc=HEAT[lvl], ec="none"))
    for row, name in ((1, "Mon"), (3, "Wed"), (5, "Fri")):
        ax.text(-0.5, row + 0.5, name, color=MUTED, fontsize=7.5, ha="right", va="center")

    # Less ▢▢▢▢▢ More
    x0 = ncol - 9.5
    ax.text(x0 - 0.4, 7.95, "Less", color=MUTED, fontsize=7.5, ha="right", va="center")
    for i, c in enumerate(HEAT):
        ax.add_patch(FancyBboxPatch((x0 + i * 1.1, 7.5), 0.9, 0.9,
                                    boxstyle="round,pad=0,rounding_size=0.14",
                                    fc=c, ec="none"))
    ax.text(x0 + 5.5 + 0.1, 7.95, "More", color=MUTED, fontsize=7.5, ha="left", va="center")

    ax.set_xlim(-3, ncol + 0.2)
    ax.set_ylim(8.6, -1.6)
    ax.set_aspect("equal")


def _draw_languages(ax, repos: list[RepoData]) -> None:
    ax.axis("off")
    cnt = Counter(r.language or "Other" for r in repos).most_common()
    items = cnt[:6]
    rest = sum(v for _, v in cnt[6:])
    if rest:
        items.append(("more", rest))
    colors = [LANG_COLORS.get(n, PALETTE[i % len(PALETTE)]) for i, (n, _) in enumerate(items)]
    ax.pie([v for _, v in items], colors=colors, startangle=90, counterclock=False,
           radius=1.0, wedgeprops=dict(width=0.36, edgecolor=BG, linewidth=2))
    ax.text(0, 0.08, str(len(repos)), color=FG, fontsize=22, fontweight="bold",
            ha="center", va="center")
    ax.text(0, -0.28, "repos", color=MUTED, fontsize=9, ha="center", va="center")
    total = sum(v for _, v in items)
    top = (len(items) - 1) / 2
    for i, ((name, v), c) in enumerate(zip(items, colors)):
        y = (top - i) * 0.34
        ax.scatter([1.35], [y], marker="s", s=38, color=c)
        ax.text(1.5, y, f"{name}", color=FG, fontsize=9, va="center")
        ax.text(3.0, y, f"{round(100 * v / total)}%", color=MUTED, fontsize=9,
                va="center", ha="right")
    ax.set_xlim(-1.15, 3.1)
    ax.set_ylim(-1.6, 1.6)
    ax.set_aspect("equal")


def _draw_timeline(ax, events: list[tuple[datetime, str]], now: datetime,
                   label_repos: bool) -> None:
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.set_facecolor(BG)
    ax.tick_params(colors=MUTED, labelsize=8, length=0)
    n = len(events)

    if n == 0:
        start = now - timedelta(days=365)
        xs, ys = [start, now], [0, 0]
    else:
        first = events[0][0]
        span = max((now - first).days, 1)
        start = first - timedelta(days=span * 0.03)
        xs = [start] + [d for d, _ in events] + [now]
        ys = [0] + list(range(1, n + 1)) + [n]
    xn = mdates.date2num(xs)
    ymax = max(n, 3) * 1.25

    ax.plot(xn, ys, color=ACCENT, linewidth=2.4, solid_capstyle="round", zorder=3)
    if n:
        poly = Polygon(list(zip(xn, ys)) + [(xn[-1], 0), (xn[0], 0)], closed=True,
                       fc="none", ec="none", transform=ax.transData)
        ax.add_patch(poly)
        rgb = to_rgb(ACCENT)
        ramp = np.zeros((256, 1, 4))
        ramp[..., :3] = rgb
        ramp[:, 0, 3] = np.linspace(0.40, 0.0, 256)         # 越靠近曲线越实
        im = ax.imshow(ramp, extent=[xn[0], xn[-1], 0, ymax], origin="upper",
                       aspect="auto", zorder=2)
        im.set_clip_path(poly)

        if n <= 30:
            for i, (d, repo) in enumerate(events, 1):
                ax.plot(mdates.date2num(d), i, "o", color=BG, markeredgecolor=ACCENT,
                        markeredgewidth=2, markersize=7, zorder=4)
                if label_repos and n <= 8:
                    ax.annotate(repo, (mdates.date2num(d), i), xytext=(9, 7 + (i % 2) * 12),
                                textcoords="offset points", color=FG, fontsize=8)
        ax.annotate(f"{n:,} star{'s' if n != 1 else ''}", (xn[-1], n), xytext=(-8, 12),
                    textcoords="offset points", color=FG, fontsize=12,
                    fontweight="bold", ha="right")
        ax.plot(xn[-1], n, "o", color=ACCENT, markersize=8, zorder=5)
    else:
        ax.text(0.5, 0.55, "No stars yet", color=MUTED, fontsize=13,
                ha="center", transform=ax.transAxes)

    span_n = xn[-1] - xn[0]
    ax.set_xlim(xn[0], xn[-1] + span_n * 0.03)
    ax.set_ylim(0, ymax)
    ax.xaxis_date()
    loc = mdates.AutoDateLocator(minticks=3, maxticks=6)
    ax.xaxis.set_major_locator(loc)
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(loc))
    ax.yaxis.set_major_locator(MaxNLocator(integer=True, nbins=5))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{int(v):,}"))
    if n:
        ax.grid(axis="y", color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
    else:
        ax.set_yticks([])  # 没有 star 时不画刻度和网格线，文字不会被线穿过
    ax.set_ylim(0, ymax)


def render(title: str, repos: list[RepoData], output: str | Path,
           now: datetime | None = None) -> Path:
    """纯绘图。布局由数据自动决定：多仓库显示语言环形图，单仓库让 Star 曲线占满整行。"""
    now = now or datetime.now(timezone.utc).replace(tzinfo=None)
    today = now.date()

    commits: Counter[date] = Counter()
    for r in repos:
        commits.update(r.commits)
    window_start = today - timedelta(days=364)
    in_window = {d: c for d, c in commits.items() if window_start <= d <= today}
    events = sorted((d, r.name) for r in repos for d in r.stars)
    multi = len(repos) > 1

    fig = plt.figure(figsize=(11, 7.2), facecolor=BG)
    gs = fig.add_gridspec(3, 2, height_ratios=[0.75, 2.0, 2.9], width_ratios=[1, 1.75],
                          hspace=0.5, wspace=0.12,
                          left=0.05, right=0.97, top=0.89, bottom=0.07)
    ax_k = fig.add_subplot(gs[0, :])
    ax_h = fig.add_subplot(gs[1, :])
    if multi:
        ax_d = fig.add_subplot(gs[2, 0])
        ax_t = fig.add_subplot(gs[2, 1])
    else:
        ax_t = fig.add_subplot(gs[2, :])

    _draw_kpis(ax_k, [
        (f"{len(events):,}", "stars"),
        (f"{len(repos):,}", "repos" if multi else "repo"),
        (f"{sum(in_window.values()):,}", "commits · last 52 weeks"),
        (f"{len(in_window):,}", "active days"),
    ])
    _draw_heatmap(ax_h, dict(commits), today)
    _panel_title(ax_h, "Commit activity")
    if multi:
        _draw_languages(ax_d, repos)
        _panel_title(ax_d, "Languages")
    _draw_timeline(ax_t, events, now, label_repos=multi)
    _panel_title(ax_t, "Stars over time")

    fig.text(0.05, 0.955, title, color=FG, fontsize=18, fontweight="bold", va="center")
    fig.text(0.97, 0.955, f"updated {today.isoformat()}", color=MUTED, fontsize=9,
             ha="right", va="center")

    out = Path(output)
    fig.savefig(out, dpi=150, facecolor=BG)
    plt.close(fig)
    print(f"渲染成功: {out}")
    return out


# ============================ 注入层 ============================
def inject_readme(text: str, anchor: str, image: str) -> str | None:
    """锚点存在返回新文本，不存在返回 None。锚点本身永远保留。"""
    pat = re.compile(rf"(<!-- START_{anchor} -->).*?(<!-- END_{anchor} -->)", re.S)
    if not pat.search(text):
        return None
    block = f"\n![Dashboard](./{image})\n"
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
            repos = source.snapshot(list(spec.repos) if spec.repos else None)
            render(spec.title, repos, spec.output)
            readme = inject_readme(readme, spec.anchor, spec.output) or readme
    except requests.HTTPError as e:
        body = e.response.text[:300] if e.response is not None else ""
        print(f"GitHub API 错误: {e}\n{body}")
        return 1

    README_FILE.write_text(readme, encoding="utf-8")
    print(f"完成，本次共 {source.requests_made} 次 API 请求")
    return 0


if __name__ == "__main__":
    sys.exit(main())