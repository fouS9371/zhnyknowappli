from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        raw = line.strip()
        if not raw or raw.startswith("#") or "=" not in raw:
            continue
        key, value = raw.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


@dataclass(frozen=True)
class Settings:
    root: Path
    data_dir: Path
    secret: str
    host: str
    port: int
    embedding_model: str
    max_upload_bytes: int
    bcrypt_rounds: int
    worker: bool
    auth_required: bool
    admin_username: str
    admin_password: str

    @property
    def db_path(self) -> Path:
        return self.data_dir / "library.sqlite"

    @property
    def originals_dir(self) -> Path:
        return self.data_dir / "originals"

    @property
    def secret_path(self) -> Path:
        return self.data_dir / "secret.key"


def load_settings() -> Settings:
    _load_dotenv()
    data_dir = Path(os.environ.get("DATA_DIR") or (ROOT / "data")).expanduser()
    data_dir.mkdir(parents=True, exist_ok=True)
    secret = os.environ.get("APP_SECRET", "").strip()
    secret_path = data_dir / "secret.key"
    if not secret:
        if secret_path.exists():
            secret = secret_path.read_text(encoding="utf-8").strip()
        else:
            secret = os.urandom(32).hex()
            secret_path.write_text(secret, encoding="utf-8")
    return Settings(
        root=ROOT,
        data_dir=data_dir,
        secret=secret,
        host=os.environ.get("HOST", "127.0.0.1").strip() or "127.0.0.1",
        port=int(os.environ.get("PORT", "8765")),
        embedding_model=os.environ.get("EMBEDDING_MODEL", "local-ngram").strip() or "local-ngram",
        max_upload_bytes=int(os.environ.get("MAX_UPLOAD_MB", "50")) * 1024 * 1024,
        bcrypt_rounds=int(os.environ.get("BCRYPT_ROUNDS", "12")),
        worker=os.environ.get("ZHNY_WORKER", "1") != "0",
        auth_required=os.environ.get("AUTH_REQUIRED", "0") == "1",
        admin_username=os.environ.get("ADMIN_USERNAME", "").strip(),
        admin_password=os.environ.get("ADMIN_PASSWORD", "").strip(),
    )
