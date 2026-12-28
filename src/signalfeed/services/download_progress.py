"""Progress events for one Screener download cycle."""

from __future__ import annotations

from typing import Protocol


class DownloadProgressListener(Protocol):
    """Receives progress events while a download cycle runs."""

    def cycle_started(
        self, stocks: int, batches: int, unresolved: int
    ) -> None: ...

    def company_started(self, stock: str) -> None: ...

    def files_found(self, stock: str, count: int) -> None: ...

    def file_started(self, stock: str, label: str) -> None: ...

    def file_saved(self, stock: str, status: str) -> None: ...

    def file_failed(self, stock: str) -> None: ...

    def company_finished(self, stock: str) -> None: ...


class NullDownloadProgress:
    """Do nothing when no listener is given."""

    def cycle_started(
        self, stocks: int, batches: int, unresolved: int
    ) -> None:
        pass

    def company_started(self, stock: str) -> None:
        pass

    def files_found(self, stock: str, count: int) -> None:
        pass

    def file_started(self, stock: str, label: str) -> None:
        pass

    def file_saved(self, stock: str, status: str) -> None:
        pass

    def file_failed(self, stock: str) -> None:
        pass

    def company_finished(self, stock: str) -> None:
        pass
