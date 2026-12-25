
import os
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import anyio
import pytest

from app.metadata.RecordedScanTask import RecordedScanTask
from app.models.RecordedVideo import RecordedVideo


async def test_missed_recordings_are_forwarded_to_the_normal_file_handler(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder = tmp_path.resolve()
    old = time.time() - RecordedScanTask.RECORDING_MAX_AGE_SECONDS - 60
    for name in ('original.ts', 'converted.hevc.ts', 'registered.ts', 'excluded/ignored.ts', 'unfinished.ts.partial'):
        file = folder / name
        file.parent.mkdir(exist_ok=True)
        file.write_bytes(b'recording')
        os.utime(file, (old, old))
    (folder / 'recent.ts').write_bytes(b'growing')
    (folder / 'empty.ts').touch()
    os.utime(folder / 'empty.ts', (old, old))

    task = object.__new__(RecordedScanTask)
    task.recorded_folders = [anyio.Path(folder)]
    monkeypatch.setattr(task, '_is_running', True, raising=False)
    monkeypatch.setattr(task, '_recording_files', {}, raising=False)
    monkeypatch.setattr(task, 'batch_scan_status', SimpleNamespace(is_running=False), raising=False)
    monkeypatch.setattr(task, 'config', SimpleNamespace(video=SimpleNamespace(
        exclude_scan_paths=[str(folder / 'excluded')],
    )), raising=False)
    monkeypatch.setattr(RecordedScanTask, 'MISSED_RECORDING_CHECK_INTERVAL_SECONDS', 0)
    handle_change = AsyncMock()
    monkeypatch.setattr(task, '_RecordedScanTask__handleFileChange', handle_change)

    scans = 0

    async def RegisteredPaths(*args: object, **kwargs: object) -> list[str]:
        nonlocal scans
        scans += 1
        if scans == 2:
            monkeypatch.setattr(task, '_is_running', False)
        return [str(folder / 'registered.ts')]

    monkeypatch.setattr(RecordedVideo, 'all', lambda: SimpleNamespace(values_list=RegisteredPaths))

    await getattr(task, '_RecordedScanTask__checkMissedRecordings')()

    assert scans == 2
    assert handle_change.await_count == 2
    handle_change.assert_has_awaits([
        call(anyio.Path(folder / name), original_file_path=anyio.Path(folder / name))
        for name in ('original.ts', 'converted.hevc.ts')
    ], any_order=True)
