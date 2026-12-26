
import asyncio
import os
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import anyio
import pytest

from app.metadata.MetadataAnalyzer import FFprobeExecutionError, MetadataAnalyzer
from app.metadata.RecordedScanTask import (
    FileRecordingInfo,
    FileVersion,
    FileVersionFromStat,
    PendingMove,
    RecordedScanTask,
)
from app.models.RecordedVideo import RecordedVideo


@pytest.fixture
def recorded_files(tmp_path: Path) -> tuple[Path, Path]:
    folder = tmp_path.resolve() / 'recorded'
    folder.mkdir()
    linked_target = folder.parent / 'elsewhere.ts'
    old = time.time() - RecordedScanTask.RECORDING_MAX_AGE_SECONDS - 60
    for file in [
        linked_target,
        *(folder / name for name in
          ('original.ts', 'converted.hevc.ts', 'registered.ts', 'excluded/ignored.ts', 'unfinished.ts.partial', 'alias')),
    ]:
        file.parent.mkdir(exist_ok=True)
        file.write_bytes(b'recording')
        os.utime(file, (old, old))
    (folder / 'recent.ts').write_bytes(b'growing')
    (folder / 'empty.ts').touch()
    os.utime(folder / 'empty.ts', (old, old))
    return folder, linked_target


