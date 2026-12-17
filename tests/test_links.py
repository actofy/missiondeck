import pytest

from cc import links


def test_https_ref_accepts_plain_links_and_returns_them():
    for u in ("https://github.com/o/r/pull/7", "https://example.com/report", "https://example.com/a/b-c"):
        assert links.https_ref(u) == u


@pytest.mark.parametrize("bad", ["http://example.com/x", "https://example.com", "https://example.com/", "https://u:p@example.com/x", "https://example.com/a b",
                                 "https://example.com/a\\b", "https://example.com/x?y=1", "https://example.com/x#f", "ftp://example.com/x", "", "https:///x",
                                 "https://example.com/\x01", None, 5])
def test_https_ref_refuses(bad):
    with pytest.raises(ValueError):
        links.https_ref(bad)


def test_https_ref_length_query_and_secrets(monkeypatch):
    assert links.https_ref("https://example.com/x?y=1#f", allow_query=True)
    with pytest.raises(ValueError):
        links.https_ref("https://example.com/" + "a" * 600, 500)
    assert links.https_ref("https://example.com/" + "a" * 600, 2048)
    with pytest.raises(ValueError) as e:
        links.https_ref("https://example.com/x?token=1", max_len=10)
    assert "HTTPS" in str(e.value)
    monkeypatch.setattr(links.config, "redact", lambda t: t.replace("hunter2hunter2", "[REDACTED]"))
    with pytest.raises(ValueError):
        links.https_ref("https://example.com/hunter2hunter2")
    assert links.https_ref("https://example.com/hunter2hunter2", check_secrets=False)


def test_parse_pr_and_canonical():
    base = "https://github.com/o/r.x/pull/12"
    for u in (base, base + "/", base + "/files", base + "/commits", base + "#issuecomment-1", base + "?a=b", base + "/files#diff-1"):
        assert links.parse_pr(u) == ("o", "r.x", 12) and links.canonical_pr(u) == base
    for u in ("https://github.com/o/r/pulls/12", "https://github.com/o/r/pull/x", "http://github.com/o/r/pull/1", "https://evil.example/o/r/pull/1",
              "https://github.com/o/r/pull/1/other", "https://github.com/o/pull/1", "", None):
        assert links.parse_pr(u) is None and links.canonical_pr(u) is None
    assert links.PR_URL.match(base)


def test_github_repo_of():
    for u in ("git@github.com:o/r.git", "https://github.com/o/r.git", "https://github.com/o/r", "https://github.com/o/r/"):
        assert links.github_repo_of(u) == ("o", "r")
    assert links.github_repo_of("https://github.com/o/my.repo.git") == ("o", "my.repo")
    for u in ("git@gitlab.com:o/r.git", "https://example.com/o/r", "", None, "/Users/x/repo"):
        assert links.github_repo_of(u) is None
