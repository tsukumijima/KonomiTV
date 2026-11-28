from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError
from pydantic_core import Url

from app import config
from app.utils.edcb.EDCBUtil import EDCBUtil


EDCB_URL = Url('tcp://127.0.0.1:4510/')


def test_edcb_startup_retries_until_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    wait_for_edcb=True の場合、EDCB が応答するまで 10 秒間隔で再試行して設定検証が通る
    """

    get_status = AsyncMock(side_effect=['Unknown', 'Unknown', 'Normal'])
    sleep = AsyncMock()
    monkeypatch.setattr(EDCBUtil, 'getEDCBStatus', get_status)
    monkeypatch.setattr(config.asyncio, 'sleep', sleep)

    settings = config.ServerSettings.model_validate(
        {'general': {'backend': 'EDCB', 'edcb_url': str(EDCB_URL)}},
        context={'wait_for_edcb': True},
    )

    assert settings.general.edcb_url == EDCB_URL
    assert get_status.await_count == 3
    assert sleep.await_count == 2


def test_edcb_startup_skips_wait_when_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    wait_for_edcb=True でも初回から EDCB が応答すれば待機せずに設定検証が通る
    """

    get_status = AsyncMock(return_value='Normal')
    sleep = AsyncMock()
    monkeypatch.setattr(EDCBUtil, 'getEDCBStatus', get_status)
    monkeypatch.setattr(config.asyncio, 'sleep', sleep)

    config.ServerSettings.model_validate(
        {'general': {'backend': 'EDCB', 'edcb_url': str(EDCB_URL)}},
        context={'wait_for_edcb': True},
    )

    get_status.assert_awaited_once_with(EDCB_URL)
    sleep.assert_not_awaited()


def test_edcb_startup_fails_when_retry_deadline_expires(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    wait_for_edcb=True でも待機上限を過ぎるまで EDCB が応答しなければ ValidationError になる
    """

    get_status = AsyncMock(return_value='Unknown')
    monkeypatch.setattr(EDCBUtil, 'getEDCBStatus', get_status)
    monkeypatch.setattr(config, '_EDCB_STARTUP_RETRY_TIMEOUT_SECONDS', 0)

    with pytest.raises(ValidationError, match='にアクセスできませんでした'):
        config.ServerSettings.model_validate(
            {'general': {'backend': 'EDCB', 'edcb_url': str(EDCB_URL)}},
            context={'wait_for_edcb': True},
        )

    get_status.assert_awaited_once_with(EDCB_URL)


def test_edcb_validation_fails_immediately_without_startup_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    wait_for_edcb を指定しない通常起動・設定検証では待機せずに即座に ValidationError になる
    """

    get_status = AsyncMock(return_value='Unknown')
    sleep = AsyncMock()
    monkeypatch.setattr(EDCBUtil, 'getEDCBStatus', get_status)
    monkeypatch.setattr(config.asyncio, 'sleep', sleep)

    with pytest.raises(ValidationError, match='にアクセスできませんでした'):
        config.ServerSettings.model_validate({'general': {'backend': 'EDCB', 'edcb_url': str(EDCB_URL)}})

    get_status.assert_awaited_once_with(EDCB_URL)
    sleep.assert_not_awaited()
