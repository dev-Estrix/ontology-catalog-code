"""Install whole files. The write job commits the resulting tree as a unit."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .evidence import packed, require


def replace(path: Path, content: bytes):
    directory = path.parent
    require(not directory.is_symlink() and not path.is_symlink())
    directory.mkdir(parents=True, exist_ok=True)
    temp = NamedTemporaryFile(dir=directory, delete=False)
    try:
        with temp:
            temp.write(content)
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def save(path, value):
    replace(path, packed(value) + b"\n")


def comment(path, message):
    if path:
        replace(path, (message + "\n" if message else "").encode())