async def test_missed_recordings_are_forwarded_to_the_normal_file_handler(
    recorded_files: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder, linked_target = recorded_files
    task = object.__new__(RecordedScanTask)
    task.recorded_folders = [anyio.Path(folder)]
    task.pending_moves = {}
    monkeypatch.setattr(task, '_is_running', True, raising=False)
    monkeypatch.setattr(task, '_recording_files', {}, raising=False)
    monkeypatch.setattr(task, 'batch_scan_status', SimpleNamespace(is_running=False), raising=False)
    monkeypatch.setattr(task, 'config', SimpleNamespace(video=SimpleNamespace(
        exclude_scan_paths=[str(folder / 'excluded')],
    )), raising=False)
    monkeypatch.setattr(RecordedScanTask, 'MISSED_RECORDING_CHECK_INTERVAL_SECONDS', 0)
    async def ResolvePath(path: anyio.Path) -> anyio.Path:
        if path.name == 'alias':
            return anyio.Path(linked_target)
        return path

    monkeypatch.setattr(task, 'resolveRecordedPath', ResolvePath)

    scans = 0

    async def HandleChange(path: anyio.Path, *, original_file_path: anyio.Path) -> bool:
        if path.name == 'converted.hevc.ts' and scans == 1:
            task.pending_moves[path] = PendingMove(1, str(folder / 'registered.ts'), 0, datetime.now(UTC))
        return not (path.name == 'original.ts' and scans == 1)

    handle_change = AsyncMock(side_effect=HandleChange)
    monkeypatch.setattr(task, '_RecordedScanTask__handleFileChange', handle_change)

    async def RegisteredPaths(*args: object, **kwargs: object) -> list[str]:
        nonlocal scans
        scans += 1
        if scans == 2:
            task.pending_moves.clear()
        if scans == 3:
            monkeypatch.setattr(task, '_is_running', False)
        return [str(folder / 'registered.ts')]

    monkeypatch.setattr(RecordedVideo, 'all', lambda: SimpleNamespace(values_list=RegisteredPaths))

    await getattr(task, '_RecordedScanTask__checkMissedRecordings')()

    assert scans == 3
    assert handle_change.await_count == 5
    handle_change.assert_has_awaits([
        call(anyio.Path(folder / 'original.ts'), original_file_path=anyio.Path(folder / 'original.ts')),
        call(anyio.Path(folder / 'original.ts'), original_file_path=anyio.Path(folder / 'original.ts')),
        call(anyio.Path(folder / 'converted.hevc.ts'), original_file_path=anyio.Path(folder / 'converted.hevc.ts')),
        call(anyio.Path(folder / 'converted.hevc.ts'), original_file_path=anyio.Path(folder / 'converted.hevc.ts')),
        call(anyio.Path(linked_target), original_file_path=anyio.Path(folder / 'alias')),
    ], any_order=True)


@pytest.mark.parametrize('has_pending_move', [False, True])
async def test_recording_handler_reports_transient_database_error(
    recorded_files: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    has_pending_move: bool,
) -> None:
    folder, _ = recorded_files
    task = object.__new__(RecordedScanTask)
    monkeypatch.setattr(task, '_recording_files', {}, raising=False)
    monkeypatch.setattr(task, '_file_locks', {}, raising=False)
    monkeypatch.setattr(task, '_file_locks_dict_lock', asyncio.Lock(), raising=False)
    file_path = anyio.Path(folder / 'original.ts')
    pending_move = PendingMove(1, str(folder / 'registered.ts'), 0, datetime.now(UTC)) if has_pending_move else None
    task.pending_moves = {file_path: pending_move} if pending_move is not None else {}
    failure = RuntimeError('Temporary database failure')
    query = AsyncMock(side_effect=[[], failure] if has_pending_move else [failure])

    def Filter(**kwargs: object) -> SimpleNamespace:
        return SimpleNamespace(values=query)

    monkeypatch.setattr(RecordedVideo, 'filter', Filter)

    assert await getattr(task, '_RecordedScanTask__handleFileChange')(file_path) is False
    assert query.await_count == (2 if has_pending_move else 1)
    assert task.pending_moves.get(file_path) is pending_move


def test_ffprobe_distinguishes_execution_failure_from_invalid_input(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    analyzer = MetadataAnalyzer(tmp_path / 'recording.ts')
    probe = getattr(analyzer, '_MetadataAnalyzer__runFFprobe')
    results = iter([
        subprocess.CompletedProcess([], 1, b'{"error":{"code":-1094995529}}', b'invalid input'),
        subprocess.CompletedProcess([], 1, b'{"error":{"code":-5}}', b'I/O error'),
    ])

    def Run(*args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        return next(results)

    monkeypatch.setattr(subprocess, 'run', Run)
    assert probe([]) is None
    with pytest.raises(FFprobeExecutionError, match='I/O error'):
        probe([])


@pytest.mark.parametrize('duration', ['60.0', None])
def test_probe_does_not_hide_recording_io_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    duration: str | None,
) -> None:
    path = tmp_path / 'unavailable.ts'
    analyzer = MetadataAnalyzer(path)

    def Probe(args: list[str]) -> dict[str, dict[str, str | None]]:
        return {'format': {'format_name': 'mpegts', 'duration': duration}}

    monkeypatch.setattr(analyzer, '_MetadataAnalyzer__runFFprobe', Probe)
    with pytest.raises(FileNotFoundError):
        analyzer.analyze()


async def test_recording_completion_retries_temporary_failure(
    recorded_files: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder, _ = recorded_files
    path = anyio.Path(folder / 'original.ts')
    stat = await path.stat()
    stamp = datetime.fromtimestamp(stat.st_mtime, tz=UTC)
    recording = FileRecordingInfo(stamp, stamp, stat.st_size, None)
    tracking = {path: recording}
    task = object.__new__(RecordedScanTask)
    monkeypatch.setattr(task, '_is_running', True, raising=False)
    monkeypatch.setattr(task, '_recording_files', tracking, raising=False)
    monkeypatch.setattr(task, '_pending_moves_checked_at', datetime.now(UTC), raising=False)
    attempts = 0

    async def Process(file_path: anyio.Path, *, expected_file_version: FileVersion | None = None) -> bool:
        nonlocal attempts
        assert file_path not in tracking
        assert expected_file_version == FileVersionFromStat(stat)
        attempts += 1
        if attempts == 1:
            return False
        monkeypatch.setattr(task, '_is_running', False)
        return True

    monkeypatch.setattr(task, 'processRecordedFile', Process)
    await asyncio.wait_for(getattr(task, '_RecordedScanTask__checkRecordingCompletion')(), timeout=15)
    assert attempts == 2
    assert not tracking


async def test_recording_completion_drops_retry_when_file_is_replaced(
    recorded_files: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder, _ = recorded_files
    path = anyio.Path(folder / 'original.ts')
    stat = await path.stat()
    stamp = datetime.fromtimestamp(stat.st_mtime, tz=UTC)
    recording = FileRecordingInfo(stamp, stamp, stat.st_size, None, completion_retry_version=FileVersionFromStat(stat))
    replacement = anyio.Path(folder / 'registered.ts')
    await replacement.replace(path)
    replacement_stat = await path.stat()
    assert FileVersionFromStat(replacement_stat) != FileVersionFromStat(stat)
    task = object.__new__(RecordedScanTask)
    tracking = {path: recording}
    monkeypatch.setattr(task, '_recording_files', tracking, raising=False)
    monkeypatch.setattr(task, '_is_running', True, raising=False)
    monkeypatch.setattr(task, '_pending_moves_checked_at', datetime.now(UTC), raising=False)
    process = AsyncMock()
    monkeypatch.setattr(task, 'processRecordedFile', process)

    async def Stat(path: anyio.Path) -> os.stat_result:
        monkeypatch.setattr(task, '_is_running', False)
        return replacement_stat

    monkeypatch.setattr(anyio.Path, 'stat', Stat)
    await asyncio.wait_for(getattr(task, '_RecordedScanTask__checkRecordingCompletion')(), timeout=10)
    process.assert_not_awaited()
    assert not tracking


async def test_pending_move_survives_temporary_stat_failure(
    recorded_files: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder, _ = recorded_files
    file_path = anyio.Path(folder / 'original.ts')
    pending = PendingMove(1, str(folder / 'registered.ts'), 0, datetime.now(UTC))
    task = object.__new__(RecordedScanTask)
    task.pending_moves = {file_path: pending}
    monkeypatch.setattr(task, '_file_locks', {}, raising=False)
    monkeypatch.setattr(task, '_file_locks_dict_lock', asyncio.Lock(), raising=False)
    monkeypatch.setattr(anyio.Path, 'stat', AsyncMock(side_effect=PermissionError('Temporary I/O failure')))

    assert await task.processRecordedFile(file_path) is False
    assert task.pending_moves.get(file_path) is pending


async def test_missed_recording_check_does_not_scan_after_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = object.__new__(RecordedScanTask)
    task.recorded_folders = [anyio.Path('/recordings')]
    monkeypatch.setattr(task, '_is_running', True, raising=False)
    monkeypatch.setattr(task, 'config', SimpleNamespace(video=SimpleNamespace(exclude_scan_paths=[])), raising=False)
    monkeypatch.setattr(task, 'batch_scan_status', SimpleNamespace(is_running=False), raising=False)
    monkeypatch.setattr(RecordedScanTask, 'MISSED_RECORDING_CHECK_INTERVAL_SECONDS', 0)
    query = AsyncMock(return_value=[])
    monkeypatch.setattr(RecordedVideo, 'all', lambda: SimpleNamespace(values_list=query))

    scan_task = asyncio.create_task(getattr(task, '_RecordedScanTask__checkMissedRecordings')())
    await asyncio.sleep(0)
    monkeypatch.setattr(task, '_is_running', False)
    await scan_task
    query.assert_not_awaited()


async def test_recording_completion_survives_file_watcher_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = object.__new__(RecordedScanTask)
    monkeypatch.setattr(task, '_is_running', True, raising=False)
    task.recorded_folders = [anyio.Path('/recordings')]
    monkeypatch.setattr(task, 'config', SimpleNamespace(video=SimpleNamespace(
        recorded_folders_polling_interval=5.0,
        exclude_scan_paths=[],
    )), raising=False)
    monkeypatch.setattr(task, 'runBatchScan', AsyncMock())
    monkeypatch.setattr(task, '_RecordedScanTask__getRecordingWatchPaths', AsyncMock(return_value=(['/recordings'], [])))
    watcher_stopped = asyncio.Event()
    check_finished = asyncio.Event()
    let_watcher_fail = asyncio.Event()
    let_checks_finish = asyncio.Event()

    async def FailWatch(*args: object, **kwargs: object) -> None:
        await let_watcher_fail.wait()
        raise OSError('Simulated watcher failure')

    watch_recorded_folders = task.watchRecordedFolders

    async def Watch() -> None:
        await watch_recorded_folders()
        watcher_stopped.set()

    async def CheckCompletion() -> None:
        let_watcher_fail.set()
        await let_checks_finish.wait()
        check_finished.set()

    monkeypatch.setattr(task, '_RecordedScanTask__watchRecordingPaths', FailWatch)
    monkeypatch.setattr(task, 'watchRecordedFolders', Watch)
    monkeypatch.setattr(task, '_RecordedScanTask__checkRecordingCompletion', CheckCompletion)
    monkeypatch.setattr(task, '_RecordedScanTask__checkMissedRecordings', AsyncMock())

    run_task = asyncio.create_task(task.run())
    try:
        async with asyncio.timeout(5):
            await watcher_stopped.wait()
            let_checks_finish.set()
            await check_finished.wait()
            await run_task
    finally:
        if not run_task.done():
            run_task.cancel()
            await asyncio.gather(run_task, return_exceptions=True)
