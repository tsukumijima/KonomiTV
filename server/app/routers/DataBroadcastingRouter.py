
import asyncio
import ipaddress
import re
import socket
import time
from collections.abc import Mapping
from typing import Annotated, Any

import aiohttp
import yarl
from aiohttp.abc import ResolveResult
from aiohttp.resolver import ThreadedResolver
from fastapi import APIRouter, HTTPException, Path, Query, Request, status
from fastapi.responses import Response
from ping3 import ping

from app import logging, schemas
from app.constants import API_REQUEST_HEADERS


# ルーター
router = APIRouter(
    tags = ['Data Broadcasting'],
    prefix = '/api/data-broadcasting',
)

# 以下の API 実装は web-bml での実装を Python に移植したもの (with GPT-4)
# ref: https://github.com/tsukumijima/web-bml/blob/master/server/index.ts#L195-L296

# 上流サーバーからデータ放送ブラウザへそのまま転送を許可するレスポンスヘッダー
ALLOWED_PROXY_RESPONSE_HEADERS: tuple[str, ...] = (
    'accept-ranges',
    'authentication-info',
    'last-modified',
    'pragma',
    'date',
    'cache-control',
    'age',
    'expire',
    'content-language',
    'content-location',
    'content-type',
)

# ブラウザによる直接の文書表示や埋め込みとみなして拒否する Sec-Fetch-Dest の値
FORBIDDEN_PROXY_FETCH_DESTS: tuple[str, ...] = (
    'document',
    'iframe',
    'frame',
    'object',
    'embed',
)


async def ResolveHost(host: str, family: socket.AddressFamily = socket.AF_UNSPEC) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """
    ホスト名を名前解決し、得られたすべての IP アドレスを返す。
    IP アドレスが指定された場合は、その IP アドレスをそのまま返す。

    Args:
        host (str): ホスト名または IP アドレス
        family (socket.AddressFamily): 取得するアドレスファミリー (既定ではすべて)

    Returns:
        list[ipaddress.IPv4Address | ipaddress.IPv6Address]: 名前解決で得られた IP アドレスのリスト

    Raises:
        socket.gaierror: 名前解決に失敗した場合
    """

    # イベントループをブロックしないよう、イベントループの getaddrinfo() で名前解決する
    address_infos = await asyncio.get_running_loop().getaddrinfo(host, None, family=family, type=socket.SOCK_STREAM)
    return [ipaddress.ip_address(address_info[4][0]) for address_info in address_infos]


class GlobalOnlyResolver(ThreadedResolver):
    """
    名前解決したすべての IP アドレスがグローバル IP であることを検証する aiohttp のリゾルバ。
    データ放送の双方向コンテンツの送信先は放送局のインターネット上のサーバーであるため、
    ループバック・プライベート・リンクローカルなどインターネット上にないアドレスへの接続を拒否する。
    """

    async def resolve(
        self,
        host: str,
        port: int = 0,
        family: socket.AddressFamily = socket.AF_INET,
    ) -> list[ResolveResult]:
        """
        ホスト名を名前解決し、解決されたすべての IP アドレスがグローバル IP であることを検証する。

        Args:
            host (str): 接続先のホスト名
            port (int): 接続先のポート番号
            family (socket.AddressFamily): 取得するアドレスファミリー

        Returns:
            list[ResolveResult]: 検証済みの解決結果リスト

        Raises:
            HTTPException: 送信先がインターネット上にないアドレスに解決された場合
            socket.gaierror: 名前解決に失敗した場合、またはアドレスが1件も得られなかった場合
        """

        resolved_hosts = await super().resolve(host, port, family)
        if len(resolved_hosts) == 0:
            raise socket.gaierror(f'No IP addresses resolved for host: {host}')

        # 解決されたアドレスが1つでもインターネット上にないアドレスであれば接続を拒否する
        for resolved_host in resolved_hosts:
            if ipaddress.ip_address(resolved_host['host']).is_global is False:
                logging.error(f'[DataBroadcastingRouter][GlobalOnlyResolver] Request URL must not point to a non-global address: {host}:{port} ({resolved_host["host"]})')
                raise HTTPException(
                    status_code = status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail = 'Request URL must not point to a non-global address',
                )
        return resolved_hosts


