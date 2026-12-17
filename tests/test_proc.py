import sys

import pytest

from cc import proc

PY = sys.executable


def test_run_returns_the_finished_process_in_text_mode(tmp_path):
    r = proc.run([PY, "-c", "import os,sys;print(os.getcwd());print('e',file=sys.stderr)"], tmp_path)
    assert r.returncode == 0 and r.stdout.strip() == str(tmp_path.resolve()) and r.stderr.strip() == "e"


def test_input_and_env():
    assert proc.run([PY, "-c", "import sys;print(sys.stdin.read().upper())"], input="abc").stdout.strip() == "ABC"
    assert proc.run([PY, "-c", "import os;print(os.environ['XX'])"], env={"XX": "1"}).stdout.strip() == "1"


def test_failure_raises_a_redacted_runtime_error_with_the_exit_code():
    with pytest.raises(RuntimeError) as e:
        proc.run([PY, "-c", "import sys;print('boom sk-ant-abcdefghij12345',file=sys.stderr);sys.exit(3)"])
    msg = str(e.value)
    assert "exit 3" in msg and "boom" in msg and "sk-ant" not in msg


def test_check_false_returns_the_failure():
    assert proc.run([PY, "-c", "import sys;sys.exit(2)"], check=False).returncode == 2


def test_urls_hidden_only_when_asked():
    code = "import sys;print('see https://exam'+'ple.com/secret?x=1',file=sys.stderr);sys.exit(1)"
    with pytest.raises(RuntimeError) as e:
        proc.run([PY, "-c", code])
    assert "example.com" in str(e.value)
    with pytest.raises(RuntimeError) as e:
        proc.run([PY, "-c", code], hide_urls=True)
    assert "example.com" not in str(e.value) and "<url>" in str(e.value)


def test_timeout_kills_and_raises_even_without_check():
    with pytest.raises(RuntimeError, match="timed out after 0.5 s"):
        proc.run([PY, "-c", "import time;time.sleep(30)"], timeout=0.5, check=False)
