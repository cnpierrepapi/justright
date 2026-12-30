"""It must run from a folder, an install, or one copied file, on a machine that has never seen it."""
import os, pathlib, shutil, subprocess, sys, zipapp
import pytest

ROOT = pathlib.Path(__file__).parents[1]


@pytest.fixture(scope="module")
def one_file(tmp_path_factory):
    t = tmp_path_factory.mktemp("new machine")                       # a space in the path, as real folders have
    shutil.copytree(ROOT / "justright", t / "src/justright", ignore=shutil.ignore_patterns("__pycache__"))
    zipapp.create_archive(t / "src", t / "justright.pyz", main="justright.__main__:start", compressed=True)
    shutil.rmtree(t / "src")
    return t / "justright.pyz"


def go(f, *args, **k):
    env = {k_: v for k_, v in os.environ.items() if k_ != "PYTHONPATH"} | {"HOME": str(f.parent), "USERPROFILE": str(f.parent), "PYTHONIOENCODING": "cp1252"}
    return subprocess.run([sys.executable, "-I", str(f), *args], capture_output=True, text=True, encoding="utf-8", timeout=40, env=env, cwd=f.parent, **k)


def test_one_file_speaks_to_agents(one_file):
    r = go(one_file, "serve", "--lazy", input='{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n')
    assert r.returncode == 0 and '"name":"swap"' in r.stdout and not r.stderr


def test_help_and_connect(one_file):
    assert "check" in go(one_file, "help").stdout
    c = go(one_file, "connect").stdout
    assert "claude mcp add justright -- " in c and "justright.pyz" in c and "PYTHONPATH" not in c


def test_nothing_from_this_machine_in_the_source():
    me = pathlib.Path.home()
    for p in [*(ROOT / "justright").glob("*.py"), *(ROOT / "justright/data").glob("*.json"), ROOT / "pyproject.toml"]:
        s = p.read_text(encoding="utf-8")
        assert str(me) not in s and me.as_posix() not in s, p


def test_mix_says_what_to_install(monkeypatch):
    from justright.answers import Ask
    from test_answers import market
    from justright.answers import Answers
    monkeypatch.setitem(sys.modules, "numpy", None)
    with pytest.raises(Ask, match="pip install numpy"):
        Answers(market()).mix(["BTC", "ETH"])
