"""Refresh the light and dark PR charts using an authenticated gh CLI."""

import base64
import json
import re
import subprocess
from collections import defaultdict
from datetime import datetime
from html import escape
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[2]
PROJECTS = {
    "sgl-project/rbg": "RBG",
    "sgl-project/sglang": "SGLang",
    "vllm-project/vllm": "vLLM",
    "kserve/kserve": "KServe",
    "trpc-group/trpc-agent-go": "tRPC-Agent-Go",
    "NVIDIA-NeMo/Curator": "NeMo Curator",
    "koordinator-sh/koordinator": "Koordinator",
    "oras-project/oras-go": "oras-go",
    "TencentBlueKing/bkmonitor-datalink": "bkmonitor-datalink",
    "apache/dubbo-kubernetes": "dubbo-kubernetes",
}
QUERY = """
query($endCursor: String) {
  user(login: "QIW9") {
    pullRequests(first: 100, after: $endCursor, states: [OPEN, MERGED],
                 orderBy: {field: CREATED_AT, direction: DESC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number state createdAt mergedAt
        repository { nameWithOwner visibility owner { avatarUrl(size: 56) } }
      }
    }
  }
}
"""


def public_pulls(pages):
    groups = defaultdict(dict)
    for page in pages:
        if page.get("errors"):
            raise ValueError("Incomplete GitHub response")
        connection = page["data"]["user"]["pullRequests"]
        for pr in connection["nodes"]:
            repo = pr["repository"]
            name = repo["nameWithOwner"]
            if repo["visibility"] != "PUBLIC" or name.lower().startswith("qiw9/"):
                continue
            if re.search(r"(^|[-_.])samples?($|[-_.])", name.rsplit("/", 1)[-1], re.IGNORECASE):
                continue
            if pr["state"] in ("OPEN", "MERGED"):
                groups[name][pr["number"]] = pr
    if not groups or pages[-1]["data"]["user"]["pullRequests"]["pageInfo"]["hasNextPage"]:
        raise ValueError("Missing or incomplete contribution data")
    return groups


def counts(prs):
    merged = sum(pr["state"] == "MERGED" for pr in prs.values())
    return merged, len(prs) - merged


def stats_text(merged, opened):
    return " · ".join(f"{n} {key}" for n, key in [(merged, "merged"), (opened, "open")] if n)


def chart_rows(groups):
    totals = {name: counts(prs) for name, prs in groups.items()}
    priority = {name: i for i, name in enumerate(PROJECTS)}

    def sort_key(name):
        merged, _ = totals[name]
        state, field = ("MERGED", "mergedAt") if merged else ("OPEN", "createdAt")
        latest = max(
            datetime.fromisoformat(pr[field]) for pr in groups[name].values() if pr["state"] == state
        )
        return -merged, -latest.timestamp(), priority.get(name, len(priority)), name

    ordered = sorted(groups, key=sort_key)
    rows = []
    limit = 8 if len(ordered) > 9 else 9
    for name in ordered[:limit]:
        prs = groups[name]
        icon = next(iter(prs.values()))["repository"]["owner"]["avatarUrl"]
        label = PROJECTS.get(name, name.rsplit("/", 1)[-1])
        rows.append((label, icon, *totals[name]))
    other = ordered[len(rows):]
    if other:
        merged, opened = zip(*(totals[name] for name in other))
        rows.append((f"{len(other)} more", "", sum(merged), sum(opened)))
    return rows


def avatars(rows, chart):
    # The SVG already contains the icons. Fetch only new or changed GitHub avatar URLs.
    cache = {}
    if chart.exists():
        for img in ElementTree.parse(chart).iterfind(".//{*}image"):
            cache[img.get("data-url")] = img.get("href")
    for _, url, _, _ in rows:
        if not url or url in cache:
            continue
        if urlparse(url).hostname != "avatars.githubusercontent.com" or not url.startswith("https://"):
            continue
        try:
            with urlopen(url, timeout=10) as response:
                mime = response.headers.get_content_type()
                data = response.read(100_000)
                if mime in ("image/png", "image/jpeg", "image/webp") and len(data) < 100_000:
                    cache[url] = f"data:{mime};base64," + base64.b64encode(data).decode()
        except OSError:
            print("Avatar unavailable, using the project initial")
    return cache


