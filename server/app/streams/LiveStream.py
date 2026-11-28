
# Type Hints を指定できるように
# ref: https://stackoverflow.com/a/33533514/17124142
from __future__ import annotations

import asyncio
import time
from typing import ClassVar, Literal

from hashids import Hashids

from app import logging
from app.config import Config
from app.constants import LIVE_STREAMING_QUALITY_TYPES
from app.schemas import LiveStreamStatus
from app.streams.LiveEncodingTask import LiveEncodingTask
from app.streams.LivePSIDataArchiver import LivePSIDataArchiver
from app.streams.StreamEncodingOptions import StreamEncodingOptions
from app.utils.edcb.EDCBTuner import EDCBTuner


class LiveStreamClient:
    """ ライブストリームのクライアントを表すクラス """

    def __init__(self, live_stream: LiveStream, client_type: Literal['mpegts']) -> None:
        """
        ライブストリーミングクライアントのインスタンスを初期化する
        LiveStreamClient は LiveStream クラス外から初期化してはいけない
        (必ず LiveStream.connect() で取得した LiveStreamClient を利用すること)

        Args:
            live_stream (LiveStream): クライアントが紐づくライブストリームのインスタンス
            client_type (Literal['mpegts']): クライアントの種別 (mpegts, ll-hls クライアントは廃止された)
        """

        # このクライアントが紐づくライブストリームのインスタンス
        self._live_stream: LiveStream = live_stream

        # クライアント ID
        ## ミリ秒単位のタイムスタンプをもとに、Hashids による10文字のユニーク ID が生成される
        self.client_id: str = 'MPEGTS-' + Hashids(min_length=10).encode(int(time.time() * 1000))

        # クライアントの種別 (mpegts)
        self.client_type: Literal['mpegts'] = client_type

        # ストリームデータが入る Queue
        self._queue: asyncio.Queue[bytes | None] = asyncio.Queue()

        # ストリームデータの最終読み取り時刻のタイミング
        ## 最終読み取り時刻から 10 秒経過したクライアントは LiveStream.writeStreamData() でタイムアウトと判断され、削除される
        ## readStreamData() で Queue からストリームデータを取り出した直後に更新する
        self._stream_data_read_at: float = time.time()

        # Queue にストリームデータが届くのを待機しているかどうか
        ## readStreamData() で Queue の読み取りを待機している間だけ True になり、LiveStream.writeStreamData() のタイムアウト判定で参照される
        ## 待機中のクライアントは送信先の読み取りが滞っているのではなく、チューナーやエンコーダーの出力を待っているだけなので、タイムアウトの対象から外す
        self._is_waiting_stream_data: bool = False


    @property
    def stream_data_read_at(self) -> float:
        """ ストリームデータの最終読み取り時刻のタイミング (読み取り専用) """
        return self._stream_data_read_at


    @property
    def is_waiting_stream_data(self) -> bool:
        """ Queue にストリームデータが届くのを待機しているかどうか (読み取り専用) """
        return self._is_waiting_stream_data


    async def readStreamData(self) -> bytes | None:
        """
        自分自身の Queue からストリームデータを読み取って返す
        Queue 内のストリームデータは writeStreamData() で書き込まれたもの

        Args:
            client (LiveStreamClient): ライブストリームクライアントのインスタンス

        Returns:
            bytes | None: ストリームデータ (エンコードタスクが終了した場合は None が返る)
        """

        # mpegts クライアント以外では実行しない
        if self.client_type != 'mpegts':
            return None

        # Queue から読み取ったストリームデータを返す
        ## Queue の読み取りは書き込まれるまでブロックするため、待機中はタイムアウトの対象から外し、取り出した直後に最終読み取り時刻を更新する
        ## 待機を始めた時刻を最終読み取り時刻にすると、チューナーやエンコーダーの起動に 10 秒以上かかったときに、
        ## 最初のストリームデータを書き込んだ時点でタイムアウトと判断され、視聴を始めたばかりのクライアントが削除されてしまう
        self._is_waiting_stream_data = True
        try:
            stream_data = await self._queue.get()
            self._stream_data_read_at = time.time()
            return stream_data
        except TypeError:
            return None
        finally:
            # 接続の切断によるキャンセルで待機を終えた場合も、待機中の状態を解除する
            self._is_waiting_stream_data = False


    def writeStreamData(self, stream_data: bytes | None) -> None:
        """
        自分自身の Queue にストリームデータを書き込む
        Queue 内のストリームデータは readStreamData() で読み取られる

        Args:
            stream_data (bytes): 書き込むストリームデータ (エンコードタスクが終了した場合は None を渡す)
        """

        # mpegts クライアント以外では実行しない
        if self.client_type != 'mpegts':
            return None

        # Queue にストリームデータを書き込む
        self._queue.put_nowait(stream_data)


