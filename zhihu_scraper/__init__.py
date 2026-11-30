"""Local-first Zhihu archiving with one stable public interface."""

from .application import ArchiveReport, BatchArchiveInterruptedError, BatchProgress
from .bulk import AuthorFilters, BulkArchiveReport
from .facade import (
    LoginReport,
    LoginTimeoutError,
    SessionReport,
    archive_url,
    archive_urls,
    build_workflow,
    check_session,
    login_session,
)
from .settings import ArchiveSettings, BrowserFallback, load_settings

__all__ = [
    "ArchiveReport",
    "AuthorFilters",
    "BulkArchiveReport",
    "BatchArchiveInterruptedError",
    "BatchProgress",
    "ArchiveSettings",
    "BrowserFallback",
    "SessionReport",
    "LoginReport",
    "LoginTimeoutError",
    "archive_url",
    "archive_urls",
    "build_workflow",
    "check_session",
    "load_settings",
    "login_session",
]
