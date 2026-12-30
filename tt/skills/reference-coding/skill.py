"""Seed skill: reference-coding.

Implements simplest-first as an executable skill: before writing code,
find how open-source projects solved the problem.

Reads `problem` (required), `language` and `max_repos` (optional) from ctx.
Searches GitHub, shallow-clones candidates, extracts README + structure,
and puts a comparison back into ctx for the panel.
"""

import json
import os
import shutil
import subprocess
import tempfile
import urllib.parse
import urllib.request


def _github_search(query, per_page=5):
    """Search GitHub repos via API. Returns list of {full_name, stars, description}."""
    url = ("https://api.github.com/search/repositories?q=%s&sort=stars&order=desc&per_page=%d"
           % (urllib.parse.quote(query), per_page))
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "muse-thinktank-skill",
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.load(r)
    except Exception as e:
        return []
    out = []
    for item in data.get("items", []):
        out.append({
            "repo": item["full_name"],
            "stars": item.get("stargazers_count", 0),
            "description": (item.get("description") or "")[:200],
            "license": (item.get("license") or {}).get("spdx_id", "unknown"),
        })
    return out


def _shallow_clone(full_name, dest):
    """Clone --depth 1. Returns True on success."""
    r = subprocess.run(
        ["git", "clone", "--depth", "1",
         "https://github.com/%s.git" % full_name, dest],
        capture_output=True, text=True, timeout=120,
    )
    return r.returncode == 0


def _summarize_repo(path):
    """Extract README head + top-level structure. Returns dict."""
    summary = {"readme_head": "", "top_level": [], "has_docs": False}
    try:
        summary["top_level"] = sorted(
            f for f in os.listdir(path) if not f.startswith(".git"))[:20]
    except OSError:
        pass
    for name in ("README.md", "README.rst", "README.txt", "readme.md"):
        p = os.path.join(path, name)
        if os.path.exists(p):
            try:
                with open(p, encoding="utf-8", errors="replace") as f:
                    summary["readme_head"] = f.read(2000)
                break
            except OSError:
                pass
    summary["has_docs"] = os.path.isdir(os.path.join(path, "docs"))
    return summary


def run(ctx):
    problem = ctx.get("problem")
    if not problem:
        raise ValueError("reference-coding: ctx missing 'problem'")
    language = ctx.get("language", "")
    max_repos = int(ctx.get("max_repos", 3) or 3)
    max_repos = max(1, min(max_repos, 5))

    query = problem
    if language:
        query += " language:%s" % language
    candidates = _github_search(query, per_page=max_repos + 2)

    references = []
    tmpdir = tempfile.mkdtemp(prefix="ref-coding-")
    try:
        for cand in candidates[:max_repos]:
            dest = os.path.join(tmpdir, cand["repo"].replace("/", "_"))
            ok = _shallow_clone(cand["repo"], dest)
            info = {
                "repo": cand["repo"],
                "stars": cand["stars"],
                "license": cand["license"],
                "description": cand["description"],
                "cloned": ok,
            }
            if ok:
                summary = _summarize_repo(dest)
                info["readme_head"] = summary["readme_head"][:1500]
                info["top_level"] = summary["top_level"]
                info["has_docs"] = summary["has_docs"]
                # Panel reads the README head to judge approach; keep it short
                info["approach"] = (
                    "See readme_head excerpt; panel to assess fit for: %s" % problem)
            else:
                info["approach"] = "clone failed; use description only"
            references.append(info)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    out = {
        "problem": problem,
        "references": references,
        "recommendation": (
            "Panel: compare approaches above against the problem. "
            "If one fits, recommend adapting it (note license). "
            "If none fit, say so explicitly before proposing new code."),
    }
    ctx.put("reference-coding", out)
    return out
