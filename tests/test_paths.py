import importlib, os, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MON = ROOT / "monitor"

def load_slate(home=None):
    # import from worktree monitor dir
    env_backup = os.environ.get("SLATE_HOME")
    if home is None:
        os.environ.pop("SLATE_HOME", None)
    else:
        os.environ["SLATE_HOME"] = str(home)
    try:
        # clear cached module so CONF recomputes
        for k in list(sys.modules):
            if k == "slate" or k.startswith("slate_") or k == "monitor.slate":
                # don't drop slate_settings/provider/catalog/hf if needed? easier to drop all slate* in sys.modules that came from our monitor
                pass
        # targeted reload
        sys.path.insert(0, str(MON))
        try:
            for k in list(sys.modules):
                if k == "slate" or k == "slate_settings":
                    del sys.modules[k]
            import slate
            importlib.reload(slate)
            return slate
        finally:
            if str(MON) in sys.path:
                sys.path.remove(str(MON))
    finally:
        if env_backup is None:
            os.environ.pop("SLATE_HOME", None)
        else:
            os.environ["SLATE_HOME"] = env_backup

def test_paths():
    tmp = ROOT / "tests" / ".tmp_paths"
    # no real dir needed, just path logic
    sl = load_slate(tmp)
    conf = sl.CONF
    assert conf["start_bat"] == os.path.join(str(tmp), "start-engine.bat"), conf["start_bat"]
    assert conf["api_key_file"] == os.path.join(str(tmp), "api.key"), conf["api_key_file"]
    assert conf["models_dir"] == os.path.join(str(tmp), "models"), conf["models_dir"]
    assert conf["log_file"] == os.path.join(str(tmp), "logs", "server.log"), conf["log_file"]
    assert conf["engine_exe"] == os.path.join(str(tmp), "bin", "llama-server.exe"), conf["engine_exe"]
    # HOME exposed
    assert str(sl.HOME) == str(tmp), sl.HOME

    # default: parent of monitor
    sl2 = load_slate(None)
    expected = os.path.dirname(str(MON))
    assert os.path.normcase(str(sl2.HOME)) == os.path.normcase(expected), (sl2.HOME, expected)
    assert os.path.normcase(sl2.CONF["start_bat"]) == os.path.normcase(os.path.join(expected, "start-engine.bat"))
    print("paths ok")

if __name__ == "__main__":
    test_paths()
