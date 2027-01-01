"""
GitHub Repository Sync Helper (v1.8 — Point 9)
Manual-first "Bank Locker" sync:
- Reads GITHUB_TOKEN from Streamlit Secrets or environment variable.
- Pushes approved data/ files (JSON, JSONL, SQLite DB) directly to GitHub via Contents API.
- Zero manual .zip downloading or re-uploading required once token is configured.
"""

from __future__ import annotations

import base64
import os
from datetime import datetime
from pathlib import Path
from typing import Any

import requests

DEFAULT_REPO = "khushshah178-dotcom/India-solar-terminal"
DEFAULT_BRANCH = "main"

ROOT = Path(__file__).resolve().parent
SYNCABLE_DATA_FILES = [
    "data/solar_memory.db",
    "data/thesis_memory.json",
    "data/capacity_gw.json",
    "data/capacity_history.jsonl",
    "data/policy_events.json",
    "data/pending_updates.json",
    "data/changelog.json",
    "data/research_claims.json",
    "data/forensics.json",
    "data/companies.json",
    "data/demand_supply_bridge.json",
    "data/input_prices.csv",
    "data/price_benchmarks.json",
    "data/ar_extraction_rules.md",
    "data/concall_extraction_rules.md",
    "data/reg33_extraction_rules.md",
    "data/ir_pres_extraction_rules.md",
]


def get_github_token() -> str:
    tok = os.environ.get("GITHUB_TOKEN", "").strip()
    if tok:
        return tok
    try:
        import streamlit as st
        tok = str(st.secrets.get("GITHUB_TOKEN", "")).strip()
        if tok:
            return tok
    except Exception:
        pass
    return ""


def get_github_repo() -> str:
    repo = os.environ.get("GITHUB_REPO", "").strip()
    if repo:
        return repo
    try:
        import streamlit as st
        repo = str(st.secrets.get("GITHUB_REPO", "")).strip()
        if repo:
            return repo
    except Exception:
        pass
    return DEFAULT_REPO


def is_github_sync_configured() -> bool:
    return bool(get_github_token())


def _headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }


def _get_file_sha(repo: str, path: str, branch: str, token: str) -> str | None:
    url = f"https://api.github.com/repos/{repo}/contents/{path}"
    r = requests.get(url, headers=_headers(token), params={"ref": branch}, timeout=15)
    if r.status_code == 200:
        return r.json().get("sha")
    return None


def sync_data_files_to_github(
    files: list[str] | None = None,
    commit_message: str | None = None,
    repo: str | None = None,
    branch: str = DEFAULT_BRANCH,
) -> dict[str, Any]:
    """
    Uploads specified data/ files to GitHub via Contents API.
    Returns dict: {ok, synced, skipped, failed, message}.
    """
    token = get_github_token()
    if not token:
        return {
            "ok": False,
            "synced": [],
            "skipped": [],
            "failed": ["Missing GITHUB_TOKEN in Streamlit Secrets or environment."],
            "message": "GITHUB_TOKEN not configured. Add it in Streamlit Cloud → App Settings → Secrets to enable 1-click GitHub Sync.",
        }

    target_repo = repo or get_github_repo()
    target_files = files or SYNCABLE_DATA_FILES
    ts = datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")
    msg_prefix = commit_message or f"Solar Terminal v1.9.2 data sync ({ts})"

    synced: list[str] = []
    skipped: list[str] = []
    failed: list[str] = []

    for rel_path in target_files:
        fp = ROOT / rel_path
        if not fp.exists():
            skipped.append(rel_path)
            continue
        raw = fp.read_bytes()
        b64 = base64.b64encode(raw).decode("ascii")
        url = f"https://api.github.com/repos/{target_repo}/contents/{rel_path}"
        try:
            sha = _get_file_sha(target_repo, rel_path, branch, token)
            payload: dict[str, Any] = {
                "message": f"{msg_prefix}: {rel_path}",
                "content": b64,
                "branch": branch,
            }
            if sha:
                payload["sha"] = sha
            r = requests.put(url, headers=_headers(token), json=payload, timeout=30)
            if r.status_code in (200, 201):
                synced.append(rel_path)
            else:
                failed.append(f"{rel_path} (HTTP {r.status_code}: {r.text[:120]})")
        except Exception as exc:
            failed.append(f"{rel_path} ({type(exc).__name__})")

    ok = len(synced) > 0 and len(failed) == 0
    summary = f"Synced {len(synced)} file(s) to {target_repo} ({branch})."
    if failed:
        summary += f" Failed: {len(failed)}."
    return {"ok": ok, "synced": synced, "skipped": skipped, "failed": failed, "message": summary}