class LiveStream:
    """ ライブストリームを管理するクラス """

    # ライブストリームのインスタンスが入る、ライブストリーム ID をキーとした辞書
    # この辞書にライブストリームに関する全てのデータが格納されている
    __instances: ClassVar[dict[str, LiveStream]] = {}


    # 必ずライブストリーム ID ごとに1つのインスタンスになるように (Singleton)
    def __new__(
        cls,
        display_channel_id: str,
        quality: LIVE_STREAMING_QUALITY_TYPES,
        encoding_options: StreamEncodingOptions | None = None,
    ) -> LiveStream:

        # まだ同じライブストリーム ID のインスタンスがないときだけ、インスタンスを生成する
        # (チャンネル ID)-(映像の品質)-(追加エンコードオプション) で一意な ID になる
        if encoding_options is None:
            encoding_options = StreamEncodingOptions()
        live_stream_id = f'{display_channel_id}-{quality}{encoding_options.buildSuffix()}'
        if live_stream_id not in cls.__instances:

            # 新しいライブストリームのインスタンスを生成する
            instance = super().__new__(cls)

            # ライブストリーム ID を設定
            instance.live_stream_id = live_stream_id

            # チャンネル ID と映像の品質を設定
            instance.display_channel_id = display_channel_id
            instance.quality = quality
            instance.encoding_options = encoding_options

            # ライブストリームクライアントが入るリスト
            ## クライアントの接続が切断された場合、このリストからも削除される
            ## したがって、クライアントの数はこのリストの長さで求められる
            instance._clients = []

            # ストリームのステータス
            ## Offline, Standby, ONAir, Idling, Restart のいずれか
            instance._status = 'Offline'

            # ストリームのステータス詳細
            instance._detail = 'ライブストリームは Offline です。'

            # ストリームの開始時刻
            instance._started_at = 0

            # ストリームのステータスの最終更新時刻のタイムスタンプ
            instance._updated_at = 0

            # ストリームデータの最終書き込み時刻のタイムスタンプ
            ## 最終書き込み時刻が 5 秒 (ONAir 時) 20 秒 (Standby 時) 以上更新されていない場合は、
            ## エンコーダーがフリーズしたものとみなしてエンコードタスクを再起動する
            instance._stream_data_written_at = 0

            # 実行中の LiveEncodingTask のタスクへの参照
            ## ライブ再生では LiveEncodingTask.run() 自体が再起動制御まで内包しており、
            ## self._live_encoding_task_ref.cancel() は停止が間に合わなかった場合の保険としての非同期タスクキャンセルなので、
            ## VideoStream と異なり LiveEncodingTask インスタンス自体の参照は保持しない設計としている
            # ref: https://docs.astral.sh/ruff/rules/asyncio-dangling-task/
            instance._live_encoding_task_ref = None
            # 終了待機がタイムアウトした古い LiveEncodingTask のタスクへの参照
            # イベントループ上の Task は弱参照で管理されるため、自然終了するまでここで強参照を保持する
            instance._detached_live_encoding_task_refs = set()

            # PSI/SI データアーカイバーのインスタンス
            ## LiveStreamsRouter からアクセスする必要があるためここに設置している
            instance.psi_data_archiver = None

            # EDCB バックエンドのチューナーインスタンス
            ## Mirakurun バックエンドを使っている場合は None のまま
            instance.tuner = None

            # チューナー再利用時の排他ロック
            ## チューナー再利用の競合を避けるため、LiveStream ごとにロックを持つ
            instance._tuner_lock = asyncio.Lock()

            # 生成したインスタンスを登録する
            cls.__instances[live_stream_id] = instance

        # 登録されているインスタンスを返す
        return cls.__instances[live_stream_id]


    def __init__(
        self,
        display_channel_id: str,
        quality: LIVE_STREAMING_QUALITY_TYPES,
        encoding_options: StreamEncodingOptions | None = None,
    ) -> None:
        """
        ライブストリームのインスタンスを取得する

        Args:
            display_channel_id (str): チャンネルID
            quality (LIVE_STREAMING_QUALITY_TYPES): 映像の品質 (original, 1080p-60fps ~ 240p)
            encoding_options (StreamEncodingOptions | None): ベース画質に追加するエンコードオプション
        """

        # インスタンス変数の型ヒントを定義
        # Singleton のためインスタンスの生成は __new__() で行うが、__init__() も定義しておかないと補完がうまく効かない
        self.live_stream_id: str
        self.display_channel_id: str
        self.quality: LIVE_STREAMING_QUALITY_TYPES
        self.encoding_options: StreamEncodingOptions
        self._clients: list[LiveStreamClient]
        self._status: Literal['Offline', 'Standby', 'ONAir', 'Idling', 'Restart']
        self._detail: str
        self._started_at: float
        self._updated_at: float
        self._stream_data_written_at: float
        self._live_encoding_task_ref: asyncio.Task[None] | None
        self._detached_live_encoding_task_refs: set[asyncio.Task[None]]
        self.psi_data_archiver: LivePSIDataArchiver | None
        self.tuner: EDCBTuner | None
        self._tuner_lock: asyncio.Lock


    @property
    def log_prefix(self) -> str:
        """
        ログのプレフィックス
        """

        return f'[Live: {self.live_stream_id}]'


    def __registerLiveEncodingTaskRef(self, live_encoding_task_ref: asyncio.Task[None]) -> None:
        """
        LiveEncodingTask の完了時に不要な参照を解放するコールバックを登録する

        Args:
            live_encoding_task_ref (asyncio.Task[None]): 参照管理対象の LiveEncodingTask
        """

        def OnLiveEncodingTaskDone(done_task: asyncio.Task[None]) -> None:
            self._detached_live_encoding_task_refs.discard(done_task)
            # 現在実行中の LiveEncodingTask のタスクが終了待機を打ち切ったタスクだった場合は、その参照を None にする
            if self._live_encoding_task_ref == done_task:
                self._live_encoding_task_ref = None

        live_encoding_task_ref.add_done_callback(OnLiveEncodingTaskDone)


    def __detachLiveEncodingTaskRef(self, live_encoding_task_ref: asyncio.Task[None]) -> None:
        """
        終了待機を打ち切った LiveEncodingTask のタスクへの参照を保持する

        Args:
            live_encoding_task_ref (asyncio.Task[None]): 自然終了待ちに移行する LiveEncodingTask
        """

        # すでに完了済みのタスクなら done callback 側で参照は解放済みなので、保持し直す必要はない
        if live_encoding_task_ref.done() is True:
            return

        # 終了待機を打ち切った LiveEncodingTask のタスクへの参照を保持する
        self._detached_live_encoding_task_refs.add(live_encoding_task_ref)


    @classmethod
    def getAllLiveStreams(cls) -> list[LiveStream]:
        """
        全てのライブストリームのインスタンスを取得する

        Returns:
            list[LiveStream]: ライブストリームのインスタンスの入ったリスト
        """

        # __instances 辞書を values() で値だけのリストにしたものを返す
        return list(cls.__instances.values())


    @classmethod
    def getONAirLiveStreams(cls) -> list[LiveStream]:
        """
        現在 ONAir 状態のライブストリームのインスタンスを取得する

        Returns:
            list[LiveStream]: 現在 ONAir 状態のライブストリームのインスタンスのリスト
        """

        result: list[LiveStream] = []

        # 現在 ONAir 状態のライブストリームに絞り込む
        for live_stream in LiveStream.getAllLiveStreams():
            if live_stream.getStatus().status == 'ONAir':
                result.append(live_stream)

        return result


    @classmethod
    def getIdlingLiveStreams(cls) -> list[LiveStream]:
        """
        現在 Idling 状態のライブストリームのインスタンスを取得する

        Returns:
            list[LiveStream]: 現在 Idling 状態のライブストリームのインスタンスのリスト
        """

        result: list[LiveStream] = []

        # 現在 Idling 状態のライブストリームに絞り込む
        for live_stream in LiveStream.getAllLiveStreams():
            if live_stream.getStatus().status == 'Idling':
                result.append(live_stream)

        return result


    @classmethod
    def getViewerCount(cls, display_channel_id: str) -> int:
        """
        指定されたチャンネルのライブストリームの現在の視聴者数を取得する

        Args:
            display_channel_id (str): チャンネルID

        Returns:
            int: 視聴者数
        """

        # 指定されたチャンネル ID に紐づくライブストリームを探して視聴者数を集計
        viewer_count = 0
        for live_stream in LiveStream.getAllLiveStreams():
            if live_stream.display_channel_id == display_channel_id:
                viewer_count += live_stream.getStatus().client_count

        return viewer_count


    def startLiveEncodingTask(self, live_encoding_task: LiveEncodingTask) -> None:
        """
        LiveEncodingTask を非同期で実行し、現在実行中のエンコードタスクとして参照を保持する

        Args:
            live_encoding_task (LiveEncodingTask): 実行する LiveEncodingTask のインスタンス
        """

        # 差し替え前のタスクがまだ終了していない場合は、完了時に解放されるよう退避セットへ強参照を移す
        if self._live_encoding_task_ref is not None and self._live_encoding_task_ref.done() is False:
            self.__detachLiveEncodingTaskRef(self._live_encoding_task_ref)

        # エンコードタスクを非同期で実行し、現在実行中のエンコードタスクとして登録する
        ## エンコードタスク自身が再起動 (Restart) する際もここを経由させることで、
        ## 再起動後のタスクも connect() からのキャンセル・終了待機の対象として正しく追跡できる
        self._live_encoding_task_ref = asyncio.create_task(live_encoding_task.run())
        self.__registerLiveEncodingTaskRef(self._live_encoding_task_ref)


    async def connect(self, client_type: Literal['mpegts']) -> LiveStreamClient:
        """
        ライブストリームに接続して、新しくライブストリームに登録されたクライアントを返す
        この時点でライブストリームが Offline ならば、新たにエンコードタスクが起動される

        Args:
            client_type (Literal['mpegts']): クライアントの種別 (mpegts, ll-hls クライアントは廃止された)

        Returns:
            LiveStreamClient: ライブストリームクライアントのインスタンス
        """

        # ***** ステータスの切り替え *****

        current_status = self._status
        should_start_task: bool = False

        # ライブストリームが Offline な場合、新たにエンコードタスクを起動する
        if current_status == 'Offline':

            # ステータスを Standby に設定
            # 現在 Idling 状態のライブストリームを探す前に設定しないと多重に LiveEncodingTask が起動しかねず、重篤な不具合につながる
            async with self._tuner_lock:
                if self._status == 'Offline':
                    self.setStatus('Standby', 'エンコードタスクを起動しています…')
                    should_start_task = True

            # 一般にチューナーリソースは無尽蔵にあるわけではないので、現在 Idling（=つまり誰も見ていない）ライブストリームがあるのなら
            # それを Offline にしてチューナーリソースを解放し、新しいライブストリームがチューナーを使えるようにする
            ## EDCB バックエンドの場合はチューナーインスタンスを直接移譲して再利用できるため、より高度なチューナー再利用ロジックを実行する
            ## Mirakurun バックエンドの場合はチューナー管理が Mirakurun/mirakc 側で行われるため、
            ## Idling ストリームを Offline にしてチューナーを解放するだけでよい (チューナーインスタンスの移譲は不要)
            is_edcb_backend = (
                Config().general.backend == 'EDCB' and
                Config().general.always_receive_tv_from_mirakurun is False
            )

            # EDCB バックエンドの場合は、再利用できるチューナーがあれば取得しておく
            if should_start_task is True and is_edcb_backend is True:

                # チューナー再利用の対象になりうる Standby / ONAir / Idling のストリームを探す
                # (クライアントが 0 のもののみを対象にする)
                ## Idling への移行は非同期で遅れて発生するため、短時間リトライする
                for _ in range(15):
                    found_reusable_tuner = False
                    should_wait_next_retry = False

                    for live_stream in LiveStream.getAllLiveStreams():
                        # 自分自身は対象外
                        if live_stream is self:
                            continue

                        # ステータスを取得
                        async with live_stream._tuner_lock:
                            live_stream_status = live_stream.getStatus()

                        # クライアントが接続されている場合は対象外
                        # ただし Standby 状態のストリームはまだクライアントに有意なデータを配信していないため、
                        # client_count に関係なくチューナー再利用の対象にする (disconnectAll() で安全に切断できる)
                        if live_stream_status.client_count != 0 and live_stream_status.status != 'Standby':
                            # 近いタイミングで Idling に遷移する可能性があるため、リトライ対象とする
                            if (live_stream_status.status == 'ONAir' or
                                live_stream_status.status == 'Idling'):
                                should_wait_next_retry = True
                            continue

                        # Standby / ONAir / Idling 状態でない場合は対象外
                        if live_stream_status.status not in ('Standby', 'ONAir', 'Idling'):
                            continue

                        # チューナーが割り当てられていない場合は対象外
                        if live_stream.tuner is None:
                            continue

                        # チューナーが既にキャンセル中の場合は対象外
                        if live_stream.tuner.getState() == 'Cancelling':
                            continue

                        # チューナー再利用のため、チューナー状態をキャンセル中に切り替える
                        live_stream.tuner.setState('Cancelling')

                        # ステータスを Offline に設定
                        live_stream.setStatus('Offline', '新しいライブストリームが開始されたため、チューナーリソースを再利用します。')

                        # すべての視聴中クライアントのライブストリームへの接続を切断する
                        live_stream.disconnectAll()

                        # PSI/SI データアーカイバーを終了・破棄する
                        if live_stream.psi_data_archiver is not None:
                            live_stream.psi_data_archiver.destroy()
                            live_stream.psi_data_archiver = None

                        # チューナーとのストリーミング接続を明示的に閉じる
                        await live_stream.tuner.disconnect(live_stream.live_stream_id)

                        # チューナーの制御権限を移譲する
                        if live_stream.tuner.handoff(live_stream.live_stream_id, self.live_stream_id) is False:
                            continue

                        # 実行中のタスクがあればキャンセルする
                        if live_stream._live_encoding_task_ref is not None:
                            old_live_encoding_task = live_stream._live_encoding_task_ref
                            old_live_encoding_task.cancel()

                            # タスクの完了を最大 10 秒待つ
                            ## エンコーダープロセスの kill とバックグラウンドタスクの完了を含め、通常は 0.5 秒程度で完了する
                            ## EDCB との通信ハングなどで無期限にブロックされることを防ぐためにタイムアウトを設ける
                            ## asyncio.wait() はタスクの状態を変更しないため、タイムアウトしても旧タスクは自然終了を続ける
                            done, _ = await asyncio.wait(
                                {old_live_encoding_task},
                                timeout=10.0,
                            )
                            if not done:
                                live_stream.__detachLiveEncodingTaskRef(old_live_encoding_task)
                                logging.warning(f'{live_stream.log_prefix} Encoding task cleanup did not complete within 10 seconds.')

                            if live_stream._live_encoding_task_ref == old_live_encoding_task:
                                live_stream._live_encoding_task_ref = None

                        # チューナーインスタンスを移譲する
                        self.tuner = live_stream.tuner
                        live_stream.tuner = None
                        found_reusable_tuner = True
                        break

                    if found_reusable_tuner is True:
                        break
                    if should_wait_next_retry is False:
                        break

                    await asyncio.sleep(0.1)

            # Mirakurun バックエンドの場合は、現在 Idling 状態のライブストリームを Offline にしてチューナーリソースを解放する
            ## Mirakurun バックエンドではチューナーインスタンスの直接移譲はできないため、
            ## Idling ストリームを Offline にして Controller の自然終了 → Reader 内での HTTP セッション切断を通じて
            ## Mirakurun/mirakc 側でチューナーが解放されるのを待つ形になる
            elif should_start_task is True and is_edcb_backend is False:

                # 画質切り替えなどタイミングの問題で Idling なストリームがない事もあるので、リトライする
                ## ONAir (client_count == 0) のストリームが存在する場合、近いタイミングで Idling に遷移する可能性があるため
                for _ in range(15):

                    # 現在 Idling 状態のライブストリームがあれば
                    idling_live_streams = self.getIdlingLiveStreams()
                    if len(idling_live_streams) > 0:
                        # チューナーリソースを解放する
                        idling_live_streams[0].setStatus('Offline', '新しいライブストリームが開始されたため、チューナーリソースを解放しました。')
                        break

                    # 現在 ONAir 状態のライブストリームがなく、リトライしたところで Idling なライブストリームが取得できる見込みがない
                    if len(self.getONAirLiveStreams()) == 0:
                        break

                    await asyncio.sleep(0.1)

            # エンコードタスクを非同期で実行
            if should_start_task is True:
                self.startLiveEncodingTask(LiveEncodingTask(self))

        # ***** クライアントの登録 *****

        # ライブストリームクライアントのインスタンスを生成・登録する
        async with self._tuner_lock:
            client = LiveStreamClient(self, client_type)
            self._clients.append(client)
            logging.info(f'{self.log_prefix} Client Connected. Client ID: {client.client_id}')

        # ***** アイドリングからの復帰 *****

        # ライブストリームが Idling 状態な場合、ONAir 状態に戻す（アイドリングから復帰）
        if current_status == 'Idling':
            self.setStatus('ONAir', 'ライブストリームは ONAir です。')

        # ライブストリームクライアントのインスタンスを返す
        return client


    def disconnect(self, client: LiveStreamClient) -> None:
        """
        指定されたクライアントのライブストリームへの接続を切断する
        このメソッドを実行すると LiveStreamClient インスタンスはライブストリームのクライアントリストから削除され、それ以降機能しなくなる
        LiveStreamClient を使い終わったら必ず呼び出すこと (さもなければ誰も見てないのに視聴中扱いでエンコードタスクが実行され続けてしまう)

        Args:
            client (LiveStreamClient): ライブストリームクライアントのインスタンス
        """

        # 指定されたライブストリームクライアントを削除する
        ## すでにタイムアウトなどで削除されていたら何もしない
        try:
            self._clients.remove(client)
            logging.info(f'{self.log_prefix} Client Disconnected. Client ID: {client.client_id}')
        except ValueError:
            pass
        del client


    def disconnectAll(self) -> None:
        """
        すべてのクライアントのライブストリームへの接続を切断する
        disconnect() とは違い、LiveStreamClient の操作元ではなくエンコードタスク側から操作することを想定している
        """

        # すべてのクライアントの接続を切断する
        ## disconnect() がクライアントをリストから削除するため、リストのコピーに対してループする
        ## 元のリストに対してループすると、1台おきにクライアントが飛ばされ、接続切断が通知されなくなる
        for client in self._clients.copy():
            # mpegts クライアントのみ、Queue に None を追加して接続切断を通知する
            if client.client_type == 'mpegts':
                client.writeStreamData(None)
            self.disconnect(client)
            del client

        # 念のためクライアントが入るリストを空にする
        self._clients = []


    def getStatus(self) -> LiveStreamStatus:
        """
        ライブストリームのステータスを取得する

        Returns:
            LiveStreamStatus: ライブストリームのステータス
        """

        return LiveStreamStatus(
            status = self._status,  # ライブストリームの現在のステータス
            detail = self._detail,  # ライブストリームの現在のステータスの詳細情報
            started_at = self._started_at,  # ライブストリームが開始された (ステータスが Offline or Restart → Standby に移行した) 時刻
            updated_at = self._updated_at,  # ライブストリームのステータスが最後に更新された時刻
            client_count = len(self._clients),  # ライブストリームに接続中のクライアント数
        )


    def setStatus(self, status: Literal['Offline', 'Standby', 'ONAir', 'Idling', 'Restart'], detail: str, quiet: bool = False) -> bool:
        """
        ライブストリームのステータスを設定する

        Args:
            status (Literal['Offline', 'Standby', 'ONAir', 'Idling', 'Restart']): ライブストリームのステータス
            detail (str): ステータスの詳細
            quiet (bool): ステータス設定のログを出力するかどうか

        Returns:
            bool: ステータスが更新されたかどうか (更新が実際には行われなかった場合は False を返す)
        """

        # ステータスも詳細も現在の状態と重複しているなら、更新を行わない（同じ内容のイベントが複数発生するのを防ぐ）
        if self._status == status and self._detail == detail:
            return False

        # ステータスが Offline or Restart かつ現在の状態と重複している場合は、更新を行わない
        ## Offline や Restart は Standby に移行しない限り同じステータスで詳細が変化することはありえないので、
        ## ステータス詳細が上書きできてしまう状態は不適切
        ## ただ LiveEncodingTask で非同期的にステータスをセットしている関係で上書きしてしまう可能性があるため、ここで上書きを防ぐ
        if (status == 'Offline' or status == 'Restart') and status == self._status:
            return False

        # ステータスは Offline から Restart に移行してはならない
        if self._status == 'Offline' and status == 'Restart':
            return False

        # ストリーム開始 (Offline or Restart → Standby) 時、started_at と stream_data_written_at を更新する
        # ここで更新しておかないと、いつまで経っても初期化時の古いタイムスタンプが使われてしまう
        if ((self._status == 'Offline' or self._status == 'Restart') and status == 'Standby'):
            self._started_at = time.time()
            self._stream_data_written_at = time.time()

        # ステータス変更のログを出力
        if quiet is False:
            logging.info(f'{self.log_prefix} [Status: {status}] {detail}')

        # ストリーム起動完了時 (Standby → ONAir) 時のみ、ストリームの起動にかかった時間も出力
        if self._status == 'Standby' and status == 'ONAir':
            logging.info(f'{self.log_prefix} Startup complete. ({round(time.time() - self._started_at, 2)} sec)')

        # ログ出力を待ってからステータスと詳細をライブストリームにセット
        self._status = status
        self._detail = detail

        # 最終更新のタイムスタンプを更新
        self._updated_at = time.time()

        # チューナーインスタンスが存在する場合 (= EDCB バックエンド利用時) のみ
        if self.tuner is not None:

            # Idling への切り替え時、チューナーをアンロックして再利用できるように
            if self._status == 'Idling':
                self.tuner.unlock(self.live_stream_id)

            # ONAir への切り替え（復帰）時、再びチューナーをロックして制御を横取りされないように
            if self._status == 'ONAir':
                self.tuner.lock(self.live_stream_id)

        return True


    def getStreamDataWrittenAt(self) -> float:
        """
        ストリームデータの最終書き込み時刻を取得する

        Returns:
            float: ストリームデータの最終書き込み時刻
        """

        return self._stream_data_written_at


    def writeStreamData(self, stream_data: bytes) -> None:
        """
        接続している全ての mpegts クライアントの Queue にストリームデータを書き込む
        同時にストリームデータの最終書き込み時刻を更新し、クライアントがタイムアウトしていたら削除する

        Args:
            stream_data (bytes): 書き込むストリームデータ
        """

        # ストリームデータの書き込み時刻
        now = time.time()

        # 接続している全てのクライアントの Queue にストリームデータを書き込む
        ## ループの中でタイムアウトしたクライアントをリストから削除するため、リストのコピーに対してループする
        ## 元のリストに対してループすると、削除したクライアントの次のクライアントが飛ばされ、ストリームデータが書き込まれなくなる
        for client in self._clients.copy():

            # タイムアウト秒数は 10 秒
            timeout = 10

            # Queue の読み取りを待機していないのに、最終読み取り時刻を指定秒数過ぎたクライアントはタイムアウトと判断し、クライアントを削除する
            ## 主にネットワークが切断され、送信先がストリームデータを受け取れなくなった場合に発生する
            ## Queue の読み取りを待機しているクライアントは、ストリームデータが届くのを待っているだけなので、タイムアウトの対象から外す
            if client.is_waiting_stream_data is False and now - client.stream_data_read_at > timeout:
                self._clients.remove(client)
                logging.info(f'{self.log_prefix} Client Disconnected (Timeout). Client ID: {client.client_id}')

                # mpegts クライアントのみ、Queue に None を追加して接続切断を通知する
                ## 通知しないと、ネットワークが復帰して溜まったストリームデータを読み終えた後も、Queue の読み取りを待機し続けてしまう
                if client.client_type == 'mpegts':
                    client.writeStreamData(None)
                del client
                continue

            # ストリームデータを書き込む (クライアント種別が mpegts の場合のみ)
            if client.client_type == 'mpegts':
                client.writeStreamData(stream_data)

        # ストリームデータが空でなければ、最終書き込み時刻を更新
        if stream_data != b'':
            self._stream_data_written_at = now