def CreateGlobalOnlySocket(
    addr_info: tuple[int | socket.AddressFamily, int | socket.SocketKind, int, str, tuple[Any, ...]],
) -> socket.socket:
    """
    実接続先がグローバル IP アドレスの場合だけ TCP ソケットを生成する aiohttp.TCPConnector 向けのソケットファクトリ。
    IP リテラル指定では aiohttp がリゾルバを呼ばずに直接接続するため、ソケット生成直前でもグローバル IP であることを検証する。

    Args:
        addr_info (tuple[int | socket.AddressFamily, int | socket.SocketKind, int, str, tuple[Any, ...]]): getaddrinfo() 形式の接続先情報

    Returns:
        socket.socket: 生成した TCP ソケット

    Raises:
        HTTPException: 接続先がインターネット上にないアドレスの場合
    """

    family, sock_type, proto, _, sockaddr = addr_info
    if ipaddress.ip_address(sockaddr[0]).is_global is False:
        logging.error(f'[DataBroadcastingRouter][CreateGlobalOnlySocket] Request URL must not point to a non-global address: {sockaddr[0]}')
        raise HTTPException(
            status_code = status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail = 'Request URL must not point to a non-global address',
        )
    return socket.socket(family=family, type=sock_type, proto=proto)


def RejectBrowserNavigationRequest(request: Request) -> None:
    """
    ブラウザの通常のページ遷移や iframe 埋め込みによるデータ放送プロキシ API へのアクセスを拒否する。
    データ放送プロキシ API は web-bml からの fetch / XHR 専用のエンドポイントであり、
    外部 HTML をブラウザ文書として直接開かせた場合の同一オリジン XSS を防ぐためにナビゲーション要求を遮断する。

    Args:
        request (Request): 受信した HTTP リクエスト

    Raises:
        HTTPException: ブラウザの文書ナビゲーションまたは埋め込み要求と判定された場合
    """

    # Fetch Metadata ヘッダーからブラウザの直接遷移や埋め込み要求を判定する
    sec_fetch_mode = request.headers.get('sec-fetch-mode', '').lower()
    sec_fetch_dest = request.headers.get('sec-fetch-dest', '').lower()
    is_browser_navigation = sec_fetch_mode == 'navigate' or sec_fetch_dest in FORBIDDEN_PROXY_FETCH_DESTS
    if is_browser_navigation is True:
        logging.error(
            f'[DataBroadcastingRouter][RejectBrowserNavigationRequest] Direct browser navigation is not allowed. '
            f'sec_fetch_mode: {sec_fetch_mode}, sec_fetch_dest: {sec_fetch_dest}',
        )
        raise HTTPException(
            status_code = status.HTTP_403_FORBIDDEN,
            detail = 'Direct browser navigation to this proxy endpoint is not allowed',
        )


def BuildProxyTargetURL(request_url: str, raw_query: str) -> yarl.URL:
    """
    プロキシ対象の URL と生のクエリ文字列から、クエリのパーセントエンコードを保持した yarl.URL を組み立てる。
    aiohttp へ生の文字列 URL を渡すと yarl が %2F 等を再正規化して署名付き URL が壊れるため、
    クエリ文字列が存在する場合は encoded=True で元のエンコードを保ったまま結合する。

    Args:
        request_url (str): パスパラメーターから受け取ったリクエスト URL
        raw_query (str): 元のリクエストの生のクエリ文字列

    Returns:
        yarl.URL: 送信先として使用する yarl.URL

    Raises:
        HTTPException: URL 構文が不正な場合
    """

    try:
        encoded_base_url = yarl.URL(request_url)
        if raw_query:
            return yarl.URL(f'{encoded_base_url}?{raw_query}', encoded=True)
        return encoded_base_url
    except ValueError:
        logging.error(f'[DataBroadcastingRouter][BuildProxyTargetURL] Invalid request URL: {request_url}')
        raise HTTPException(
            status_code = status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail = 'Request URL must be http or https URL',
        )


def BuildProxyResponseHeaders(upstream_headers: Mapping[str, str]) -> dict[str, str]:
    """
    上流サーバーのレスポンスヘッダーから転送許可済みのヘッダーだけを抽出し、
    ブラウザで直接開かれた際のスクリプト実行と同一オリジン権限を遮断するセキュリティヘッダーを付与する。

    Args:
        upstream_headers (Mapping[str, str]): 上流サーバーから返却されたレスポンスヘッダー

    Returns:
        dict[str, str]: クライアントへ返すレスポンスヘッダー
    """

    # データ放送ブラウザの動作に必要な上流ヘッダーだけを転送対象として抽出する
    ## aiohttp は同名の複数ヘッダーを個別の項目として返すため、カンマ結合してすべての指示を保持する
    response_headers: dict[str, str] = {}
    seen_header_keys: dict[str, str] = {}
    for key, value in upstream_headers.items():
        lower_key = key.lower()
        if lower_key in ALLOWED_PROXY_RESPONSE_HEADERS:
            if lower_key in seen_header_keys:
                canonical_key = seen_header_keys[lower_key]
                response_headers[canonical_key] = f'{response_headers[canonical_key]}, {value}'
            else:
                seen_header_keys[lower_key] = key
                response_headers[key] = value

    # 仮にブラウザで直接レスポンスが開かれた場合でも同一オリジン上でスクリプトが動作しないようサンドボックス化する
    response_headers['Content-Security-Policy'] = 'sandbox'
    response_headers['X-Content-Type-Options'] = 'nosniff'
    return response_headers


