"""Persist successful archive revisions for resumable file-based batches."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime

from .archive import _atomic_write_text
from .domain import ArchiveTarget
from .settings import ArchiveSettings


@dataclass(frozen=True, slots=True)
class ArchiveRevision:
    options: str
    updated_at: str
    digest: str


class ArchiveState:
    def __init__(self, settings: ArchiveSettings) -> None:
        self.path = settings.output_dir / "归档状态.json"
        self.options = ",".join(
            str(value)
            for value in (
                settings.markdown,
                settings.html,
                settings.pdf,
                settings.media_download,
                settings.comments,
                settings.comment_roots,
                settings.comment_replies,
            )
        )
        self.revisions = self._read()
        self.pending: dict[str, ArchiveRevision] = {}

    def get(self, key: str) -> ArchiveRevision | None:
        return self.pending.get(key) or self.revisions.get(key)

    def revision(self, target: ArchiveTarget, updated_at: datetime | None) -> ArchiveRevision:
        # Only standalone content uses this revision; batch dates are not part of it.
        normalized = repr(target).encode("utf-8")
        return ArchiveRevision(
            self.options,
            updated_at.isoformat() if updated_at is not None else "",
            hashlib.sha256(normalized).hexdigest(),
        )

    def save(self) -> None:
        if not self.pending:
            return
        revisions = self._read() | self.pending
        _atomic_write_text(
            self.path,
            json.dumps(
                {key: asdict(revision) for key, revision in revisions.items()},
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n",
        )

    def _read(self) -> dict[str, ArchiveRevision]:
        if self.path.is_symlink():
            raise ValueError("归档状态文件不能是符号链接。")
        if not self.path.exists():
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError
            return {
                key: ArchiveRevision(row["options"], row["updated_at"], row["digest"])
                for key, row in raw.items()
            }
        except (ValueError, TypeError, KeyError) as error:
            raise ValueError("无法读取归档状态文件，请检查 归档状态.json。") from error
