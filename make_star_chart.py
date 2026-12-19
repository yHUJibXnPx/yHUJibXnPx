import os, re, time, getpass, requests
from datetime import datetime, timezone
from dataclasses import dataclass, field

import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib.ticker import MaxNLocator

USERNAME = "yHUJibXnPx"
README_FILE = "README.md"
BG, FG, GREEN = "#0d1117", "#ffffff", "#3fb950"
PALETTE = ["#f85149", "#58a6ff", "#d29922", "#f0883e", "#bc8cff", "#79c0ff", "#a5d6ff"]

@dataclass
class ChartConfig:
    anchor: str
    output: str
    title: str
    repos: list = field(default_factory=list)   # 空列表 = 自动发现全部公开仓库

CHARTS = [
    ChartConfig("STAR_HISTORY_SELF", "star_history_self.png",
                "Current Repo", ["MacMini-M4-QEMU-Lab"]),
    ChartConfig("STAR_HISTORY_ALL", "star_history_all.png", "All Projects"),
]

# ---------- 数据层 ----------
class GitHub:
    def __init__(self, token):
        self.s = requests.Session()
        self.s.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github.star+json",
            "X-GitHub-Api-Version": "2022-11-28",
        })
        self._cache = {}

    def _paged(self, url):
        page = 1
        while True:
            r = self.s.get(url, params={"per_page": 100, "page": page}, timeout=30)
            r.raise_for_status()
            yield from r.json()
            if "next" not in r.links:
                return
            page += 1
            time.sleep(0.3)

    def repo_stats(self):
        """一次性拿到所有公开仓库的 star 数（自动发现，无需手写列表）"""
        if "_all" not in self._cache:
            self._cache["_all"] = {
                r["name"]: r["stargazers_count"]
                for r in self._paged(f"https://api.github.com/users/{USERNAME}/repos")
                if not r.get("fork")
            }
        return self._cache["_all"]

    def star_dates(self, repo):
        if repo not in self._cache:
            url = f"https://api.github.com/repos/{USERNAME}/{repo}/stargazers"
            self._cache[repo] = sorted(
                datetime.strptime(i["starred_at"], "%Y-%m-%dT%H:%M:%SZ")
                for i in self._paged(url)
            )
        return self._cache[repo]

# ---------- 绘图层 ----------
def style_axes(ax):
    ax.set_facecolor(BG)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(FG)
    ax.tick_params(colors=FG)
    ax.yaxis.set_major_locator(MaxNLocator(integer=True))

def draw_ranking(ax, starred, zero_count):
    names = [n for n, _ in starred][::-1]
    vals = [v for _, v in starred][::-1]
    ax.barh(names, vals, color=PALETTE[0], height=0.6)
    for y, v in enumerate(vals):
        ax.text(v + 0.05, y, str(v), color=FG, va="center")
    ax.xaxis.set_major_locator(MaxNLocator(integer=True))
    ax.set_xlim(0, max(vals + [1]) * 1.25)
    ax.set_title("Stars by repo", color=FG, fontsize=11)
    if zero_count:
        ax.text(0, -0.12, f"+ {zero_count} repos with 0 stars", color="#8b949e",
                transform=ax.transAxes, fontsize=9)
    ax.tick_params(colors=FG)

def draw_timeline(ax, events):
    """events: [(datetime, repo_name)] 按时间排序；合计累计线 + 事件点直接标注仓库名"""
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    xs = [d for d, _ in events] + [now]
    ys = list(range(1, len(events) + 1)) + [len(events)]
    ax.step(xs, ys, where="post", color=GREEN, linewidth=2)
    for i, (d, repo) in enumerate(events, 1):
        ax.plot(d, i, "o", color=PALETTE[(i - 1) % len(PALETTE)], markersize=7)
        ax.annotate(repo, (d, i), xytext=(8, 8 + (i % 2) * 14),
                    textcoords="offset points", color=FG, fontsize=9)
    span = (xs[-1] - xs[0]).days
    pad = mdates.date2num(xs[-1]) - mdates.date2num(xs[0])
    ax.set_xlim(mdates.date2num(xs[0]) - max(pad * .05, 1),
                mdates.date2num(xs[-1]) + max(pad * .15, 2))
    ax.set_ylim(0, max(len(events) + 1, 3))
    loc = mdates.AutoDateLocator(minticks=4, maxticks=8)
    ax.xaxis.set_major_locator(loc)
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(loc))
    ax.set_title("Total stars over time", color=FG, fontsize=11)

def render(cfg: ChartConfig, gh: GitHub):
    stats = gh.repo_stats()
    repos = cfg.repos or list(stats)
    starred = sorted(((r, stats.get(r, 0)) for r in repos if stats.get(r, 0) > 0),
                     key=lambda x: -x[1])
    zero_count = len(repos) - len(starred)

    events = sorted((d, r) for r, _ in starred for d in gh.star_dates(r))

    plt.xkcd(scale=1, length=100, randomness=2)
    plt.rcParams["font.family"] = ["Comic Neue", "Comic Sans MS", "DejaVu Sans", "sans-serif"]
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(11, 5), facecolor=BG,
                                 gridspec_kw={"width_ratios": [1, 1.5]})
    for a in (a1, a2):
        style_axes(a)

    if events:
        draw_ranking(a1, starred, zero_count)
        draw_timeline(a2, events)
    else:
        for a in (a1, a2):
            a.set_xticks([]); a.set_yticks([])
        a2.text(.5, .5, "No stars yet ☆", color=FG, ha="center", transform=a2.transAxes)

    fig.suptitle(f"★ Star History - {cfg.title}", color=GREEN, fontsize=16, fontweight="bold")
    fig.tight_layout()
    fig.savefig(cfg.output, dpi=150, bbox_inches="tight", facecolor=BG)
    plt.close(fig); plt.rcdefaults()

# ---------- README 注入（沿用你原来的逻辑） ----------
def inject(anchor, image):
    with open(README_FILE, encoding="utf-8") as f:
        text = f.read()
    pat = rf"(<!-- START_{anchor} -->\n).*?(\n<!-- END_{anchor} -->)"
    if not re.search(pat, text, flags=re.S):
        print(f"README 未找到 {anchor} 锚点，跳过"); return
    text = re.sub(pat, rf"\g<1>![Star History Chart](./{image})\g<2>", text, flags=re.S)
    with open(README_FILE, "w", encoding="utf-8") as f:
        f.write(text)

if __name__ == "__main__":
    token = (os.environ.get("METADATA_TOKEN") or getpass.getpass("GitHub Token: ")).strip()
    if not token:
        raise SystemExit("Token 不能为空")
    gh = GitHub(token)
    readme = open(README_FILE, encoding="utf-8").read()
    for cfg in CHARTS:
        if f"<!-- START_{cfg.anchor} -->" not in readme:
            print(f"跳过 {cfg.anchor}"); continue
        render(cfg, gh)
        inject(cfg.anchor, cfg.output)