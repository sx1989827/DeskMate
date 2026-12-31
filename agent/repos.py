"""Check out candidate repositories and cache what the agent learned from them.

A repository is read by the agent only when its latest commit has no cached brief yet.
The cache key is (owner, repo, commit, BRIEF_VERSION), so a new push or a changed
brief prompt makes the agent read it again; everything else is served from disk.
"""
import asyncio
import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from agent.config import (BRIEF_DIR, BRIEF_VERSION, GIT_CLONE_TIMEOUT, GIT_LS_REMOTE_TIMEOUT, MAX_REPO_MB,
                          REPOS_DIR)

# Only public GitHub repositories over HTTPS. Anything else (file://, ssh, other hosts,
# internal addresses) is rejected before git ever sees it.
GITHUB_URL = re.compile(r"^https://github\.com/([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100}?)(?:\.git)?/?$")


class RepoError(Exception):
    pass


@dataclass
class RepoRef:
    url: str
    name: str
    owner: str
    repo: str

    @property
    def key(self) -> str:
        return f"{self.owner}__{self.repo}"

    @property
    def path(self) -> Path:
        return REPOS_DIR / self.key


def parse_repo(url: str, name: str = "") -> RepoRef:
    url = (url or "").strip()
    m = GITHUB_URL.match(url)
    if not m:
        raise RepoError(f"not a GitHub repository URL: {url!r}")
    owner, repo = m.group(1), m.group(2)
    if repo in (".", ".."):
        raise RepoError(f"not a GitHub repository URL: {url!r}")
    clean_url = f"https://github.com/{owner}/{repo}"
    return RepoRef(url=clean_url, name=(name or "").strip() or repo, owner=owner, repo=repo)


def _git_env() -> dict[str, str]:
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"   # never block waiting for a username/password
    env["GIT_ASKPASS"] = "true"
    return env


async def _git(*args: str, timeout: int, cwd: Path | None = None) -> str:
    proc = await asyncio.create_subprocess_exec(
        "git", *args, cwd=cwd, env=_git_env(),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise RepoError(f"git {args[0]} timed out after {timeout}s")
    if proc.returncode != 0:
        raise RepoError(f"git {args[0]} failed: {err.decode(errors='replace').strip()[:300]}")
    return out.decode(errors="replace")


async def remote_head(ref: RepoRef) -> str:
    """The commit the default branch points to, without downloading the repository."""
    try:
        out = await _git("ls-remote", ref.url, "HEAD", timeout=GIT_LS_REMOTE_TIMEOUT)
    except RepoError as e:
        if "timed out" in str(e):
            raise
        raise RepoError("repository not found or not public") from e
    sha = out.split()[0] if out.split() else ""
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise RepoError("could not read the latest commit (is the repository public?)")
    return sha


def _sha_marker(ref: RepoRef) -> Path:
    return REPOS_DIR / f".{ref.key}.sha"


def _dir_size_mb(path: Path) -> float:
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total / (1024 * 1024)


def _remove_links(path: Path) -> None:
    # A repository can contain symlinks pointing outside itself (for example to /etc or the
    # server's .env). Clone with core.symlinks=false and delete anything that is still a link,
    # so the filesystem tools can never follow one out of the checkout.
    for root, dirs, files in os.walk(path):
        for n in dirs + files:
            p = os.path.join(root, n)
            if os.path.islink(p):
                os.unlink(p)


async def checkout(ref: RepoRef, sha: str) -> str:
    """Make ref.path hold the latest commit, read-only content, no .git. Returns the commit."""
    marker = _sha_marker(ref)
    if ref.path.is_dir() and marker.is_file() and marker.read_text().strip() == sha:
        return sha
    REPOS_DIR.mkdir(parents=True, exist_ok=True)
    tmp = REPOS_DIR / f".{ref.key}.tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        await _git("-c", "core.symlinks=false", "clone", "--depth", "1", "--single-branch", "--no-tags",
                   ref.url, str(tmp), timeout=GIT_CLONE_TIMEOUT)
        actual = (await _git("rev-parse", "HEAD", cwd=tmp, timeout=30)).strip()
        shutil.rmtree(tmp / ".git", ignore_errors=True)
        _remove_links(tmp)
        size = _dir_size_mb(tmp)
        if size > MAX_REPO_MB:
            raise RepoError(f"repository is too large ({size:.0f} MB, limit {MAX_REPO_MB} MB)")
        shutil.rmtree(ref.path, ignore_errors=True)
        tmp.rename(ref.path)
        marker.write_text(actual)
        return actual
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _brief_file(ref: RepoRef, sha: str) -> Path:
    return BRIEF_DIR / f"{ref.key}@{sha}__v{BRIEF_VERSION}.json"


def load_brief(ref: RepoRef, sha: str) -> dict | None:
    f = _brief_file(ref, sha)
    if not f.is_file():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def save_brief(ref: RepoRef, sha: str, brief: dict) -> None:
    BRIEF_DIR.mkdir(parents=True, exist_ok=True)
    f = _brief_file(ref, sha)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(brief, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(f)
