"""Link checks and GitHub URL parsing in one place. Pure functions."""
import re
from urllib.parse import urlsplit

from cc import config

PR_URL = re.compile(r"^https://github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)(?:/(?:files|commits)?)?(?:[?#].*)?$")
_REMOTE = re.compile(r"^(?:git@github\.com:|https://github\.com/)([\w.-]+)/([\w.-]+?)(?:\.git)?/?$")


def https_ref(url: str, max_len: int = 2048, allow_query: bool = False, *, check_secrets: bool = True) -> str:
    """`url` unchanged when it is an HTTPS link with a host and a path, no credentials, no spaces, control characters or backslashes, at most
    `max_len` characters, and (unless `allow_query`) no query and no fragment. `check_secrets` also refuses a link that contains something
    `config.redact` would hide. Raises ValueError in plain words."""
    try:
        u = urlsplit(url)
        ok = (isinstance(url, str) and u.scheme == "https" and bool(u.hostname) and not u.username and not u.password
              and bool(u.path.strip("/")) and len(url) <= max_len
              and (allow_query or not (u.query or u.fragment))
              and not any(c.isspace() or ord(c) < 32 or c == chr(92) for c in url)
              and (not check_secrets or config.redact(url) == url))
    except (TypeError, ValueError, AttributeError):
        ok = False
    if not ok:
        raise ValueError("Use an HTTPS link without credentials" + ("" if allow_query else ", a query or a fragment") + f", up to {max_len} characters.")
    return url


def parse_pr(url: str | None) -> tuple[str, str, int] | None:
    """(owner, repo, number) of a GitHub pull request link (a trailing /files, /commits, #... or ?... is fine); None for anything else."""
    m = PR_URL.match((url or "").strip())
    return (m[1], m[2], int(m[3])) if m else None


def canonical_pr(url: str | None) -> str | None:
    """https://github.com/<owner>/<repo>/pull/<number>, or None when `url` is not a pull request link."""
    p = parse_pr(url)
    return f"https://github.com/{p[0]}/{p[1]}/pull/{p[2]}" if p else None


def github_repo_of(remote_url: str | None) -> tuple[str, str] | None:
    """(owner, repo) of a git remote (`git@github.com:o/r.git` or `https://github.com/o/r(.git)`); None for anything else."""
    m = _REMOTE.match((remote_url or "").strip())
    return (m[1], m[2]) if m else None
