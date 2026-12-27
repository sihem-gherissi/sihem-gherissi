import json
import os
import re
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

START_MARKER = "<!-- SELF-AUDIT:START -->"
END_MARKER = "<!-- SELF-AUDIT:END -->"
API_BASE = "https://api.github.com"
OWNER = os.environ.get("GITHUB_REPOSITORY_OWNER", "sihem-gherissi")
TOKEN = os.environ.get("GITHUB_TOKEN", "")
README_PATH = Path("README.md")

FLAGSHIPS = [
    "minios",
    "simex-kv",
    "mini-autograd",
    "arabic-nlp-benchmark",
    "multilingual-rag",
    "ai-code-evaluator",
    "rtl-lint",
    "repo-pulse",
]

FEATURED_ORDER = [
    "minios",
    "simex-kv",
    "mini-autograd",
    "build-your-own-math-engine",
    "numlab",
    "rtl-lint",
    "arabic-nlp-benchmark",
    "multilingual-rag",
    "ai-code-evaluator",
    "repo-pulse",
    "awesome-arabic-dev",
]


def api_get(path: str):
    url = f"{API_BASE}{path}"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"{OWNER}-self-audit",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if TOKEN:
        headers["Authorization"] = f"Bearer {TOKEN}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 404):
            return None
        raise


def fetch_public_repos():
    repos = []
    page = 1
    while True:
        batch = api_get(
            f"/users/{OWNER}/repos?type=owner&sort=pushed&per_page=100&page={page}"
        )
        if not batch:
            break
        repos.extend(r for r in batch if not r.get("fork") and not r.get("archived"))
        if len(batch) < 100:
            break
        page += 1
    return repos


def format_duration(started_at: str, updated_at: str) -> str:
    if not started_at or not updated_at:
        return "-"
    try:
        s = datetime.fromisoformat(started_at.replace("Z", "+00:00"))
        e = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
        seconds = max(0, int((e - s).total_seconds()))
        if seconds < 60:
            return f"{seconds}s"
        mins, rem = divmod(seconds, 60)
        return f"{mins}m {rem}s"
    except ValueError:
        return "-"


def fetch_latest_ci(repo_name: str) -> dict:
    data = api_get(f"/repos/{OWNER}/{repo_name}/actions/runs?per_page=1")
    if not data or not data.get("workflow_runs"):
        return {"state": "none", "duration": "-", "workflow": "-"}
    run = data["workflow_runs"][0]
    status = run.get("status", "")
    conclusion = run.get("conclusion", "")
    if status != "completed":
        state = "running"
    elif conclusion == "success":
        state = "passing"
    elif conclusion in ("failure", "timed_out"):
        state = "failing"
    else:
        state = conclusion or "unknown"
    duration = format_duration(run.get("run_started_at", ""), run.get("updated_at", ""))
    workflow = (run.get("name") or "-").strip()
    return {"state": state, "duration": duration, "workflow": workflow}


def fetch_latest_commit(repo_name: str, default_branch: str) -> str:
    data = api_get(f"/repos/{OWNER}/{repo_name}/commits?sha={default_branch}&per_page=1")
    if not data:
        return "-"
    sha = (data[0].get("sha") or "")[:7]
    return sha or "-"


def fetch_latest_release(repo_name: str) -> str:
    data = api_get(f"/repos/{OWNER}/{repo_name}/releases/latest")
    if not data:
        return "-"
    return data.get("tag_name") or "-"


def repo_hygiene_score(repo: dict, ci_state: str, now: datetime) -> int:
    score = 0
    if (repo.get("description") or "").strip():
        score += 1
    if repo.get("topics"):
        score += 1
    if repo.get("license"):
        score += 1
    if ci_state == "passing":
        score += 1
    pushed = repo.get("pushed_at", "")
    if pushed:
        pushed_dt = datetime.fromisoformat(pushed.replace("Z", "+00:00"))
        if now - pushed_dt <= timedelta(days=90):
            score += 1
    return score


def sort_key(repo: dict):
    name = repo["name"]
    if name in FEATURED_ORDER:
        return (0, FEATURED_ORDER.index(name))
    return (1, name.lower())


