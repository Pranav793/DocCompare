"""Clone or update a remote documentation repository for local use.

Supports GitHub URLs (HTTPS and SSH). Repos are shallow-cloned into
.doccompare/repos/<owner>-<repo>/ and updated with git pull on subsequent runs.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from git import Repo, GitCommandError

logger = logging.getLogger(__name__)

_GIT_URL_PATTERN = re.compile(
    r"(?:https?://(?:www\.)?github\.com/|git@github\.com:)"
    r"(?P<owner>[^/]+)/(?P<repo>[^/.]+?)(?:\.git)?/?$"
)


def is_git_url(value: str) -> bool:
    return bool(_GIT_URL_PATTERN.match(value.strip()))


def _normalize_https_url(url: str) -> str:
    """Ensure the URL ends with .git for cloning."""
    url = url.strip().rstrip("/")
    if not url.endswith(".git"):
        url += ".git"
    return url


def _cache_dir_for_url(url: str, base: Path) -> Path:
    m = _GIT_URL_PATTERN.match(url.strip().rstrip("/"))
    if not m:
        raise ValueError(f"Cannot parse git URL: {url}")
    owner = m.group("owner").lower()
    repo = m.group("repo").lower()
    return base / f"{owner}-{repo}"


def fetch_doc_repo(
    url: str,
    branch: str = "",
    cache_root: Path | None = None,
) -> Path:
    """Clone or update a remote docs repo and return the local path.

    *cache_root* defaults to .doccompare/repos/ under the current working
    directory. A shallow clone (depth=1) is used to keep it fast and small.
    """
    if cache_root is None:
        cache_root = Path.cwd() / ".doccompare" / "repos"

    cache_root.mkdir(parents=True, exist_ok=True)
    local_path = _cache_dir_for_url(url, cache_root)
    clone_url = _normalize_https_url(url)

    if local_path.exists() and (local_path / ".git").is_dir():
        logger.info("Updating cached doc repo at %s", local_path)
        repo = Repo(local_path)
        try:
            if branch and repo.active_branch.name != branch:
                repo.git.fetch("origin", branch, depth=1)
                repo.git.checkout(branch)
            repo.git.pull("--ff-only")
        except GitCommandError as exc:
            logger.warning("git pull failed, re-cloning: %s", exc)
            import shutil
            shutil.rmtree(local_path)
            return _do_clone(clone_url, branch, local_path)
    else:
        return _do_clone(clone_url, branch, local_path)

    return local_path


def _do_clone(clone_url: str, branch: str, local_path: Path) -> Path:
    logger.info("Cloning %s → %s", clone_url, local_path)
    kwargs: dict = {"depth": 1}
    if branch:
        kwargs["branch"] = branch
    Repo.clone_from(clone_url, str(local_path), **kwargs)
    return local_path
