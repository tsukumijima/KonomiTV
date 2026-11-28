"""ニコニコ OAuth コールバック API の E2E 回帰テスト。"""

import httpx2 as httpx
import pytest


@pytest.mark.parametrize(
    ('client_url', 'extra_params'),
    [
        ('javascript:alert(1)//', {'error': 'access_denied'}),
        ('javascript:alert(1)//', {}),
        ('data:text/html,<script>alert(1)</script>', {'error': 'access_denied'}),
        ('//evil.example', {'error': 'access_denied'}),
        ('https:///missing-host', {'error': 'access_denied'}),
        ('https://[broken', {'error': 'access_denied'}),
    ],
)
async def test_niconico_callback__rejects_non_http_client_url(
    client: httpx.AsyncClient,
    client_url: str,
    extra_params: dict[str, str],
) -> None:
    """
    http / https 以外のスキームやホスト欠落の client パラメーターを指定した場合、422 で拒否される
    """

    response = await client.get(
        '/api/niconico/callback',
        params = {
            'client': client_url,
            'user_access_token': 'dummy-token',
            **extra_params,
        },
    )
    assert response.status_code == 422, response.text
    assert response.json()['detail'] == 'Client URL must be http or https URL'


async def test_niconico_callback__returns_callback_html_for_valid_http_client(
    client: httpx.AsyncClient,
) -> None:
    """
    正当な http / https の client パラメーターに対して、認証拒否や無効な JWT のエラーでもコールバック HTML を返す
    """

    # ユーザーによる認可拒否 (error パラメーターあり) の場合、401 のコールバック HTML が返る
    denied_response = await client.get(
        '/api/niconico/callback',
        params = {
            'client': 'https://192-168-1-10.local.konomi.tv:7000/',
            'user_access_token': 'dummy-token',
            'error': 'access_denied',
        },
    )
    assert denied_response.status_code == 401
    assert denied_response.headers['content-type'].startswith('text/html')
    assert 'https://192-168-1-10.local.konomi.tv:7000/settings/jikkyo' in denied_response.text

    # 無効な JWT が渡された場合も 500 でクラッシュせず 401 のコールバック HTML が返る
    invalid_token_response = await client.get(
        '/api/niconico/callback',
        params = {
            'client': 'https://192-168-1-10.local.konomi.tv:7000/',
            'user_access_token': 'invalid-jwt',
            'code': 'dummy-code',
        },
    )
    assert invalid_token_response.status_code == 401
    assert invalid_token_response.headers['content-type'].startswith('text/html')
    assert 'Access token is invalid' in invalid_token_response.text