@router.get(
    '/request/{request_url:path}',
    summary = 'データ放送ブラウザ HTTP (GET) リクエストプロキシ API',
    response_description = 'リクエスト URL に対する GET リクエストのレスポンス。',
)
async def BMLBrowserRequestGETProxyAPI(
    request_url: Annotated[str, Path(description='リクエスト URL 。')],
    request: Request,
):
    """
    データ放送ブラウザ (web-bml) のネット接続機能から利用される、HTTP (GET) プロキシ。<br>
    Web ブラウザからの HTTP リクエストには CORS の制限があるため、この API を経由してリクエストを送信する。<br>
    web-bml のネット接続機能専用の API で、web-bml 以外からは利用されない。
    """

    # ブラウザの直接遷移や iframe 埋め込みによるアクセスを拒否する
    RejectBrowserNavigationRequest(request)

    # URLが HTTP または HTTPS URL かのバリデーション
    if not (request_url.startswith("http://") or request_url.startswith("https://")):
        logging.error(f'[DataBroadcastingRouter][BMLBrowserRequestGETProxyAPI] Request URL must be http or https URL: {request_url}')
        raise HTTPException(
            status_code = status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail = 'Request URL must be http or https URL',
        )

    # パスパラメータにはクエリ文字列が含まれないため、元のパーセントエンコードを保ったままクエリ文字列を付け直す
    target_url = BuildProxyTargetURL(request_url, request.url.query)

    logging.debug(f'Request URL: {target_url}')

    headers = {
        'Accept': '*/*',
        'Accept-Language': 'ja',
        'Pragma': 'no-cache',
    }
    allowed_request_headers = ['if-modified-since', 'cache-control']
    for key, value in request.headers.items():
        if key.lower() in allowed_request_headers:
            headers[key] = value

    # 全体の合計時間の上限は設けず、接続確立と受信の無応答だけ従来の httpx 既定と同じ 5 秒でタイムアウトさせる
    # さらにデータ放送からアクセスされるサイトは HTTPS の場合でも証明書が切れていることが日常茶飯事なので、証明書の検証を行わない
    ## 正確には放送波経由で古い規格の HTTPS 証明書が降ってきているらしいが、どのみち実装困難なので証明書の状態は無視する
    # 接続先 (リダイレクト先を含む) は GlobalOnlyResolver と CreateGlobalOnlySocket で検証したグローバル IP だけへ接続する
    async with aiohttp.ClientSession(
        connector = aiohttp.TCPConnector(
            ssl = False,
            use_dns_cache = False,
            resolver = GlobalOnlyResolver(),
            socket_factory = CreateGlobalOnlySocket,
        ),
        headers = {**API_REQUEST_HEADERS, **headers},
        requote_redirect_url = False,
        timeout = aiohttp.ClientTimeout(total=None, sock_connect=5.0, sock_read=5.0),
    ) as session:
        try:
            async with session.get(target_url) as response:
                # レスポンスボディはセッションを閉じる前に読み込み、送信先のステータスコードを維持して返す
                ## データ放送ブラウザはステータスコードを見てコンテンツの動作を分岐するため、送信先のステータスコードを維持する
                return Response(
                    content = await response.read(),
                    status_code = response.status,
                    headers = BuildProxyResponseHeaders(response.headers),
                )
        except HTTPException:
            # 送信先が非グローバルアドレスとして拒否された場合は、そのままエラーを返す
            raise
        except Exception as ex:
            # リクエスト中に例外が発生した場合は、エラーメッセージをログに出力して 500 エラーを返す
            ## HTTP リクエスト自体が DNS 名前解決エラーや接続エラーで失敗した場合に発生する
            logging.error('[DataBroadcastingRouter][BMLBrowserRequestGETProxyAPI] Failed to request:', exc_info=ex)
            raise HTTPException(
                status_code = status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail = f'Failed to request: {ex}',
            )


