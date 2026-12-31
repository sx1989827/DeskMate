"""The candidate profile typed on the web page: resume, JD and the repositories to talk about."""
import json
from pathlib import Path
from typing import TypedDict

from agent.repos import RepoError, parse_repo

MAX_TEXT = 50_000
MAX_REPOS = 10


class ProfileRepo(TypedDict):
    url: str
    name: str
    enabled: bool


class Profile(TypedDict):
    resume: str
    jd: str
    repos: list[ProfileRepo]


def empty_profile() -> Profile:
    return {"resume": "", "jd": "", "repos": []}


def clean_profile(data: object) -> Profile:
    """Validate what the page sent. Raises ValueError with a message the page can show."""
    if not isinstance(data, dict):
        raise ValueError("invalid profile")
    resume = str(data.get("resume", "") or "")
    jd = str(data.get("jd", "") or "")
    if len(resume) > MAX_TEXT or len(jd) > MAX_TEXT:
        raise ValueError(f"resume and JD must each be under {MAX_TEXT} characters")
    raw_repos = data.get("repos", []) or []
    if not isinstance(raw_repos, list) or len(raw_repos) > MAX_REPOS:
        raise ValueError(f"at most {MAX_REPOS} repositories")
    repos: list[ProfileRepo] = []
    seen: set[str] = set()
    for r in raw_repos:
        if not isinstance(r, dict) or not str(r.get("url", "")).strip():
            continue
        try:
            ref = parse_repo(str(r.get("url", "")), str(r.get("name", "")))
        except RepoError as e:
            raise ValueError(str(e))
        if ref.key in seen:
            continue
        seen.add(ref.key)
        repos.append({"url": ref.url, "name": ref.name[:80], "enabled": bool(r.get("enabled", True))})
    return {"resume": resume, "jd": jd, "repos": repos}


class ProfileStore:
    def __init__(self, path: Path):
        self._path = path

    def load(self) -> Profile:
        try:
            return clean_profile(json.loads(self._path.read_text(encoding="utf-8")))
        except (OSError, ValueError, json.JSONDecodeError):
            return empty_profile()

    def save(self, data: object) -> Profile:
        profile = clean_profile(data)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self._path)
        return profile
