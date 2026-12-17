import shutil
from pathlib import Path

import pytest

from cc import config, db, jobs, llm

SECRET = "sk-ant-test-0123456789abcdef"


@pytest.fixture(autouse=True)
def _sandbox_reads_the_test_interpreter(monkeypatch):
    """Fake claude scripts and check scripts start with the venv python, which lives under ~/Documents (hidden from sandboxed reads in production)."""
    import sys
    from cc import sandbox
    monkeypatch.setattr(sandbox, "EXTRA_READ_OK", [sys.prefix, sys.base_prefix])


@pytest.fixture(autouse=True)
def _own_database(tmp_path, monkeypatch):
    """Every test's database is its own, even one that never opens it: workspace settings are read from the database (config.apps()),
    so a test must never see the live one's."""
    monkeypatch.setitem(config.cfg(), "db_path", str(tmp_path / "cc.sqlite"))


@pytest.fixture
def conn(tmp_path, monkeypatch):
    env = tmp_path / "env"
    env.write_text(f"ANTHROPIC_API_KEY={SECRET}\n")
    cfg = config.cfg()
    monkeypatch.setitem(cfg, "db_path", str(tmp_path / "cc.sqlite"))
    monkeypatch.setitem(cfg, "env_file", str(env))
    monkeypatch.setitem(cfg, "caps_monthly_usd", {"anthropic": 60, "veo": 50, "cartesia": 50, "elevenlabs": 50, "apify": 50, "gemini": 50, "heygen": 50, "arcads": 50, "creatify": 50})
    monkeypatch.setitem(cfg, "examples_dir", str(tmp_path / "examples"))  # tests never write into the real examples
    c = db.connect()
    db.init_db(c)
    yield c
    c.close()


def _langfuse_down():
    raise RuntimeError("Langfuse is stubbed in tests")


@pytest.fixture(autouse=True)
def no_langfuse(monkeypatch, tmp_path):
    """No test can reach Langfuse or the real prompt store: prompt lookups fall to the draft files, traces and scores are not sent.
    A test that needs a Langfuse reply patches `llm._lf` itself."""
    monkeypatch.setattr(llm, "_lf", _langfuse_down)
    monkeypatch.setattr(llm, "trace_generation", lambda *a, **k: None)
    monkeypatch.setattr(llm, "store_path", lambda name: tmp_path / "no-prompt-store" / name)


@pytest.fixture(autouse=True)
def clean_handlers():
    reg = jobs._HANDLERS
    before = dict(reg)
    yield
    reg.clear()
    reg.update(before)


@pytest.fixture(autouse=True)
def github_says_merged(monkeypatch):
    """No test asks GitHub. A pull request is merged, with no merge time, unless a test patches `measure.gh_pr` itself."""
    from cc import measure
    monkeypatch.setattr(measure, "gh_pr", lambda url: {"state": "MERGED", "merged_at": None})


@pytest.fixture(autouse=True)
def machine_is_ready(monkeypatch):
    """Preflight asks what is installed and saved on this Mac; a test must not depend on that. Everything is there, Ollama is not running,
    and OpenAI can answer with every model a card's steps name. A test that needs something missing patches `connections._which`, `_has_key`, `ollama_tags`
    or `openai_api.can_call` itself."""
    from cc import connections, openai_api
    monkeypatch.setattr(openai_api, "can_call", lambda conn, kind, model, client=None: None)
    monkeypatch.setattr(connections, "_which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(connections, "_has_key", lambda name: True)
    monkeypatch.setattr(connections, "ollama_tags", lambda: None)
    monkeypatch.setattr(connections, "gh_signed_in", lambda: True)


@pytest.fixture(autouse=True)
def no_openai_network(monkeypatch):
    """The OpenAI model list is a network call; a test never makes it. A test that needs a list patches `openai_api.allowed_models` itself."""
    from cc import openai_api
    monkeypatch.setattr(openai_api, "allowed_models", lambda client=None, refresh=False: [])
    openai_api.forget()


@pytest.fixture(autouse=True)
def no_key_dirs(monkeypatch, tmp_path):
    """No test looks for key files in the owner's key folders. A test that needs one sets its own `stores.key_dirs`."""
    cfg = config.cfg()
    monkeypatch.setitem(cfg, "stores", {**(cfg.get("stores") or {}), "key_dirs": [], "rank_pause_s": 0, "asc_pause_s": 0})


REAL_ROOT = Path(config.ROOT)
_COPIED = ("apps", "prompts-draft")            # small and sometimes written to: each test gets its own copy
_FILES = ("config.yaml", "sources.yaml")
_NEVER = {"data", ".env", ".venv", ".git", "node_modules", ".pytest_cache", ".ruff_cache", "__pycache__", "worktrees",
          "config.local.yaml"}  # machine-local paths; tests use the scrubbed config.yaml only


@pytest.fixture(autouse=True)
def isolated_root(tmp_path, monkeypatch):
    """A test never writes the live `data/` folder, the live database, the real `.env`, `apps/` or the backup folders. `config.ROOT` becomes a temp
    folder that holds copies of apps/ and the config files, links to the code and docs, and its own empty `data/`. The relative `db_path` (data/cc.sqlite) and
    `env_file` (.env, absent there) therefore point into it. A test that needs other paths patches them itself, after this runs."""
    root = tmp_path / "root"
    root.mkdir()
    for entry in REAL_ROOT.iterdir():
        if entry.name in _NEVER:
            continue
        if entry.name in _COPIED and entry.is_dir():
            shutil.copytree(entry, root / entry.name, ignore=shutil.ignore_patterns("__pycache__"))
        elif entry.name in _FILES:
            shutil.copy2(entry, root / entry.name)
        else:
            (root / entry.name).symlink_to(entry)
    (root / "data").mkdir()
    monkeypatch.setattr(config, "ROOT", root)
    cfg = config.cfg()
    monkeypatch.setitem(cfg, "backup", {"dirs": [str(tmp_path / "backup-a"), str(tmp_path / "backup-b")], "keep": 14, "hour": 3})
    monkeypatch.setitem(cfg, "heartbeat_url", None)
    yield root


@pytest.fixture(autouse=True)
def _no_ocr_in_tests(monkeypatch):
    """The real tesseract is not run on test pictures; a test that checks the OCR path patches `pricewords.image_text` itself."""
    from cc import pricewords
    monkeypatch.setattr(pricewords, "image_text", lambda path, timeout=60: "")


@pytest.fixture(scope="session", autouse=True)
def _tests_stay_out_of_the_repo_data_folder():
    """REVIEW R13: nothing a test does may add a file under <repo>/data (the live data folder on the real machine). The database is not counted."""
    root = config.ROOT / "data"

    def listing():
        return {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file() and p.suffix not in (".sqlite", ".sqlite-wal", ".sqlite-shm")} if root.is_dir() else set()
    before = listing()
    yield
    added = listing() - before
    assert not added, f"tests wrote into the live data folder {root}: {sorted(added)[:5]}"
