import copy
import zipfile

from grinder.config import DEFAULTS
from grinder.portable import SingleInstance, data_dir, make_backup, restore_backup


def test_backup_and_restore_roundtrip(tmp_path):
    src, dst = tmp_path / "pc", tmp_path / "vm"
    src.mkdir()
    dst.mkdir()
    cfg = copy.deepcopy(DEFAULTS)
    (src / "config.yaml").write_text("live: true\n", encoding="utf-8")
    (src / ".env").write_text("TG_API_ID=1\nTG_API_HASH=x\n", encoding="utf-8")
    (src / "grinder.session").write_bytes(b"SQLITE")
    (src / "state.json").write_text("{}", encoding="utf-8")
    (src / "grinder.log").write_text("не потрапляє в бекап", encoding="utf-8")
    zpath = make_backup(src, cfg)
    assert sorted(zipfile.ZipFile(zpath).namelist()) == [".env", "config.yaml", "grinder.session", "state.json"]

    (dst / "config.yaml").write_text("old", encoding="utf-8")
    lines = restore_backup(dst, zpath)
    assert (dst / "grinder.session").read_bytes() == b"SQLITE"
    assert (dst / "config.yaml").read_text(encoding="utf-8") == "live: true\n"
    assert (dst / "config.yaml.bak").read_text(encoding="utf-8") == "old"
    assert any("Відновлено" in l for l in lines)


def test_restore_ignores_paths_and_foreign_files(tmp_path):
    z = tmp_path / "evil.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("../../outside.json", "{}")
        f.writestr("script.py", "print(1)")
    target = tmp_path / "data"
    target.mkdir()
    restore_backup(target, z)
    assert not (tmp_path / "outside.json").exists() and (target / "outside.json").exists()
    assert not (target / "script.py").exists()


def test_single_instance(tmp_path):
    a, b = SingleInstance(tmp_path / "grinder.lock"), SingleInstance(tmp_path / "grinder.lock")
    assert a.acquire()
    assert not b.acquire()
    a.release()
    assert b.acquire()
    b.release()


def test_data_dir_from_env(tmp_path, monkeypatch):
    monkeypatch.setenv("GRINDER_DATA", str(tmp_path / "d"))
    assert data_dir(None) == (tmp_path / "d").resolve() and (tmp_path / "d").is_dir()
    assert data_dir(str(tmp_path / "x")) == (tmp_path / "x").resolve()
