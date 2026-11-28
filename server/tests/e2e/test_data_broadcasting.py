"""データ放送プロキシ API のセキュリティ対策に関する E2E 回帰テスト。"""

import httpx2 as httpx
import pytest


@pytest.mark.parametrize(
    'headers',
    [
        {'Sec-Fetch-Mode': 'navigate'},
        {'Sec-Fetch-Dest': 'document'},
        {'Sec-Fetch-Dest': 'iframe'},
    ],
)
async def test_data_broadcasting_proxy__rejects_browser_navigation_headers(
    client: httpx.AsyncClient,
    headers: dict[str, str],
) -> None:
    """
    ブラウザのページ遷移や iframe 埋め込みを示す Fetch Metadata ヘッダー付きのリクエストを GET / POST とも 403 で拒否する
    """

    get_response = await client.get(
        '/api/data-broadcasting/request/https://example.com/',
        headers = headers,
    )
    assert get_response.status_code == 403, get_response.text

    post_response = await client.post(
        '/api/data-broadcasting/request/https://example.com/',
        headers = {**headers, 'Content-Type': 'application/x-www-form-urlencoded'},
        content = b'Denbun=test',
    )
    assert post_response.status_code == 403, post_response.text


async def test_data_broadcasting_proxy__adds_sandbox_headers_for_external_site(
    client: httpx.AsyncClient,
) -> None:
    """
    実在の外部 HTTPS サイトへの GET プロキシが正常に動作し、レスポンスに sandbox CSP と nosniff が付与される
    """

    response = await client.get(
        '/api/data-broadcasting/request/https://example.com/',
        headers = {
            'Sec-Fetch-Mode': 'cors',
            'Sec-Fetch-Dest': 'empty',
        },
    )
    assert response.status_code == 200, response.text
    assert response.headers['content-security-policy'] == 'sandbox'
    assert response.headers['x-content-type-options'] == 'nosniff'
    assert response.headers['content-type'].startswith('text/html')