@router.post(
    '/request/{request_url:path}',
    summary = 'データ放送ブラウザ HTTP (POST) リクエストプロキシ API',
    response_description = 'リクエスト URL に対する POST リクエストのレスポンス。',
    # リクエストボディはデコードせずにそのまま転送するため、FastAPI の Form() ではなく、API ドキュメント向けにスキーマだけを定義する
    openapi_extra = {
        'requestBody': {
            'content': {
                'application/x-www-form-urlencoded': {
                    'schema': {
                        'type': 'object',
                        'properties': {
                            'Denbun': {
                                'type': 'string',
                                'maxLength': 4096,
                                'description': 'データ放送ブラウザからのリクエストボディ (Denbun) 。パーセントエンコードされた状態で 4096 バイトまで。',
                            },
                        },
                    },
                },
            },
        },
    },
)
async def BMLBrowserRequestPOSTProxyAPI(
    request_url: Annotated[str, Path(description='リクエスト URL 。')],
    request: Request,
):
    """
    データ放送ブラウザ (web-bml) のネット接続機能から利用される、HTTP (POST) プロキシ。<br>
    Web ブラウザからの HTTP リクエストには CORS の制限があるため、この API を経由してリクエストを送信する。<br>
    web-bml のネット接続機能専用の API で、web-bml 以外からは利用されない。<br>
    Denbun は仕様書いわく「電文」のことらしく、データ放送ブラウザからの x-www-form-urlencoded 形式の値のキー名は Denbun で固定されている。<br>
    ARIB TR-B14 の規定により、リクエストボディは「Denbun=」と、EUC-JP (C プロファイルでは Shift_JIS) の文字列をパーセントエンコードした値だけで構成される。
    """

    # ブラウザの直接遷移や iframe 埋め込みによるアクセスを拒否する
    RejectBrowserNavigationRequest(request)

    # URLが HTTP または HTTPS URL かのバリデーション
    if not (request_url.startswith("http://") or request_url.startswith("https://")):
        logging.error(f'[DataBroadcastingRouter][BMLBrowserRequestPOSTProxyAPI] Request URL must be http or https URL: {request_url}')
        raise HTTPException(
            status_code = status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail = 'Request URL must be http or https URL',
        )

    # リクエストボディが ARIB TR-B14 で規定された形式かのバリデーション
    ## Denbun の値の文字コードは送信元のコンテンツによって EUC-JP と Shift_JIS のどちらかになり、サーバー側では判別できない
    ## 値をデコードすると文字コードの解釈を誤って内容が壊れるため、リクエストボディはデコードせずにそのまま転送する
    ## 規定どおりにエンコードされたリクエストボディには、Denbun 以外のパラメータや、エンコードされていない & や = は含まれない
    body = await request.body()
    is_too_long = len(body) > len(b'Denbun=') + 4096
    is_denbun_format = re.fullmatch(rb"Denbun=(?:[A-Za-z0-9\-_.!~*'()+]|%[0-9A-Fa-f]{2})*", body) is not None
    if is_too_long is True or is_denbun_format is False:
        logging.error(f'[DataBroadcastingRouter][BMLBrowserRequestPOSTProxyAPI] Request body must be a percent-encoded Denbun parameter: {body!r}')
        raise HTTPException(
            status_code = status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail = 'Request body must be a percent-encoded Denbun parameter',
        )

    # パスパラメータにはクエリ文字列が含まれないため、元のパーセントエンコードを保ったままクエリ文字列を付け直す
    target_url = BuildProxyTargetURL(request_url, request.url.query)

    logging.debug(f'Request URL: {target_url}')
    logging.debug(f'Request body: {body!r}')

    # 全体の合計時間の上限は設けず、接続確立と受信の無応答だけ従来の httpx 既定と同じ 5 秒でタイムアウトさせる
    # さらにデータ放送からアクセスされるサイトは HTTPS の場合でも証明書が切れていることが日常茶飯事なので、証明書の検証を行わない
    ## 正確には放送波経由で古い規格の HTTPS 証明書が降ってきているらしいが、どのみち実装困難なので証明書の状態は無視する
    # 接続先 (リダイレクト先を含む) は GlobalOnlyResolver と CreateGlobalOnlySocket で検証したグローバル IP だけへ接続する
    async with aiohttp.ClientSession(
        connector = aiohttp.TCPConnector(
            ssl = False,
            use_dns_cache = False,
            resolver = GlobalOnlyResolver(),
            socket_factory = CreateGlobalOnlySocket,
        ),
        headers = {
            **API_REQUEST_HEADERS,
            'Accept': '*/*',
            'Pragma': 'no-cache',
            'Content-Type': 'application/x-www-form-urlencoded',
        },
        requote_redirect_url = False,
        timeout = aiohttp.ClientTimeout(total=None, sock_connect=5.0, sock_read=5.0),
    ) as session:
        try:
            async with session.post(target_url, data=body) as response:
                # レスポンスボディはセッションを閉じる前に読み込み、送信先のステータスコードを維持して返す
                ## データ放送ブラウザはステータスコードを見てコンテンツの動作を分岐するため、送信先のステータスコードを維持する
                return Response(
                    content = await response.read(),
                    status_code = response.status,
                    headers = BuildProxyResponseHeaders(response.headers),
                )
        except HTTPException:
            # 送信先が非グローバルアドレスとして拒否された場合は、そのままエラーを返す
            raise
        except Exception as ex:
            # リクエスト中に例外が発生した場合は、エラーメッセージをログに出力して 500 エラーを返す
            ## HTTP リクエスト自体が DNS 名前解決エラーや接続エラーで失敗した場合に発生する
            logging.error('[DataBroadcastingRouter][BMLBrowserRequestPOSTProxyAPI] Failed to request:', exc_info=ex)
            raise HTTPException(
                status_code = status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail = f'Failed to request: {ex}',
            )


