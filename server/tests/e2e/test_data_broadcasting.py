"""データ放送プロキシ API のセキュリティ対策に関する E2E 回帰テスト。"""

import asyncio
import socket
from typing import Any

import httpx2 as httpx
import pytest
from aiohttp.abc import ResolveResult
from aiohttp.resolver import ThreadedResolver

from app.routers import DataBroadcastingRouter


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


@pytest.mark.parametrize(
    'target_url',
    [
        'http://127.0.0.1:1/secret',
        'http://[::1]:1/secret',
        'http://192.168.0.1/secret',
    ],
)
async def test_data_broadcasting_proxy__rejects_non_global_destinations(
    client: httpx.AsyncClient,
    target_url: str,
) -> None:
    """
    ループバックやプライベート IP アドレスへのプロキシ要求が 422 で拒否される
    """

    response = await client.get(f'/api/data-broadcasting/request/{target_url}')
    assert response.status_code == 422, response.text
    assert response.json()['detail'] == 'Request URL must not point to a non-global address'


async def test_data_broadcasting_proxy__fails_closed_on_dns_resolution_error(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    名前解決に失敗した場合、ソケット生成へ進まず 500 エラーで終了する
    """

    connected_hosts: list[str] = []

    async def fail_resolve(
        self: ThreadedResolver,
        host: str,
        port: int = 0,
        family: socket.AddressFamily = socket.AF_INET,
    ) -> list[ResolveResult]:
        """
        テスト用に名前解決失敗 (socket.gaierror) を再現する。

        Args:
            host (str): 解決対象のホスト名
            port (int): 接続先のポート番号
            family (socket.AddressFamily): アドレスファミリー

        Returns:
            list[ResolveResult]: 例外を送出するため返却されない
        """

        raise socket.gaierror('temporary DNS failure')

    def record_socket_factory(
        addr_info: tuple[int | socket.AddressFamily, int | socket.SocketKind, int, str, tuple[Any, ...]],
    ) -> socket.socket:
        """
        ソケット生成が呼ばれた接続先アドレスを記録する。

        Args:
            addr_info (tuple[int | socket.AddressFamily, int | socket.SocketKind, int, str, tuple[Any, ...]]): 接続先情報

        Returns:
            socket.socket: 例外を送出するため返却されない
        """

        connected_hosts.append(str(addr_info[4][0]))
        raise OSError('should not be reached')

    monkeypatch.setattr(ThreadedResolver, 'resolve', fail_resolve)
    monkeypatch.setattr(DataBroadcastingRouter, 'CreateGlobalOnlySocket', record_socket_factory)

    response = await client.get('/api/data-broadcasting/request/http://nonexistent.invalid/')
    assert response.status_code == 500
    assert connected_hosts == []


async def test_data_broadcasting_proxy__pins_resolved_global_ip_against_dns_rebinding(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    1回目の名前解決でグローバル IP、2回目以降でループバック IP を返す DNS リバインディング状況でも、
    名前解決は1回だけ実行され、ソケット生成には検証済みのグローバル IP 文字列が直接渡される
    """

    resolve_calls = 0
    connected_hosts: list[str] = []

    async def rebinding_resolve(
        self: ThreadedResolver,
        host: str,
        port: int = 0,
        family: socket.AddressFamily = socket.AF_INET,
    ) -> list[ResolveResult]:
        """
        1回目はグローバル IP、2回目以降はループバック IP を返して DNS リバインディングを再現する。

        Args:
            host (str): 解決対象のホスト名
            port (int): 接続先のポート番号
            family (socket.AddressFamily): アドレスファミリー

        Returns:
            list[ResolveResult]: テスト用の解決結果リスト
        """

        nonlocal resolve_calls
        resolve_calls += 1
        resolved_ip = '93.184.216.34' if resolve_calls == 1 else '127.0.0.1'
        return [
            {
                'hostname': host,
                'host': resolved_ip,
                'port': port,
                'family': socket.AF_INET,
                'proto': socket.IPPROTO_TCP,
                'flags': socket.AI_NUMERICHOST,
            },
        ]

    def capture_socket_factory(
        addr_info: tuple[int | socket.AddressFamily, int | socket.SocketKind, int, str, tuple[Any, ...]],
    ) -> socket.socket:
        """
        ソケット生成へ渡された接続先アドレスを記録したうえで、実通信せずに接続エラーを返す。

        Args:
            addr_info (tuple[int | socket.AddressFamily, int | socket.SocketKind, int, str, tuple[Any, ...]]): 接続先情報

        Returns:
            socket.socket: 例外を送出するため返却されない
        """

        connected_hosts.append(str(addr_info[4][0]))
        raise OSError('stop before network I/O')

    monkeypatch.setattr(ThreadedResolver, 'resolve', rebinding_resolve)
    monkeypatch.setattr(DataBroadcastingRouter, 'CreateGlobalOnlySocket', capture_socket_factory)

    response = await client.get('/api/data-broadcasting/request/http://rebind.example/secret')
    assert response.status_code == 500
    assert resolve_calls == 1
    assert connected_hosts == ['93.184.216.34']


async def test_data_broadcasting_proxy__preserves_duplicate_cache_control_and_encoded_query(
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    上流が複数行の Cache-Control を返す場合もすべての指示を保持し、
    クエリ文字列のパーセントエンコード (%2F 等) を改変せずに上流へ転送する
    """

    received_targets: list[str] = []

    async def handle_upstream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """
        受信した生のリクエストターゲットを記録し、複数行の Cache-Control を含む HTTP レスポンスを返す。

        Args:
            reader (asyncio.StreamReader): クライアントからの入力ストリーム
            writer (asyncio.StreamWriter): クライアントへの出力ストリーム
        """

        request_line = await reader.readline()
        while True:
            header_line = await reader.readline()
            if header_line in (b'', b'\r\n'):
                break
        parts = request_line.decode('ascii').split(' ')
        if len(parts) >= 2:
            received_targets.append(parts[1])
        writer.write(
            b'HTTP/1.1 200 OK\r\n'
            b'Content-Type: text/plain\r\n'
            b'Cache-Control: private, no-store\r\n'
            b'Cache-Control: max-age=600\r\n'
            b'Content-Length: 2\r\n'
            b'Connection: close\r\n'
            b'\r\n'
            b'ok',
        )
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(handle_upstream, '127.0.0.1', 0)
    server_port = server.sockets[0].getsockname()[1]

    async def resolve_to_local_upstream(
        self: DataBroadcastingRouter.GlobalOnlyResolver,
        host: str,
        port: int = 0,
        family: socket.AddressFamily = socket.AF_INET,
    ) -> list[ResolveResult]:
        """
        テスト用のローカル上流サーバーへ接続を向けるリゾルバ。

        Args:
            host (str): 解決対象のホスト名
            port (int): 接続先のポート番号
            family (socket.AddressFamily): アドレスファミリー

        Returns:
            list[ResolveResult]: ローカルテストサーバーを指す解決結果
        """

        return [
            {
                'hostname': host,
                'host': '127.0.0.1',
                'port': server_port,
                'family': socket.AF_INET,
                'proto': socket.IPPROTO_TCP,
                'flags': socket.AI_NUMERICHOST,
            },
        ]

    def open_raw_socket(
        addr_info: tuple[int | socket.AddressFamily, int | socket.SocketKind, int, str, tuple[Any, ...]],
    ) -> socket.socket:
        """
        テスト用ローカル上流サーバーへの接続を許可するソケットファクトリ。

        Args:
            addr_info (tuple[int | socket.AddressFamily, int | socket.SocketKind, int, str, tuple[Any, ...]]): 接続先情報

        Returns:
            socket.socket: 生成した TCP ソケット
        """

        family, sock_type, proto, _, _ = addr_info
        return socket.socket(family=family, type=sock_type, proto=proto)

    monkeypatch.setattr(DataBroadcastingRouter.GlobalOnlyResolver, 'resolve', resolve_to_local_upstream)
    monkeypatch.setattr(DataBroadcastingRouter, 'CreateGlobalOnlySocket', open_raw_socket)

    try:
        response = await client.get('/api/data-broadcasting/request/http://upstream.example/sign?sig=a%2Fb%2Bc&k=1')
        assert response.status_code == 200, response.text
        assert response.text == 'ok'
        assert received_targets == ['/sign?sig=a%2Fb%2Bc&k=1']
        assert response.headers['cache-control'] == 'private, no-store, max-age=600'
        assert response.headers['content-security-policy'] == 'sandbox'
        assert response.headers['x-content-type-options'] == 'nosniff'
    finally:
        server.close()
        await server.wait_closed()