def build_section() -> str:
    now = datetime.now(timezone.utc)
    repos = [r for r in fetch_public_repos() if r["name"] != OWNER]
    repos.sort(key=sort_key)

    all_rows = []
    flagship_rows = []
    attention_items = []
    lang_counter = Counter()

    passing_ci = 0
    with_ci = 0
    with_license = 0
    total_stars = 0
    total_score = 0
    repo_map = {}

    for repo in repos:
        name = repo["name"]
        url = repo["html_url"]
        lang = repo.get("language") or "-"
        if lang != "-":
            lang_counter[lang] += 1
        ci_info = fetch_latest_ci(name)
        ci = ci_info["state"]
        if ci != "none":
            with_ci += 1
        if ci == "passing":
            passing_ci += 1
        if ci not in ("none", "passing", "running"):
            attention_items.append(f"- [`{name}`]({url}): latest CI state is `{ci}`")
        release = fetch_latest_release(name)
        if repo.get("license"):
            with_license += 1
        stars = int(repo.get("stargazers_count") or 0)
        total_stars += stars
        score = repo_hygiene_score(repo, ci, now)
        total_score += score
        pushed_date = (repo.get("pushed_at") or "")[:10] or "-"
        all_rows.append(
            f"| [`{name}`]({url}) | `{lang}` | `{ci}` | `{release}` | `{score}/5` | `{pushed_date}` |"
        )
        repo_map[name] = {
            "url": url,
            "ci": ci_info,
            "release": release,
            "open": int(repo.get("open_issues_count") or 0),
            "branch": repo.get("default_branch") or "main",
        }

    for name in FLAGSHIPS:
        if name not in repo_map:
            continue
        info = repo_map[name]
        sha = fetch_latest_commit(name, info["branch"])
        ci_state = info["ci"]["state"]
        ci_dur = info["ci"]["duration"]
        ci_label = f"`{ci_state}` ({ci_dur})" if ci_dur != "-" else f"`{ci_state}`"
        flagship_rows.append(
            f"| [`{name}`]({info['url']}) | `{info['release']}` | `{sha}` | {ci_label} | `{info['open']}` |"
        )

    count = len(repos)
    avg_score = f"{total_score / count:.1f}/5" if count else "0.0/5"
    timestamp = now.strftime("%Y-%m-%d %H:%M UTC")
    lang_summary = ", ".join(f"`{k}` ({v})" for k, v in lang_counter.most_common())

    lines = [
        START_MARKER,
        "## Live Repository Audit",
        "",
        "Automatically generated daily via GitHub Actions (`scripts/audit_profile.py`).",
        f"Last verified: `{timestamp}`.",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Public repositories audited | `{count}` |",
        f"| Repositories with passing CI | `{passing_ci}/{with_ci}` |",
        f"| Repositories with license | `{with_license}/{count}` |",
        f"| Average hygiene score | `{avg_score}` |",
        f"| Distinct primary languages | `{len(lang_counter)}` |",
        f"| Total stars | `{total_stars}` |",
        "",
        f"Primary languages: {lang_summary}",
        "",
        "### Flagship Telemetry",
        "",
        "| Repository | Release | Head | Latest CI | Open Issues/PRs |",
        "| --- | --- | --- | --- | --- |",
        *flagship_rows,
        "",
    ]

    if attention_items:
        lines.extend([
            "### Attention Needed",
            "",
            *attention_items,
            "",
        ])

    lines.extend([
        "### All Public Repositories",
        "",
        "| Repository | Language | CI | Release | Hygiene | Last Push |",
        "| --- | --- | --- | --- | --- | --- |",
        *all_rows,
        END_MARKER,
    ])
    return "\n".join(lines)


def update_readme(section: str) -> None:
    content = README_PATH.read_text(encoding="utf-8")
    pattern = re.compile(
        re.escape(START_MARKER) + r".*?" + re.escape(END_MARKER),
        re.DOTALL,
    )
    if pattern.search(content):
        updated = pattern.sub(section, content, count=1)
    else:
        updated = content.rstrip() + "\n\n" + section + "\n"
    README_PATH.write_text(updated, encoding="utf-8")


def main() -> None:
    section = build_section()
    update_readme(section)


if __name__ == "__main__":
    main()
