"""Load a configured master key or create an owner-only development key."""

import logging
import os
from base64 import b64decode
from binascii import Error as Base64Error
from contextlib import suppress
from pathlib import Path
from secrets import token_bytes
from tempfile import NamedTemporaryFile

KEY_BYTES = 32
_LOG = logging.getLogger(__name__)


def load_master_key(
    configured: str | None, dev_path: Path, *, setting: str = "ST_MASTER_KEY"
) -> bytes:
    if configured is not None and configured != "":
        try:
            key = b64decode(configured, validate=True)
        except Base64Error, ValueError:
            raise ValueError(f"{setting} must be a base64-encoded 32-byte key") from None
        if len(key) != KEY_BYTES:
            raise ValueError(f"{setting} must be a base64-encoded 32-byte key")
        return key

    if not dev_path.exists():
        _create_dev_key(dev_path)
    key = dev_path.read_bytes()
    if len(key) != KEY_BYTES:
        raise ValueError("Development key file must contain 32 bytes")
    label = {"ST_MASTER_KEY": "master key", "SESSION_SECRET": "session key"}.get(
        setting, "signing key"
    )
    _LOG.warning("%s is empty. Using the local development %s.", setting, label)
    return key


def _create_dev_key(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete_on_close=False) as temporary:
        temporary.write(token_bytes(KEY_BYTES))
        temporary.flush()
        os.fsync(temporary.fileno())
        # A concurrent process may have installed its key already.
        with suppress(FileExistsError):
            os.link(temporary.name, path)
