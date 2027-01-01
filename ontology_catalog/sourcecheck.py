"""Read-only checks for common accidents in a source tree. No history is read."""

from pathlib import Path
import re


_SKIP = {".git", ".venv", "build", "__pycache__"}
_OUTPUT = {"site", "_site", "out", "dist", "generated"}
_CREDENTIALS = {
    ".env", ".netrc", ".npmrc", ".pypirc", ".git-credentials",
    "id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "credentials", "secrets",
}
_KEY_TYPES = (".key", ".pem", ".pfx", ".p12", ".jks", ".keystore")
_PATH = re.compile(
    rb"(?:^|[\s=\"'(:\x60]|file:/{0,2})"
    rb"(?:[~][\\/]|[A-Za-z]:[\\/](?:Users|a)[\\/]|"
    rb"[\\/](?:Users|home|root|__w|runner[/]_work|private[/]tmp|(?:private[/])?var[/]folders)[\\/])"
)
_SECRET = re.compile(
    rb"-----BEGIN (?:[A-Z0-9 ]{1,32} )?PRIVATE KEY-----"
    rb"|(?<![A-Za-z0-9])(?:gh[pousr]_|github_pat_|xox[baprs]-|sk-)[A-Za-z0-9_-]{20}"
    rb"|(?:AKIA|ASIA)[A-Z0-9]{16}"
    rb"|(?i:\bBearer[ \t]{1,8})[A-Za-z0-9._~+/-]{20}"
)


def _inspect(path: Path) -> None:
    name = path.name.lower()
    if name in _CREDENTIALS or name.startswith((".env.", "credentials.", "secrets.")) or name.endswith(_KEY_TYPES):
        raise ValueError
    # Look across read boundaries. Never include a match in diagnostics.
    tail = b""
    with path.open("rb") as source:
        while chunk := source.read(64 * 1024):
            sample = tail + chunk
            if _PATH.search(sample) or _SECRET.search(sample):
                raise ValueError
            tail = sample[-256:]


def check_tree(root: Path) -> int:
    """Count regular source files or stop without disclosing names or contents."""
    try:
        if root.is_symlink() or not root.is_dir():
            raise ValueError
        count = 0
        pending = [root]
        while pending:
            folder = pending.pop()
            for entry in folder.iterdir():
                if entry.is_symlink():
                    raise ValueError
                if entry.name == ".git":
                    continue
                if entry.is_dir():
                    if entry.name not in _SKIP and not (folder == root and entry.name in _OUTPUT):
                        pending.append(entry)
                elif entry.is_file():
                    _inspect(entry)
                    count += 1
                else:
                    raise ValueError
        return count
    except (OSError, ValueError):
        pass
    raise ValueError("Source tree check stopped")