@router.get(
    '/internet-status',
    summary = 'データ放送ブラウザネット接続状態確認 API',
    response_description = 'データ放送ブラウザ向けのネット接続状態。',
    response_model = schemas.DataBroadcastingInternetStatus,
)
async def BMLBrowserInternetStatusAPI(
    destination: Annotated[str, Query(description='接続先のホスト名または IP アドレス。')],
    is_icmp: Annotated[bool, Query(description='名前解決の代わりに ICMP (Ping) を使用するかどうか。')] = False,
    timeout_milliseconds: Annotated[int, Query(description='タイムアウト時間 (ミリ秒) 。')] = 3000,
):
    """
    データ放送ブラウザ (web-bml) のネット接続機能から利用される、ネット接続状態確認 API。<br>
    Web ブラウザからの HTTP リクエストには CORS の制限があるため、この API により KonomiTV サーバー側がネットに接続できるかが確認される。<br>
    web-bml のネット接続機能専用の API で、web-bml 以外からは利用されない。
    """

    # 接続先を IPv4 アドレスに名前解決し、名前解決にかかった時間を計測する
    ## ARIB STD-B24 第二編の confirmIPNetwork() では、ICMP を使用しない場合 (confirmType が 0) は、
    ## 名前解決を試行し、その成否で IP ネットワークへの接続の状態を確認すると規定されている
    start = time.time()
    try:
        addresses = await asyncio.wait_for(ResolveHost(destination, family=socket.AF_INET), timeout=timeout_milliseconds / 1000)
    except (socket.gaierror, TimeoutError):
        addresses = []
    resolve_time = time.time() - start

    # 名前解決に失敗した場合や、ループバック・プライベートなどインターネット上にないアドレスに解決された場合は、接続されていないとして返す
    ## データ放送の双方向コンテンツの接続先は放送局のインターネット上のサーバーであるため、LAN 内のアドレスへの接続状態は確認しない
    is_global_destination = len(addresses) > 0
    for address in addresses:
        if address.is_global is False:
            is_global_destination = False
    if is_global_destination is False:
        return schemas.DataBroadcastingInternetStatus(
            success = False,
            ip_address = None,
            response_time_milliseconds = None,
        )
    ip_address = str(addresses[0])

    # ICMP を使用する場合は ping3 ライブラリで ICMP パケットのレスポンス時間を取得
    ## ping3 の ping() は応答かタイムアウトまで処理をブロックするため、イベントループを止めないよう別スレッドで実行する
    if is_icmp is True:
        response_time = await asyncio.to_thread(ping, ip_address, timeout=int(timeout_milliseconds / 1000))
        success = response_time is not None

    # ICMP を使用しない場合は名前解決にかかった時間をレスポンス時間とする
    else:
        response_time = resolve_time
        success = True

    # ミリ秒単位のレスポンス時間
    response_time_milliseconds = int(response_time * 1000) if response_time is not None else None

    return schemas.DataBroadcastingInternetStatus(
        success = success,
        ip_address = ip_address if success else None,
        response_time_milliseconds = response_time_milliseconds,
    )
