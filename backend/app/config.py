from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    database_path: Path
    migrations_dir: Path
    runtime_token_path: Path
    host: str
    port: int
    session_ttl_seconds: int
    session_cookie_max_age_seconds: int
    cookie_secure: bool
    cookie_name: str = "nautilus_session"
    learning_database_path: Path | None = None
    harness_node: Path | None = None

    @property
    def credentials_dir(self) -> Path:
        """本地加密凭据目录，始终跟随 NAUTILUS_DATA_DIR，测试自然落在临时目录。"""
        return self.data_dir / "runtime" / "credentials"

    def for_workspace(self, path: Path) -> "Settings":
        if path == self.data_dir:
            return self
        # Preserve an explicitly configured, host-owned launch token location.
        token = self.runtime_token_path
        if token == self.data_dir / 'runtime' / 'access-token':
            token = path / 'runtime' / 'access-token'
        return replace(self, data_dir=path, database_path=path / 'nautilus.sqlite3',
                       learning_database_path=path / 'learning.sqlite3', runtime_token_path=token)

    @classmethod
    def from_env(cls) -> "Settings":
        data_dir = Path(os.getenv("NAUTILUS_DATA_DIR", str(PROJECT_ROOT / "data"))).expanduser()
        if not data_dir.is_absolute():
            data_dir = PROJECT_ROOT / data_dir
        data_dir = data_dir.resolve()
        runtime_token_path = Path(
            os.getenv("NAUTILUS_RUNTIME_TOKEN_FILE", str(data_dir / "runtime" / "access-token"))
        ).expanduser()
        if not runtime_token_path.is_absolute():
            runtime_token_path = PROJECT_ROOT / runtime_token_path
        return cls(
            data_dir=data_dir,
            database_path=data_dir / "nautilus.sqlite3",
            migrations_dir=Path(__file__).with_name("migrations"),
            runtime_token_path=runtime_token_path.resolve(),
            host=os.getenv("NAUTILUS_HOST", "0.0.0.0"),
            port=int(os.getenv("NAUTILUS_BACKEND_PORT", "8000")),
            session_ttl_seconds=int(os.getenv("NAUTILUS_SESSION_TTL_SECONDS", "28800")),
            session_cookie_max_age_seconds=int(
                os.getenv("NAUTILUS_SESSION_COOKIE_MAX_AGE_SECONDS", "315360000")
            ),
            cookie_secure=_as_bool(os.getenv("NAUTILUS_COOKIE_SECURE"), default=False),
            learning_database_path=(
                Path(os.getenv("NAUTILUS_LEARNING_DATABASE", str(data_dir / "learning.sqlite3")))
                .expanduser()
                .resolve()
            ),
            harness_node=(Path(os.environ['NAUTILUS_HARNESS_NODE']).expanduser().resolve()
                          if os.getenv('NAUTILUS_HARNESS_NODE') else None),
        )