def render_chart(rows, icons, dark):
    if dark:
        bg, fg, muted, edge, rail = "#0d1117", "#f0f6fc", "#b1bac4", "#30363d", "#262d36"
        purple, green = "#bc8cff", "#3fb950"
    else:
        bg, fg, muted, edge, rail = "#ffffff", "#1f2328", "#59636e", "#d1d9e0", "#eaeef2"
        purple, green = "#8957e5", "#219653"

    frame = 53 + len(rows) * 36
    height = frame + 12
    total_m = sum(m for _, _, m, _ in rows)
    total_o = sum(o for _, _, _, o in rows)
    scale = 283 / max(m + o for _, _, m, o in rows)
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="350" height="{height}" '
        f'viewBox="0 0 350 {height}" role="img" aria-labelledby="title">',
        f'<title id="title">Public pull requests · {total_m} merged · {total_o} open</title>',
        '<style>text{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;'
        f'font-size:13px;font-weight:600;fill:{fg}}}'
        f'.stat{{font-size:12px;font-weight:400;fill:{muted};font-variant-numeric:tabular-nums}}</style>',
        f'<rect x=".5" y=".5" width="349" height="{frame - 1}" rx="9" fill="{bg}" stroke="{edge}"/>',
        '<text x="16" y="26">Pull requests</text>',
        f'<circle cx="176" cy="22" r="4" fill="{purple}"/>',
        f'<text class="stat" x="186" y="26">{total_m} merged</text>',
        f'<circle cx="277" cy="22" r="4" fill="{green}"/>',
        f'<text class="stat" x="287" y="26">{total_o} open</text>',
        f'<path stroke="{edge}" d="M16 41.5H334"/>',
        '<clipPath id="icon"><rect width="24" height="24" rx="5"/></clipPath>',
        '<clipPath id="bar"><rect width="283" height="5" rx="2.5"/></clipPath>',
    ]
    for index, (name, url, merged, opened) in enumerate(rows):
        svg.append(f'<g transform="translate(16 {54 + index * 36})">')
        if url in icons:
            svg.extend([
                '<rect width="24" height="24" fill="white" rx="5"/>',
                f'<image width="24" height="24" clip-path="url(#icon)" data-url="{escape(url)}" href="{icons[url]}"/>',
            ])
        else:
            initial = escape(name[0].upper()) if url else "···"
            svg.append(f'<rect width="24" height="24" fill="{rail}" rx="5"/>')
            svg.append(f'<text x="12" y="17" text-anchor="middle">{initial}</text>')
        caption = name if len(name) <= 20 else name[:18] + "…"
        stats = stats_text(merged, opened)
        svg.extend([
            f'<text x="35" y="11">{escape(caption)}</text>',
            f'<text x="318" y="11" text-anchor="end" class="stat">{stats}</text>',
            '<g transform="translate(35 19)" clip-path="url(#bar)">',
            f'<rect width="283" height="5" fill="{rail}"/>',
            f'<rect width="{(merged + opened) * scale:.2f}" height="5" fill="{green}"/>',
            f'<rect width="{merged * scale:.2f}" height="5" fill="{purple}"/>',
            '</g></g>',
        ])
    return "\n".join([*svg, "</svg>", ""])


def main():
    raw = subprocess.check_output(["gh", "api", "graphql", "--paginate", "--slurp", "-f", f"query={QUERY}"])
    groups = public_pulls(json.loads(raw))
    folder = ROOT / ".github/readme"
    rows = chart_rows(groups)
    icons = avatars(rows, folder / "pull-requests-light.svg")
    folder.mkdir(exist_ok=True)
    for theme in ("light", "dark"):
        path = folder / f"pull-requests-{theme}.svg"
        content = render_chart(rows, icons, theme == "dark")
        if not path.exists() or path.read_text() != content:
            path.write_text(content)
            print(f"Updated {path.relative_to(ROOT)}")
    print(f"{sum(len(prs) for prs in groups.values())} PRs in {len(groups)} public repositories")


if __name__ == "__main__":
    main()
