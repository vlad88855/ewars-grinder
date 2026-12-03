"""Перенесення між пристроями та запуск на сервері.

* Усі «ваші» файли (config.yaml, .env, сесія Telegram, state.json, лог) лежать у папці даних:
  --data / змінна GRINDER_DATA / поточна папка. Код і дані можна оновлювати окремо.
* --backup пакує дані в один zip; --restore розпаковує його на новому пристрої.
* SingleInstance не дає запустити два гріндери в одній папці (вони б заважали один одному).
"""
from __future__ import annotations

import os
import shutil
import zipfile
from datetime import datetime
from pathlib import Path


def data_dir(arg: str | None) -> Path:
    path = Path(arg or os.environ.get("GRINDER_DATA") or ".").expanduser().resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def resolve(base: Path, name: str) -> Path:
    p = Path(name).expanduser()
    return p if p.is_absolute() else base / p


def data_files(base: Path, cfg: dict, config_name: str = "config.yaml") -> list[Path]:
    session = resolve(base, cfg["session_name"])
    return [
        resolve(base, config_name),
        base / ".env",
        session.with_name(session.name + ".session"),
        resolve(base, cfg["state_file"]),
    ]


def make_backup(base: Path, cfg: dict, config_name: str = "config.yaml") -> Path:
    out = base / f"grinder-backup-{datetime.now():%Y%m%d-%H%M}.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in data_files(base, cfg, config_name):
            if f.exists():
                z.write(f, f.name)
    return out


ALLOWED_SUFFIXES = (".yaml", ".yml", ".session", ".json", ".env")


def restore_backup(base: Path, archive: Path) -> list[str]:
    """Розпаковує бекап у папку даних. Наявні файли перейменовує на *.bak."""
    lines = []
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            name = Path(info.filename).name          # жодних підпапок і ../
            if not name or info.is_dir() or not (name == ".env" or name.endswith(ALLOWED_SUFFIXES)):
                lines.append(f"  пропускаю {info.filename}")
                continue
            target = base / name
            if target.exists():
                shutil.copy2(target, target.with_name(target.name + ".bak"))
            with z.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
            if os.name != "nt" and (name == ".env" or name.endswith(".session")):
                os.chmod(target, 0o600)          # ключі та сесія — лише для власника
            lines.append(f"  ✅ {name}")
    lines.append(f"Відновлено в {base}")
    return lines


class SingleInstance:
    """Блокування файлу; знімається автоматично, навіть якщо процес аварійно завершився."""

    def __init__(self, path: Path):
        self.path = path
        self.f = None

    def acquire(self) -> bool:
        self.f = open(self.path, "a+")
        try:
            if os.name == "nt":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            self.f.close()
            self.f = None
            return False

    def release(self) -> None:
        if self.f is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.f.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        self.f.close()
        self.f = None
