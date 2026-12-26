
import hashlib
import json
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar, Literal, cast

import typer
from ariblib.packet import TransportStreamFile
from biim.mpeg2ts import ts
from pydantic import BaseModel, field_validator
from rich import print

from app import logging, schemas
from app.config import Config, LoadConfig
from app.constants import JST, LIBRARY_PATH
from app.metadata.TSInfoAnalyzer import TSInfoAnalyzer
from app.utils import ClosestMultiple
from app.utils.TSInformation import TSInformation
from app.utils.TSKeyFrameSeeker import TSKeyFrameSeeker, TSStreamInfo


class FFprobeExecutionError(RuntimeError):
    """解析対象外ではなく、FFprobe の実行に失敗したことを示す。"""


class FFprobeFormat(BaseModel):
    """FFprobe から返される format セクションの情報"""
    format_name: str  # 必須 - "mpegts", "mp4" など
    duration: str | None = None  # オプショナル - 秒数の文字列、TS ファイルでは稀に取得できない場合がある
    size: str | None = None
    bit_rate: str | None = None

    @field_validator('format_name')
    @classmethod
    def validate_container_format(cls, format_name: str) -> str:
        """サポートされているコンテナ形式かを検証"""
        # H.264/H.265 + AAC が入った映像のみサポート
        if format_name == 'mpegts' or 'mp4' in format_name:
            return format_name
        else:
            raise ValueError(f'Unsupported container format: {format_name}')

class FFprobeVideoStream(BaseModel):
    """FFprobe から返される映像ストリームの情報"""
    index: int
    codec_type: Literal['video']  # 必須 - "video" 固定
    codec_name: str  # 必須 - "mpeg2video", "h264", "hevc" など
    duration: float | None = None  # オプショナル - 映像の長さ（秒）（部分解析時はパイプ渡しのため取得できない）
    profile: str | None = None  # オプショナル - "High@L4.0", "Main@L3.1" など
    width: int  # 必須 - 映像幅
    height: int  # 必須 - 映像高さ
    avg_frame_rate: str  # 必須 - "30000/1001", "30/1" など分数形式
    r_frame_rate: str  # 必須 - "30000/1001", "30/1" など分数形式
    field_order: str | None = None  # オプショナル - "progressive", "tt", "bb" など
    ts_packetsize: str | None = None  # オプショナル - TS パケットサイズ ("188" / "192" / "204")

    @field_validator('codec_name')
    @classmethod
    def validate_video_codec(cls, codec_name: str) -> str:
        """サポートされている映像コーデックかを検証"""
        supported_codecs = ['mpeg2video', 'h264', 'hevc']
        if codec_name not in supported_codecs:
            raise ValueError(f'Unsupported video codec: {codec_name}')
        return codec_name

    @field_validator('width', 'height')
    @classmethod
    def validate_resolution(cls, resolution: int) -> int:
        """解像度が有効な値かを検証"""
        if resolution <= 0:
            raise ValueError(f'Invalid resolution: {resolution}')
        return resolution

    @field_validator('avg_frame_rate', 'r_frame_rate')
    @classmethod
    def validate_frame_rate(cls, frame_rate: str) -> str:
        """フレームレートが有効な形式かを検証"""
        if not frame_rate or frame_rate == '0/0':
            raise ValueError(f'Invalid frame rate: {frame_rate}')
        return frame_rate

class FFprobeAudioStream(BaseModel):
    """FFprobe から返される音声ストリームの情報"""
    index: int
    codec_type: Literal['audio']  # 必須 - "audio" 固定
    codec_name: str  # 必須 - "aac" など
    duration: float | None = None  # オプショナル - 音声の長さ（秒）（部分解析時はパイプ渡しのため取得できない）
    profile: str | None = None  # オプショナル - "LC", "HE-AAC" など
    channels: int  # 必須 - 1, 2, 6 など
    sample_rate: str  # 必須 - "48000" など文字列形式
    ts_packetsize: str | None = None  # オプショナル - TS パケットサイズ ("188" / "192" / "204")

    @field_validator('codec_name')
    @classmethod
    def validate_audio_codec(cls, codec_name: str) -> str:
        """サポートされている音声コーデックかを検証"""
        supported_codecs = ['aac']
        if codec_name not in supported_codecs:
            raise ValueError(f'Unsupported audio codec: {codec_name}')
        return codec_name

    @field_validator('channels')
    @classmethod
    def validate_channels(cls, channels: int) -> int:
        """サポートされているチャンネル数かを検証"""
        supported_channels = [1, 2, 6]
        if channels not in supported_channels:
            raise ValueError(f'Unsupported channel count: {channels}')
        return channels

    @field_validator('sample_rate')
    @classmethod
    def validate_sample_rate(cls, sample_rate: str) -> str:
        """サンプルレートが有効な値かを検証"""
        try:
            rate = int(sample_rate)
            if rate <= 0:
                raise ValueError(f'Invalid sample rate: {sample_rate}')
        except ValueError:
            raise ValueError(f'Invalid sample rate format: {sample_rate}')
        return sample_rate

class FFprobeOtherStream(BaseModel):
    """FFprobe から返される映像・音声以外のストリームの情報"""
    index: int
    codec_type: str = 'unknown'  # オプショナル - "subtitle", "data", そのほか未知のもの
    codec_name: str = 'unknown'  # オプショナル - "arib_caption", "bin_data", そのほか未知のもの
    ts_packetsize: str | None = None  # オプショナル - TS パケットサイズ ("188" / "192" / "204")

class FFprobeProgram(BaseModel):
    """FFprobe から返される program セクションの情報"""
    program_id: int | None = None
    program_num: int | None = None
    nb_streams: int | None = None
    pmt_pid: int | None = None
    pcr_pid: int | None = None

class FFprobeResult(BaseModel):
    """FFprobe から返される JSON 全体の情報"""
    format: FFprobeFormat
    streams: list[FFprobeVideoStream | FFprobeAudioStream | FFprobeOtherStream] = []
    programs: list[FFprobeProgram] = []

    def getVideoStreams(self) -> list[FFprobeVideoStream]:
        """映像ストリームのみを抽出してバリデーション"""
        video_streams = []
        for stream in self.streams:
            # 厳密に FFprobeVideoStream 型のみを許可する（詳細情報を取得できない場合は FFprobeOtherStream になる）
            if isinstance(stream, FFprobeVideoStream):
                try:
                    video_streams.append(stream)
                except Exception as ex:
                    logging.warning('Invalid video stream data:', exc_info=ex)
        return video_streams

    def getAudioStreams(self) -> list[FFprobeAudioStream]:
        """音声ストリームのみを抽出してバリデーション"""
        audio_streams = []
        for stream in self.streams:
            # 厳密に FFprobeAudioStream 型のみを許可する（詳細情報を取得できない場合は FFprobeOtherStream になる）
            if isinstance(stream, FFprobeAudioStream):
                try:
                    audio_streams.append(stream)
                except Exception as ex:
                    logging.warning('Invalid audio stream data:', exc_info=ex)
        return audio_streams

class FFprobeSampleResult(BaseModel):
    """FFprobe のサンプル解析から返される情報（映像・音声のみ）"""
    streams: list[FFprobeVideoStream | FFprobeAudioStream | FFprobeOtherStream] = []

    def getVideoStreams(self) -> list[FFprobeVideoStream]:
        """映像ストリームのみを抽出してバリデーション"""
        video_streams = []
        for stream in self.streams:
            # 厳密に FFprobeVideoStream 型のみを許可する（詳細情報を取得できない場合は FFprobeOtherStream になる）
            if isinstance(stream, FFprobeVideoStream):
                try:
                    video_streams.append(stream)
                except Exception as ex:
                    logging.warning('Invalid video stream data:', exc_info=ex)
        return video_streams

    def getAudioStreams(self) -> list[FFprobeAudioStream]:
        """音声ストリームのみを抽出してバリデーション"""
        audio_streams = []
        for stream in self.streams:
            # 厳密に FFprobeAudioStream 型のみを許可する（詳細情報を取得できない場合は FFprobeOtherStream になる）
            if isinstance(stream, FFprobeAudioStream):
                try:
                    audio_streams.append(stream)
                except Exception as ex:
                    logging.warning('Invalid audio stream data:', exc_info=ex)
        return audio_streams


class MetadataAnalyzer:
    """
    録画ファイルのメタデータを解析するクラス
    app.metadata モジュール内の各クラスを統括し、録画ファイルから取り出せるだけのメタデータを取り出す
    """

    # FFprobe が VPS/SPS/PPS を確実に読み込めるよう解析対象の尺とサイズを拡張する
    FFPROBE_ANALYZE_DURATION_US: ClassVar[str] = str(30 * 1_000_000)
    FFPROBE_PROBESIZE: ClassVar[str] = '80M'
    # TS の映像ストリーム変化検出で、各サンプル位置から読み込む最大バイト数
    ## 末尾サンプルでも同じ値を使い、割合指定だけでは短くなりやすい小さめの録画でも PMT を拾える範囲を確保する
    MAX_STREAM_SCAN_BYTES: ClassVar[int] = 8 * 1024 * 1024

    def __init__(self, recorded_file_path: Path) -> None:
        """
        録画ファイルのメタデータを解析するクラスを初期化する

        Args:
            recorded_file_path (Path): 録画ファイルのパス
        """

        self.recorded_file_path = recorded_file_path


    def analyze(self) -> schemas.RecordedProgram | None:
        """
        録画ファイル内のメタデータを解析する
        このメソッドは同期的なため、非同期メソッドから実行する際は asyncio.to_thread() または ProcessPoolExecutor で実行すること

        Returns:
            schemas.RecordedProgram | None: 録画番組情報（中に録画ファイル情報・チャンネル情報が含まれる）を表すモデル
                (KonomiTV で再生可能なファイルではない場合は None が返される)
        """

        def ParseFPS(fps_string: str | None) -> float | None:
            """
            FFprobe から返されるフレームレート文字列をパースして float に変換する

            Args:
                fps_string (str | None): "30000/1001", "30/1" などの分数形式の文字列

            Returns:
                float | None: パースされたフレームレート、失敗時は None
            """
            if fps_string is None:
                return None
            if '/' in fps_string:
                try:
                    num, den = fps_string.split('/')
                    if float(den) == 0.0:
                        return None
                    return round(float(num) / float(den), 2)
                except Exception:
                    return None
            try:
                return round(float(fps_string), 2)
            except Exception:
                return None

        # もし Config() の実行時に AssertionError が発生した場合は、LoadConfig() を実行してサーバー設定データをロードする
        ## 通常ならこの関数を ProcessPoolExecutor で実行した場合もサーバー設定データはロード状態になっているはずだが、
        ## 自動リロードモード時のみなぜかグローバル変数がマルチプロセスに引き継がれないため、明示的にロードさせる必要がある
        try:
            Config()
        except AssertionError:
            # バリデーションは既にサーバー起動時に行われているためスキップする
            LoadConfig(bypass_validation=True)

        # 必要な情報を一旦変数として保持
        duration: float | None = None
        container_format: Literal['MPEG-TS', 'MPEG-4'] | None = None
        video_codec: Literal['MPEG-2', 'H.264', 'H.265'] | None = None
        video_codec_profile: Literal['High', 'High 10', 'Main', 'Main 10', 'Baseline', 'Constrained Baseline'] | None = None
        video_scan_type: Literal['Interlaced', 'Progressive'] | None = None
        video_frame_rate: float | None = None
        video_resolution_width: int | None = None
        video_resolution_height: int | None = None
        has_video_stream_changes: bool = False
        primary_audio_codec: Literal['AAC-LC', 'HE-AAC'] | None = None
        primary_audio_channel: Literal['Monaural', 'Stereo', '5.1ch'] | None = None
        primary_audio_sampling_rate: int | None = None
        secondary_audio_codec: Literal['AAC-LC', 'HE-AAC'] | None = None
        secondary_audio_channel: Literal['Monaural', 'Stereo', '5.1ch'] | None = None
        secondary_audio_sampling_rate: int | None = None

        # FFprobe から録画ファイルのメディア情報を取得
        ## 解析対象外は None として扱い、FFprobe 自体の実行エラーは呼び出し元に伝える
        result = self.__analyzeFFprobe()
        if result is None:
            return None
        full_probe, sample_probe, end_ts_offset = result
        logging.debug(f'{self.recorded_file_path}: FFprobe analysis completed.')

        # MPEG-TS の TS パケットサイズが 188 と 192 (BD に BDAV 形式で記録された録画) 以外であれば弾く (204 等は非対応)
        if full_probe.format.format_name == 'mpegts':
            try:
                sizes: list[int] = []
                for stream in full_probe.streams:
                    if stream.ts_packetsize is None:
                        continue
                    sizes.append(int(stream.ts_packetsize))
                if len(sizes) > 0 and any(size not in (188, 192) for size in sizes):
                    first_bad = next(size for size in sizes if size not in (188, 192))
                    logging.warning(f'{self.recorded_file_path}: Unsupported TS packet size detected: {first_bad} bytes.')
                    return None
            except Exception as ex:
                logging.warning(f'{self.recorded_file_path}: Failed to validate ts_packetsize:', exc_info=ex)

        # メディア情報から録画ファイルのメタデータを取得
        # 全般（コンテナ情報）
        ## コンテナ形式
        if full_probe.format.format_name == 'mpegts':
            container_format = 'MPEG-TS'
        elif 'mp4' in full_probe.format.format_name:
            container_format = 'MPEG-4'

        ## 部分解析: 映像・音声情報を取得
        is_video_track_analyzed = False
        is_primary_audio_track_analyzed = False
        is_secondary_audio_track_analyzed = False
        full_probe_video_streams = full_probe.getVideoStreams()
        full_probe_audio_streams = full_probe.getAudioStreams()
        sample_probe_video_streams = sample_probe.getVideoStreams()
        sample_probe_audio_streams = sample_probe.getAudioStreams()
        if len(full_probe_video_streams) == 0:
            logging.warning(f'{self.recorded_file_path}: No valid video streams found. (from full probe)')
            return None
        if len(full_probe_audio_streams) == 0:
            logging.warning(f'{self.recorded_file_path}: No valid audio streams found. (from full probe)')
            return None
        if len(sample_probe_video_streams) == 0:
            logging.warning(f'{self.recorded_file_path}: No valid video streams found. (from sample probe)')
            return None
        if len(sample_probe_audio_streams) == 0:
            logging.warning(f'{self.recorded_file_path}: No valid audio streams found. (from sample probe)')
            return None

        ## FFprobe の結果として "video" / "audio" の codec_type そのものは存在するが、
        ## 詳細が取得できず FFprobeOtherStream にフォールバックしているケース（スクランブルや不正 TS）を検出する
        has_video_codec_type = any(s.codec_type == 'video' for s in sample_probe.streams)
        has_audio_codec_type = any(s.codec_type == 'audio' for s in sample_probe.streams)
        if len(sample_probe_video_streams) == 0 and has_video_codec_type is True:
            logging.warning(f'{self.recorded_file_path}: Video stream details are missing. (Is the TS scrambled or unsupported?)')
            return None
        if len(sample_probe_audio_streams) == 0 and has_audio_codec_type is True:
            logging.warning(f'{self.recorded_file_path}: Audio stream details are missing. (Is the TS scrambled or unsupported?)')
            return None
        if len(sample_probe_video_streams) == 0 and len(sample_probe_audio_streams) == 0:
            logging.warning(f'{self.recorded_file_path}: No valid video or audio streams found.')
            return None

        ## 再生時間
        if full_probe.format.duration is not None:
            ## コンテナ自体の再生時間が取得できている場合（通常のケース）
            if (full_probe_video_streams[0].duration is not None and
                full_probe_video_streams[0].duration < float(full_probe.format.duration)):
                ## コンテナ自体の再生時間は特に tsreplace した TS データなどでは映像や音声よりも長くなる場合があるため、
                ## 映像ストリームの再生時間が取得できていて、かつコンテナ自体の再生時間より短い場合はそれを優先的に使う
                duration = full_probe_video_streams[0].duration
            else:
                ## 万が一映像ストリームの再生時間が取得できていない場合、コンテナ自体の再生時間を使う
                duration = float(full_probe.format.duration)
        elif full_probe_video_streams[0].duration is not None:
            ## 万が一コンテナ自体の再生時間が取得できていない場合、映像ストリームの再生時間が取得できていればそれを使う
            duration = full_probe_video_streams[0].duration
        else:
            ## どちらの再生時間も取得できていない場合は録画ファイルが破損していると判断し、None を返す
            logging.warning(f'{self.recorded_file_path}: Duration is missing or invalid. ignored.')
            return None

        ## 映像情報
        for video_stream in sample_probe_video_streams:
            if is_video_track_analyzed is False:
                ## コーデック
                if video_stream.codec_name == 'mpeg2video':
                    video_codec = 'MPEG-2'
                elif video_stream.codec_name == 'h264':
                    video_codec = 'H.264'
                elif video_stream.codec_name == 'hevc':
                    video_codec = 'H.265'
                ## プロファイル
                ## Main@High や High@L5 など @ 区切りで Level や Tier などが付与されている場合があるので、それらを除去する
                profile = video_stream.profile or ''
                video_codec_profile = cast(
                    Literal['High', 'High 10', 'Main', 'Main 10', 'Baseline', 'Constrained Baseline'],
                    profile.split('@')[0] if profile else 'Main'
                )
                ## スキャン形式
                field_order = video_stream.field_order or 'tt'  # 通常取得できるはずだが、デフォルトはインターレースとする
                if field_order.lower() == 'progressive':
                    video_scan_type = 'Progressive'
                else:
                    video_scan_type = 'Interlaced'
                ## ここで Progressive になっているが、全体解析側の field_order が progressive でない場合はインターレースとする
                ## (部分解析のみ、稀に本来インターレースにもかかわらずプログレッシブ映像と判定される場合があるため)
                if video_scan_type == 'Progressive' and (full_probe_video_streams[0].field_order or '').lower() != 'progressive':
                    video_scan_type = 'Interlaced'
                ## フレームレート
                video_frame_rate = ParseFPS(video_stream.avg_frame_rate) or ParseFPS(video_stream.r_frame_rate)
                ## 解像度
                video_resolution_width = video_stream.width
                video_resolution_height = video_stream.height
                ## 映像トラックの解析が完了したことをマーク
                is_video_track_analyzed = True

        for audio_stream in sample_probe_audio_streams:
            ## 主音声情報
            if is_primary_audio_track_analyzed is False:
                ## コーデック
                if audio_stream.codec_name == 'aac':
                    prof = audio_stream.profile
                    if prof is None or 'LC' in prof:
                        primary_audio_codec = 'AAC-LC'
                    elif prof == 'HE-AAC':
                        # ワンセグの AAC+SBR は HE-AAC として報告される (再生時は AAC-LC に変換するので再生できる)
                        primary_audio_codec = 'HE-AAC'
                if primary_audio_codec is None:
                    # AAC-LC・HE-AAC 以外のフォーマットは当面 KonomiTV で再生できない
                    logging.warning(f'{self.recorded_file_path}: Unsupported audio codec: {audio_stream.codec_name}. ignored.')
                    continue
                ## チャンネル数
                if audio_stream.channels == 1:
                    primary_audio_channel = 'Monaural'
                elif audio_stream.channels == 2:
                    # デュアルモノも Stereo として判定される可能性がある (別途 RecordedProgram の secondary_audio_type で判定すべき)
                    primary_audio_channel = 'Stereo'
                elif audio_stream.channels == 6:
                    primary_audio_channel = '5.1ch'
                else:
                    # 1ch, 2ch, 5.1ch 以外の音声チャンネル数は KonomiTV で再生できない
                    logging.warning(f'{self.recorded_file_path}: Unsupported audio channel count: {audio_stream.channels}. ignored.')
                    continue
                ## サンプルレート
                primary_audio_sampling_rate = int(audio_stream.sample_rate)
                ## 音声トラックの解析が完了したことをマーク
                is_primary_audio_track_analyzed = True

            ## 副音声情報（存在する場合）
            elif is_secondary_audio_track_analyzed is False:
                ## コーデック
                if audio_stream.codec_name == 'aac':
                    prof = audio_stream.profile
                    if prof is None or 'LC' in prof:
                        secondary_audio_codec = 'AAC-LC'
                    elif prof == 'HE-AAC':
                        # ワンセグの AAC+SBR は HE-AAC として報告される (再生時は AAC-LC に変換するので再生できる)
                        secondary_audio_codec = 'HE-AAC'
                if secondary_audio_codec is None:
                    # AAC-LC・HE-AAC 以外のフォーマットは当面 KonomiTV で再生できない
                    logging.warning(f'{self.recorded_file_path}: Unsupported audio codec: {audio_stream.codec_name}. ignored.')
                    continue
                ## チャンネル数
                if audio_stream.channels == 1:
                    secondary_audio_channel = 'Monaural'
                elif audio_stream.channels == 2:
                    # デュアルモノも Stereo として判定される可能性がある (別途 RecordedProgram の secondary_audio_type で判定すべき)
                    secondary_audio_channel = 'Stereo'
                elif audio_stream.channels == 6:
                    secondary_audio_channel = '5.1ch'
                else:
                    # 1ch, 2ch, 5.1ch 以外の音声チャンネル数は KonomiTV で再生できない
                    logging.warning(f'{self.recorded_file_path}: Unsupported audio channel count: {audio_stream.channels}. ignored.')
                    continue
                ## サンプルレート
                secondary_audio_sampling_rate = int(audio_stream.sample_rate)
                ## 音声トラックの解析が完了したことをマーク
                is_secondary_audio_track_analyzed = True

        # 最低でも映像トラックと主音声トラックが含まれている必要がある
        # 映像 or 主音声のどちらかが含まれていない場合は None を返す
        if video_codec is None or primary_audio_codec is None:
            logging.warning(f'{self.recorded_file_path}: Video or primary audio track is missing or invalid. ignored.')
            return None

        # 必要な情報が全て揃っていることを保証
        assert duration is not None, 'duration not found.'
        assert container_format is not None, 'container_format not found.'
        assert video_codec is not None, 'video_codec not found.'
        assert video_codec_profile is not None, 'video_codec_profile not found.'
        assert video_scan_type is not None, 'video_scan_type not found.'
        assert video_frame_rate is not None, 'video_frame_rate not found.'
        assert video_resolution_width is not None, 'video_resolution_width not found.'
        assert video_resolution_height is not None, 'video_resolution_height not found.'
        assert primary_audio_codec is not None, 'primary_audio_codec not found.'
        assert primary_audio_channel is not None, 'primary_audio_channel not found.'
        assert primary_audio_sampling_rate is not None, 'primary_audio_sampling_rate not found.'

        ## 現状 ariblib は先頭が sync_byte でない or 途中で同期が壊れる (破損した TS パケットが存在する) TS ファイルを想定していないため、
        ## ariblib に入力する録画ファイルは必ず正常な TS ファイルである必要がある
        ## ファイルの末尾の TS パケットだけ破損してるだけなら再生できるのでファイルサイズはチェックせず、ファイルの先頭が sync_byte であるかだけチェックする
        ## ファイルの最初の TS パケットの先頭1バイトだけを読み込んで sync_byte をチェックする
        ## 192 バイトのパケットでは、先頭の4バイトの TP_extra_header の後ろに TS パケットが続く
        if container_format == 'MPEG-TS':
            packet_size = self.__detectTSPacketSize()
            with self.recorded_file_path.open('rb') as f:
                f.seek(packet_size - ts.PACKET_SIZE)
                if f.read(1) != ts.SYNC_BYTE:
                    logging.warning(f'{self.recorded_file_path}: sync_byte is missing. ignored.')
                    return None

            has_video_stream_changes = self.__detectTSVideoStreamChanges(end_ts_offset)

        # ファイルハッシュを計算
        try:
            file_hash = self.__calculateFileHash(end_ts_offset)
        except ValueError:
            logging.warning(f'{self.recorded_file_path}: File size is too small. ignored.')
            return None

        # 録画ファイル情報を表すモデルを作成
        now = datetime.now(tz=JST)
        stat_info = self.recorded_file_path.stat()
        recorded_video = schemas.RecordedVideo(
            status = 'Recorded',  # この時点では録画済みとしておく
            file_path = str(self.recorded_file_path),
            file_hash = file_hash,
            file_size = stat_info.st_size,
            file_created_at = datetime.fromtimestamp(stat_info.st_ctime, tz=JST),
            file_modified_at = datetime.fromtimestamp(stat_info.st_mtime, tz=JST),
            recording_start_time = None,
            recording_end_time = None,
            duration = duration,
            container_format = container_format,
            video_codec = video_codec,
            video_codec_profile = video_codec_profile,
            video_scan_type = video_scan_type,
            video_frame_rate = video_frame_rate,
            video_resolution_width = video_resolution_width,
            video_resolution_height = video_resolution_height,
            has_video_stream_changes = has_video_stream_changes,
            primary_audio_codec = primary_audio_codec,
            primary_audio_channel = primary_audio_channel,
            primary_audio_sampling_rate = primary_audio_sampling_rate,
            secondary_audio_codec = secondary_audio_codec,
            secondary_audio_channel = secondary_audio_channel,
            secondary_audio_sampling_rate = secondary_audio_sampling_rate,
            # 必須フィールドのため作成日時・更新日時は適当に現在時刻を入れている
            # この値は参照されず、DB の値は別途自動生成される
            created_at = now,
            updated_at = now,
        )

        recorded_program = None
        if container_format == 'MPEG-TS':
            # FFprobe の programs 配列から、実際にストリームが存在する service_id を特定する
            ## 複数サービスを含む TS ファイル (CS放送やマルチ編成) では、PAT に複数のサービスが含まれている場合がある
            ## FFprobe は実際のストリーム構成を解析するため、nb_streams > 0 かつ pcr_pid > 0 の program_id が
            ## 実際に放送されているサービスの service_id である可能性が高い
            preferred_service_id: int | None = None
            for program in full_probe.programs:
                # nb_streams > 0 かつ pcr_pid > 0 のプログラムを探す
                ## pcr_pid > 0 は実際に放送中のサービスを示す (pcr_pid == 0 は未使用のサブチャンネル)
                if (program.nb_streams is not None and program.nb_streams > 0 and
                    program.pcr_pid is not None and program.pcr_pid > 0 and
                    program.program_num is not None):
                    preferred_service_id = program.program_num
                    logging.debug(
                        f'{self.recorded_file_path}: Detected preferred service_id {preferred_service_id} from FFprobe '
                        f'(nb_streams: {program.nb_streams}, pcr_pid: {program.pcr_pid}).'
                    )
                    break

            # TS ファイルに含まれる録画開始時刻と録画終了時刻を解析する
            ## TSInfoAnalyzer.analyze() は、EIT を読んだ位置が録画開始マージン (前の番組) だったときに次の番組を選ぶ判定で
            ## 録画開始時刻を参照するため、番組情報より先に解析しておく
            analyzer = TSInfoAnalyzer(recorded_video, end_ts_offset=end_ts_offset, preferred_service_id=preferred_service_id)
            recording_time = analyzer.analyzeRecordingTime()
            if recording_time is not None:
                recorded_video.recording_start_time = recording_time[0]
                recorded_video.recording_end_time = recording_time[1]

            # TS ファイルに含まれる番組情報・チャンネル情報を解析する
            recorded_program = analyzer.analyze()  # 取得失敗時は None が返る
            if recorded_program is not None:
                logging.debug(f'{self.recorded_file_path}: MPEG-TS SDT/EIT analysis completed.')
            else:
                # 取得失敗時、最終更新日時が現在時刻から30秒以内ならまだ録画中の可能性が高いので、None を返し DB には保存しない
                if (now - recorded_video.file_modified_at).total_seconds() < 30:
                    logging.warning(f'{self.recorded_file_path}: MPEG-TS SDT/EIT analysis failed. (still recording?)')
                    return None
        else:
            # 何らかのメタ情報から録画開始時刻と録画終了時刻を解析する (番組情報より先に解析する理由は MPEG-TS の場合と同じ)
            analyzer = TSInfoAnalyzer(recorded_video)
            recording_time = analyzer.analyzeRecordingTime()
            if recording_time is not None:
                recorded_video.recording_start_time = recording_time[0]
                recorded_video.recording_end_time = recording_time[1]

            # 何らかのメタ情報から番組情報・チャンネル情報を解析する
            recorded_program = analyzer.analyze()  # 取得失敗時は None が返る
            if recorded_program is not None:
                logging.debug(f'{self.recorded_file_path}: {container_format} Service/Event analysis completed.')

        # MPEG-TS 形式ではなくメタ情報も存在しなければ番組情報は取得できないので、ファイル名などから最低限の情報を設定する
        # MPEG-TS 形式だが TS ファイルからチャンネル情報・番組情報を取得できなかった場合も同様
        ## 他の値は RecordedProgram モデルで設定されたデフォルト値が自動的に入るので、タイトルと日時だけここで設定する
        if recorded_program is None:
            ## 録画開始時刻を取得できている場合は、それを番組開始時刻として使用する
            if recorded_video.recording_start_time is not None:
                recording_start_time = recorded_video.recording_start_time
            ## 録画開始時刻を取得できていない場合、ファイルの更新日時 - 動画長を番組開始時刻として使用する
            ## 作成日時だとコピー/移動した際にコピーが完了した日時に変更されることがあるため、更新日時ベースの方が適切
            ## 変更を加えていない録画 TS ファイルであれば、ファイルの更新日時は録画終了時刻に近い値になるはず
            else:
                recording_start_time = datetime.fromtimestamp(
                    self.recorded_file_path.stat().st_mtime,
                    tz = JST,
                ) - timedelta(seconds=recorded_video.duration)
            ## 拡張子を除いたファイル名をフォーマットした上でタイトルとして使用する
            title = TSInformation.formatString(self.recorded_file_path.stem)
            recorded_program = schemas.RecordedProgram(
                recorded_video = recorded_video,
                title = title,
                start_time = recording_start_time,
                end_time = recording_start_time + timedelta(seconds=recorded_video.duration),
                duration = recorded_video.duration,
                # 必須フィールドのため作成日時・更新日時は適当に現在時刻を入れている
                # この値は参照されず、DB の値は別途自動生成される
                created_at = datetime.now(tz=JST),
                updated_at = datetime.now(tz=JST),
            )

        # この時点で番組情報を正常に取得できており、かつ録画開始時刻・録画終了時刻の両方が取得できている場合
        elif (recorded_video.recording_start_time is not None and
            recorded_video.recording_end_time is not None):

            # 録画マージン (開始/終了) を算出
            ## 取得できなかった場合はデフォルト値として 0 が自動設定される
            ## 番組の途中から録画した/番組終了前に録画を中断したなどで録画マージンがマイナスになる場合も 0 が設定される
            recorded_program.recording_start_margin = \
                max((recorded_program.start_time - recorded_video.recording_start_time).total_seconds(), 0.0)
            recorded_program.recording_end_margin = \
                max((recorded_video.recording_end_time - recorded_program.end_time).total_seconds(), 0.0)

            # 番組開始時刻 < 録画開始時刻 or 録画終了時刻 < 番組終了時刻 の場合、部分的に録画されていることを示すフラグを立てる
            ## 番組全編を録画するには、録画開始時刻が番組開始時刻よりも前で、録画終了時刻が番組終了時刻よりも後である必要がある
            if (recorded_program.start_time < recorded_video.recording_start_time or
                recorded_video.recording_end_time < recorded_program.end_time):
                recorded_program.is_partially_recorded = True
            else:
                recorded_program.is_partially_recorded = False

        return recorded_program


    def matchesFileHash(self, file_hash: str) -> bool:
        """
        録画ファイルの中身が、指定されたハッシュで登録済みの録画と同じかを、メタデータを解析せずに判定する
        録画ファイルの移動や名前の変更を、重い解析の前に照合するために使う
        このメソッドは同期的なため、非同期メソッドから実行する際は asyncio.to_thread() で実行すること

        Args:
            file_hash (str): 登録済みの録画ファイルのハッシュ

        Returns:
            bool: 録画ファイルのハッシュが一致する場合は True
        """

        # ほとんどの録画は、ファイル全体を対象にしたハッシュで登録されている
        try:
            if self.__calculateFileHash(None) == file_hash:
                return True
        except ValueError:
            return False

        # 末尾がゼロ埋めされた TS は、analyze() と同じく、有効な TS データの終了位置までを対象にしたハッシュで登録されている
        packet_size = self.__detectTSPacketSize()
        with self.recorded_file_path.open('rb') as f:
            f.seek(packet_size - ts.PACKET_SIZE)
            if f.read(1) != ts.SYNC_BYTE:
                return False
        duration_result = self.__calculateTSFileDuration()
        if duration_result is None:
            return False
        _, end_ts_offset = duration_result
        try:
            return self.__calculateFileHash(end_ts_offset) == file_hash
        except ValueError:
            return False


    def __detectTSPacketSize(self) -> int:
        """
        録画ファイルの先頭から、ファイル上の TS パケットのバイト数を判定する
        BD に BDAV 形式で記録された録画 (.m2ts) は、188 バイトの TS パケットの前に4バイトの TP_extra_header が付いた
        192 バイトのパケットで構成されている
        TSInfoAnalyzer が番組情報の解析に使う ariblib と同じ方法で判定し、シークする位置の計算を一致させる

        Returns:
            int: 192 バイトのパケットと判定したときは 192、それ以外は 188
        """

        with self.recorded_file_path.open('rb') as f:
            return TransportStreamFile.detect_packet_size(f.read(TransportStreamFile.M2TS_PACKET_SIZE * 2))


    def __calculateFileHash(self, end_ts_offset: int | None, chunk_size: int = 1024 * 1024, num_chunks: int = 3) -> str:
        """
        録画ファイルのハッシュを計算する
        録画ファイル全体をハッシュ化すると時間がかかるため、ファイルの複数箇所のみをハッシュ化する
        MPEG-TS 形式で `end_ts_offset` が指定されている場合は、末尾のゼロ埋め領域を含まない有効 TS データ領域のみを対象とする

        Args:
            end_ts_offset (int | None): 有効な TS データの終了位置 (バイト単位) (None の場合はファイルサイズ全体を対象とする)
            chunk_size (int, optional): チャンクのサイズ (デフォルト: 1MB)
            num_chunks (int, optional): チャンクの数 (デフォルト: 3)

        Raises:
            ValueError: 有効データ領域が小さく十分な数のチャンクが取得できない場合

        Returns:
            str: 録画ファイルのハッシュ
        """

        # 実際のファイルサイズを取得する
        file_size = self.recorded_file_path.stat().st_size

        # end_ts_offset が有効な場合は、有効 TS データ領域のサイズとして優先的に利用する
        if end_ts_offset is not None and end_ts_offset > 0:
            effective_size = min(end_ts_offset, file_size)
        else:
            effective_size = file_size

        # 有効データ領域が `chunk_size * num_chunks` より小さい場合は十分な数のチャンクが取得できないため例外を発生させる
        if effective_size < chunk_size * num_chunks:
            raise ValueError(f'File size must be at least {chunk_size * num_chunks} bytes.')

        with self.recorded_file_path.open('rb') as file:

            # SHA-256 だとハッシュ化に時間がかかるため、高速化のために MD5 を使用する
            ## 録画ファイルのハッシュを取りたいだけなのでセキュリティの考慮は不要
            hash_obj = hashlib.md5(usedforsecurity=False)

            # 指定された数のチャンクを読み込み、ハッシュを計算する
            for chunk_index in range(num_chunks):

                # 現在のチャンクのバイトオフセットを計算する
                ## (num_chunks + 1) で分割した位置 (1/4, 2/4, 3/4 など) からチャンクを取得する
                offset = (effective_size // (num_chunks + 1)) * (chunk_index + 1)
                file.seek(offset)

                # チャンクを読み込み、ハッシュオブジェクトを更新する
                ## end_ts_offset が指定されている場合でも有効データ領域を超えないように読み込みサイズを制限する
                remaining = effective_size - offset
                if remaining <= 0:
                    break
                read_size = min(chunk_size, remaining)
                chunk = file.read(read_size)
                if not chunk:
                    break
                hash_obj.update(chunk)

        # ハッシュの16進数表現を返す
        return hash_obj.hexdigest()


    def __calculateTSFileDuration(self, search_block_size: int = 1024 * 1024) -> tuple[float, int] | None:
        """
        TS ファイル内の最初と最後の有効な PCR タイムスタンプから再生時間（秒）を算出する (written with o3-mini)
        FFprobe から再生時間を取得できなかった場合のフォールバックとして利用する
        録画ファイルは録画時にスパースファイル（ゼロ埋めされた領域を含む）となる可能性があるため、
        ファイル末尾はゼロ埋め領域を高速に検出し、実際にデータが存在する部分と区別している

        Args:
            search_block_size (int): PCR 抽出時に読み込むブロックサイズ (バイト単位). デフォルト: 1MB

        Returns:
            tuple[float, int] | None: (再生時間（秒）, 有効な TS データの終了位置) のタプル
                （抽出できなかった場合は None を返す）
        """

        try:
            # ファイルサイズを取得
            file_size = self.recorded_file_path.stat().st_size

            # ファイル上の TS パケットサイズ (188 または 192) と、各パケットの先頭の TP_extra_header の長さ (188 バイトのパケットでは 0)
            ## 192 バイトのパケットでは、先頭の4バイトの TP_extra_header の後ろに 188 バイトの TS パケットが続く
            packet_size = self.__detectTSPacketSize()
            header_size = packet_size - ts.PACKET_SIZE

            with self.recorded_file_path.open('rb') as f:
                # --- 先頭ブロックからの PCR 抽出 ---
                # 基本的にはファイル先頭の最初の TS パケットから PCR を取得する
                f.seek(0)
                head_data = f.read(search_block_size)
                # 先頭ブロックの最初の TS パケットが TS 同期バイト (0x47) で始まっていない場合、1バイトずつ探索して
                # 最初の同期バイトの位置を特定する
                if len(head_data) > header_size and head_data[header_size] != ts.SYNC_BYTE[0]:
                    logging.info('Head data is not aligned; searching for sync byte...')
                    corrected_offset = None
                    for idx in range(header_size, len(head_data)):
                        if head_data[idx] == ts.SYNC_BYTE[0]:
                            corrected_offset = idx - header_size
                            break
                    if corrected_offset is not None:
                        head_data = head_data[corrected_offset:]
                    else:
                        logging.error('Failed to find sync byte in head data.')
                        return None

                first_timestamp: float | None = None
                for i in range(0, len(head_data), packet_size):
                    packet = head_data[i + header_size : i + packet_size]
                    if len(packet) < ts.PACKET_SIZE:
                        break
                    if packet[0] != ts.SYNC_BYTE[0]:
                        continue
                    pcr_val = ts.pcr(packet)
                    if pcr_val is not None:
                        # PCR 値を ts.HZ (90000Hz) で割り、秒単位に変換する
                        first_timestamp = pcr_val / ts.HZ
                        break

                if first_timestamp is None:
                    logging.error('Failed to extract first PCR timestamp.')
                    return None

                # --- 末尾のゼロ埋め領域の境界をバイナリサーチで検出 ---
                # TS ファイルは録画後にゼロ埋め領域が存在する場合があるため、
                # 正常なデータが存在する最後のオフセット (valid_data_end) を求める
                block_check_size = 4096  # ゼロ埋め判定用の小ブロックサイズ (4KB)
                low = 0
                high = file_size
                zero_boundary = file_size  # もしゼロブロックが見つからなければ有効データはファイル全体とする

                while low <= high:
                    mid = (low + high) // 2
                    f.seek(mid)
                    candidate = f.read(block_check_size)
                    if candidate and all(byte == 0 for byte in candidate):
                        # candidate が全て 0x00 ならば、ゼロ埋め領域の一部と見なし、境界を mid に更新
                        zero_boundary = mid
                        high = mid - 1
                    else:
                        low = mid + 1

                # valid_data_end はゼロ埋めが始まる境界、つまり有効データの終了位置
                valid_data_end = zero_boundary if zero_boundary < file_size else file_size

                # --- 末尾領域から最後の有効な PCR の取得 ---
                # 有効データ領域の終端から search_block_size 分の範囲を読み込み、TS パケット単位で同期を取る
                start_offset = valid_data_end - search_block_size
                if start_offset < 0:
                    start_offset = 0
                # TS パケット境界に合わせるため、start_offset をファイル上の TS パケットサイズの倍数に補正
                start_offset = (start_offset // packet_size) * packet_size
                f.seek(start_offset)
                tail_chunk = f.read(valid_data_end - start_offset)

                # --- TS パケット同期の調整 ---
                # 読み込んだ tail_chunk の最初の TS パケットが TS 同期バイト (0x47) で始まっていない場合、同期位置を調整する
                offset_in_chunk = 0
                if len(tail_chunk) > header_size and tail_chunk[header_size] != ts.SYNC_BYTE[0]:
                    for idx in range(header_size, len(tail_chunk)):
                        if tail_chunk[idx] == ts.SYNC_BYTE[0]:
                            offset_in_chunk = idx - header_size
                            break

                # --- tail_chunk 内の TS パケットから有効な PCR 値を収集 ---
                valid_pcrs: list[float] = []
                for j in range(offset_in_chunk, len(tail_chunk) - packet_size + 1, packet_size):
                    packet = tail_chunk[j + header_size : j + packet_size]
                    if packet[0] != ts.SYNC_BYTE[0]:
                        continue
                    pcr_val = ts.pcr(packet)
                    if pcr_val is not None:
                        valid_pcrs.append(pcr_val / ts.HZ)

                if not valid_pcrs:
                    logging.error('Failed to extract last PCR in tail region.')
                    return None

                last_timestamp = valid_pcrs[-1]

                # --- PCR ラップアラウンドの補正 ---
                # もし末尾の PCR が先頭の PCR より小さい場合は、PCR のラップアラウンドが発生しているとみなし、
                # PCR の最大値に相当する秒数を加算する
                if last_timestamp < first_timestamp:
                    PCR_MAX_SECONDS = ts.PCR_CYCLE / ts.HZ
                    last_timestamp += PCR_MAX_SECONDS

                # --- 再生時間の算出 ---
                # 先頭と末尾の PCR 値から再生時間（秒）を算出する
                duration = last_timestamp - first_timestamp
                logging.debug(f'{self.recorded_file_path}: Duration calculated: {duration} seconds.')

                return (duration, valid_data_end)

        except OSError:
            raise
        except Exception as ex:
            logging.error('Error in fallback duration calculation:', exc_info=ex)
            return None


    def __detectTSVideoStreamChanges(self, end_ts_offset: int | None) -> bool:
        """
        録画 TS 内で映像ストリーム構成が変化しているかを軽量に検出する

        Args:
            end_ts_offset (int | None): 有効な TS データの終了位置 (ゼロ埋め領域を除外する場合に指定)

        Returns:
            bool: 映像 PID または映像コーデックが途中で変化している場合は True
        """

        # サンプルの位置は、ファイル上の TS パケットサイズ (188 または 192) の倍数にそろえる
        packet_size = self.__detectTSPacketSize()
        file_size = self.recorded_file_path.stat().st_size
        effective_size = min(end_ts_offset, file_size) if end_ts_offset is not None else file_size
        if effective_size < packet_size * 100:
            return False

        stream_infos: list[tuple[float, TSStreamInfo]] = []
        selected_sample_offsets: set[int] = set()
        for sample_ratio in (0.0, 0.25, 0.98):
            # 先頭・本編付近・末尾付近だけを見ることで、録画マージン由来の PID 切替を低コストで拾う
            ## 正常録画では PMT が同一のため、追加 I/O は数 MB の局所読み取りだけで終わる
            ## 末尾側は割合指定だと小さめの録画で探索範囲が短くなるため、最後の数 MB を固定で読む
            if sample_ratio == 0.98:
                sample_offset = ClosestMultiple(
                    max(effective_size - self.MAX_STREAM_SCAN_BYTES, 0),
                    packet_size,
                )
            else:
                sample_offset = ClosestMultiple(int(effective_size * sample_ratio), packet_size)
            if sample_offset > effective_size - packet_size:
                sample_offset = ClosestMultiple(max(effective_size - packet_size, 0), packet_size)
            if sample_offset > effective_size - packet_size:
                sample_offset = max(sample_offset - packet_size, 0)

            # 小さな録画では先頭サンプルだけでファイル全体を読めるため、末尾サンプルが同じ offset になることがある
            ## 同じ位置を重複して読むと検出力は増えず、判定材料の件数だけが水増しされるのでスキップする
            if sample_offset in selected_sample_offsets:
                continue
            selected_sample_offsets.add(sample_offset)

            try:
                stream_info = TSKeyFrameSeeker.findStreamInfo(
                    self.recorded_file_path,
                    start_offset = sample_offset,
                    max_scan_bytes = self.MAX_STREAM_SCAN_BYTES,
                )
            except Exception as ex:
                # PMT がサンプル範囲で拾えない TS でもメタデータ解析自体は継続する
                ## 検出不能な位置は判定材料から外し、取れた位置だけで保守的に判断する
                logging.warning(
                    f'{self.recorded_file_path}: Failed to inspect TS video stream info. '
                    f'[sample_ratio: {sample_ratio}, sample_offset: {sample_offset}]',
                    exc_info=ex,
                )
                continue

            stream_infos.append((sample_ratio, stream_info))

        if len(stream_infos) < 2:
            return False

        base_stream_info = stream_infos[0][1]
        for sample_ratio, stream_info in stream_infos[1:]:
            # 映像 PID や映像ストリーム構成が途中で変わる録画（マルチ編成開始/終了での解像度変更時など）に関して、
            # サムネイル生成や解析時の注意喚起に使うフラグを立てる
            ## 録画ファイル自体の代表解像度は 25% 位置の FFprobe サンプルから取得済みなので、ここでは変化検出のみ行う
            if (
                stream_info.video_pid != base_stream_info.video_pid or
                stream_info.codec != base_stream_info.codec
            ):
                logging.info(
                    f'{self.recorded_file_path}: Video stream changes were detected. '
                    f'[base_video_pid: {base_stream_info.video_pid:#x}, base_codec: {base_stream_info.codec}, '
                    f'sample_ratio: {sample_ratio}, video_pid: {stream_info.video_pid:#x}, codec: {stream_info.codec}]'
                )
                return True

        return False


    def __analyzeFFprobe(self) -> tuple[FFprobeResult, FFprobeSampleResult, int | None] | None:
        """
        録画ファイルのメディア情報を FFprobe を使って解析する
        全体解析と部分解析の2段階で解析を行う
        全体解析では全般情報（コンテナ情報、録画時間など）を、部分解析では映像・音声情報を取得する

        Returns:
            tuple[FFprobeResult, FFprobeSampleResult, int | None] | None: 全体解析と部分解析の結果、有効な TS データの終了位置のタプル
                (KonomiTV で再生可能なファイルではない場合は None が返される)
        """

        def ClearLeadingPartialAACFrames(sample_data: bytes, packet_size: int) -> bytes:
            """
            録画ファイルの途中から切り出した TS サンプルについて、音声ストリームごとに、
            先頭の AAC (ADTS) フレームより前に残っている、ヘッダーが切り落とされたフレームの残りを 0x00 で埋める
            ADTS フレームの区切りと PES の区切りが一致しないチャンネルでは、サンプルの最初の PES が前のフレームの途中から始まる
            FFmpeg の AAC パーサーはこの残りの中にある 0xFFF を ADTS ヘッダーと取り違え、
            ありえないチャンネル数やサンプルレートを音声ストリームの情報として返すことがあるため、取り違えの元になるバイトを消す

            Args:
                sample_data (bytes): 録画ファイルから TS パケット単位で切り出したサンプル
                packet_size (int): ファイル上の TS パケットサイズ (188 または 192)

            Returns:
                bytes: 先頭の AAC フレームより前の音声データを 0x00 で埋めたサンプル (TS の構造と長さは元のサンプルのまま)
            """

            # 本物の ADTS ヘッダーと判断するのに必要な、同じ構成のヘッダーが連続する数
            ## 0xFFF の偶然の一致が3回続けてフレーム長の位置にそろう確率は無視できる
            REQUIRED_CONTINUOUS_HEADERS = 3
            # 先頭の AAC フレームを探す、音声ストリームごとの ES の長さ
            ## AAC のフレームは最大でも 8KB 程度なので、数フレーム分あれば足りる
            MAX_SEARCH_ES_BYTES = 64 * 1024

            def ParseADTSHeader(es_data: bytearray, position: int) -> tuple[int, int, int, int] | None:
                """
                指定位置のバイト列を ADTS ヘッダーとして解析する

                Args:
                    es_data (bytearray): 音声の ES
                    position (int): ADTS ヘッダーとして解析する位置

                Returns:
                    tuple[int, int, int, int] | None: プロファイル・サンプルレートの番号・チャンネル構成・フレーム長のタプル
                        (ADTS ヘッダーとして正しくない場合は None)
                """
                if position + 7 > len(es_data):
                    return None
                # 同期語 (12bit) と、ADTS では常に 0 になる layer (2bit) を確認する
                if es_data[position] != 0xFF or (es_data[position + 1] & 0xF6) != 0xF0:
                    return None
                profile = es_data[position + 2] >> 6
                sampling_frequency_index = (es_data[position + 2] >> 2) & 0x0F
                channel_configuration = ((es_data[position + 2] & 0x01) << 2) | (es_data[position + 3] >> 6)
                frame_length = (
                    ((es_data[position + 3] & 0x03) << 11) |
                    (es_data[position + 4] << 3) |
                    (es_data[position + 5] >> 5)
                )
                # 13 以上のサンプルレートの番号は予約値で、フレーム長はヘッダー長 (7バイト) 未満にならない
                if sampling_frequency_index >= 13 or frame_length < 7:
                    return None
                return (profile, sampling_frequency_index, channel_configuration, frame_length)

            # 音声ストリームの PID ごとに、最初の PES 以降の ES のバイト列と、各バイトのサンプル内での位置を集める
            ## 音声の PES は stream_id が 0xC0 ~ 0xDF なので、PMT を読まずに PES ヘッダーから音声ストリームを判別できる
            ## 192 バイトのパケットでは、先頭の4バイトの TP_extra_header の後ろに 188 バイトの TS パケットが続く
            sample = bytearray(sample_data)
            sample_view = memoryview(sample)
            audio_es_data: dict[int, bytearray] = {}
            audio_es_positions: dict[int, list[int]] = {}
            for file_packet_offset in range(0, len(sample) - packet_size + 1, packet_size):
                packet_offset = file_packet_offset + packet_size - ts.PACKET_SIZE
                packet = sample_view[packet_offset:packet_offset + ts.PACKET_SIZE]
                if packet[0] != ts.SYNC_BYTE[0] or ts.has_payload(packet) is False:
                    continue
                pid = ts.pid(packet)
                payload_offset = packet_offset + ts.PACKET_SIZE - len(ts.payload(packet))
                es_offset = payload_offset

                if ts.payload_unit_start_indicator(packet) is True:
                    # PES ヘッダーを読み飛ばし、ES の始まる位置を求める
                    pes_header = sample_view[payload_offset:payload_offset + 9]
                    if len(pes_header) < 9 or pes_header[0:3] != b'\x00\x00\x01':
                        continue
                    if pid not in audio_es_data:
                        if not (0xC0 <= pes_header[3] <= 0xDF):
                            continue
                        audio_es_data[pid] = bytearray()
                        audio_es_positions[pid] = []
                    es_offset = payload_offset + 9 + pes_header[8]
                elif pid not in audio_es_data:
                    # 最初の PES の先頭より前のデータは FFmpeg も読み捨てるので、ES は最初の PES の先頭から集める
                    continue

                if len(audio_es_data[pid]) >= MAX_SEARCH_ES_BYTES:
                    continue
                packet_end = packet_offset + ts.PACKET_SIZE
                audio_es_data[pid] += sample_view[es_offset:packet_end]
                audio_es_positions[pid].extend(range(es_offset, packet_end))

            # 音声ストリームごとに、同じ構成の ADTS ヘッダーがフレーム長の間隔で連続する最初の位置を探す
            for pid, es_data in audio_es_data.items():
                first_frame_position: int | None = None
                for position in range(len(es_data)):
                    first_header = ParseADTSHeader(es_data, position)
                    if first_header is None:
                        continue
                    # 2つ目以降のヘッダーも、プロファイル・サンプルレート・チャンネル構成が同じであることを確認する
                    next_position = position
                    continuous_headers = 0
                    while continuous_headers < REQUIRED_CONTINUOUS_HEADERS:
                        header = ParseADTSHeader(es_data, next_position)
                        if header is None or header[0:3] != first_header[0:3]:
                            break
                        continuous_headers += 1
                        next_position += header[3]
                    if continuous_headers == REQUIRED_CONTINUOUS_HEADERS:
                        first_frame_position = position
                        break

                # ADTS ではない音声 (LATM など) や、先頭のフレームを見つけられなかった音声はそのまま残す
                if first_frame_position is None:
                    continue

                # 先頭の AAC フレームより前の音声データを 0x00 で埋める (0x00 は ADTS の同期語と一致しない)
                for position in audio_es_positions[pid][:first_frame_position]:
                    sample[position] = 0x00

            return bytes(sample)

        # 全体解析: 録画ファイル全体のメディア情報を取得する
        args_full = [
            '-hide_banner',
            '-loglevel', 'error',
            '-analyzeduration', self.FFPROBE_ANALYZE_DURATION_US,
            '-probesize', self.FFPROBE_PROBESIZE,
            '-show_format',
            '-show_streams',
            '-show_programs',
            '-of', 'json',
            str(self.recorded_file_path),
        ]
        full_json = self.__runFFprobe(args_full)
        if full_json is None:
            return None

        try:
            full_probe = FFprobeResult(**full_json)
        except Exception as ex:
            logging.warning(f'{self.recorded_file_path}: Failed to parse full ffprobe result:', exc_info=ex)
            return None

        # FFprobe から再生時間を取得できない場合のフォールバック処理
        duration_result: tuple[float, int] | None = None
        if full_probe.format.duration is None and full_probe.format.format_name == 'mpegts':
            # MPEG-TS 形式の場合のみ、フォールバックとして自前で長さを算出する
            duration_result = self.__calculateTSFileDuration()
            if duration_result is not None:
                duration, _ = duration_result
                # FFprobe の結果を更新
                full_probe.format.duration = str(duration)
                logging.debug(f'{self.recorded_file_path}: Duration fallback completed: {duration} seconds.')
            else:
                # 再生時間を算出できなかった (ファイルが破損しているなど)
                logging.warning(f'{self.recorded_file_path}: Duration is missing and fallback failed.')
                return None

        # 部分解析: 録画ファイルの25%位置から30秒程度のデータを取得し、メディア情報を解析する
        sample_json: dict[str, Any] | None = None
        try:
            # MPEG-TS 形式の場合のみ実行
            if 'mpegts' in (full_probe.format.format_name or '').lower():
                # ファイル上の TS パケットサイズ (188 または 192) を判定する
                ## 192 バイトのパケットのサンプルも、FFprobe はパケットサイズを判定して解析できる
                packet_size = self.__detectTSPacketSize()
                # ファイルを開く
                with open(self.recorded_file_path, 'rb') as f:
                    # 25%位置にシーク (TS パケットサイズに合わせて切り出す)
                    file_size = self.recorded_file_path.stat().st_size
                    offset = ClosestMultiple(int(file_size * 0.25), packet_size)
                    f.seek(offset)
                    # 30秒程度のデータを読み込む (ビットレートを 18Mbps と仮定)
                    ## サンプルとして FFprobe に渡すデータが30秒より短いと正確に解析できないことがある
                    sample_size = ClosestMultiple(18 * 1024 * 1024 * 30 // 8, packet_size)  # TS パケットサイズに合わせて切り出す
                    sample_data = f.read(sample_size)
                    # サンプルデータが全てゼロ埋めされているかチェック
                    if sample_data and all(byte == 0 for byte in sample_data):
                        # ゼロ埋め領域の境界を取得するため calculateTSFileDuration を実行
                        duration_result = self.__calculateTSFileDuration()
                        if duration_result is None:
                            logging.warning(f'{self.recorded_file_path}: Failed to calculate duration.')
                            return None
                        # ゼロ埋め領域を除いた有効データ範囲から再度サンプルを取得
                        # 有効データ範囲の25%位置にシーク
                        _, end_ts_offset = duration_result
                        offset = ClosestMultiple(int(end_ts_offset * 0.25), packet_size)
                        f.seek(offset)
                        # 30秒程度のデータを読み込む (ビットレートを 18Mbps と仮定)
                        sample_size = min(sample_size, end_ts_offset - offset)  # 有効データ範囲を超えないようにする
                        sample_data = f.read(sample_size)

                    # サンプルの先頭に残る、ヘッダーが切り落とされた AAC フレームの残りを消す
                    ## FFprobe が残りの中の偶然の 0xFFF を ADTS ヘッダーと取り違え、誤った音声の情報を返すのを防ぐ
                    sample_data = ClearLeadingPartialAACFrames(sample_data, packet_size)

                    # 録画ファイルから切り出したサンプルを標準入力から FFprobe に渡して解析
                    args_sample = [
                        '-hide_banner',
                        '-loglevel', 'error',
                        '-analyzeduration', self.FFPROBE_ANALYZE_DURATION_US,
                        '-probesize', self.FFPROBE_PROBESIZE,
                        '-f', 'mpegts',
                        '-i', 'pipe:0',
                        '-show_streams',
                        '-of', 'json',
                    ]
                    sample_json = self.__runFFprobe(args_sample, input_bytes=sample_data)
            else:
                # MPEG-TS 形式でない場合は部分解析はせず、全体解析の結果をそのまま設定
                sample_json = full_json
        except (FFprobeExecutionError, OSError):
            raise
        except Exception as ex:
            logging.warning(f'{self.recorded_file_path}: Failed to analyze sample via ffprobe:', exc_info=ex)
            return None

        if sample_json is None:
            return None

        try:
            sample_probe = FFprobeSampleResult(**sample_json)
        except Exception as ex:
            logging.warning(f'{self.recorded_file_path}: Failed to parse sample ffprobe result:', exc_info=ex)
            return None

        # 解析処理中に calculateTSFileDuration() を実行した場合は、有効な TS データの終了位置も一緒に返す
        ## calculateTSFileDuration() が実行されている時点で、当該録画ファイルの後半部分にゼロ埋めデータが存在することを示す
        ## この値は TSInfoAnalyzer で番組情報を解析する際に参照される
        if duration_result is not None:
            _, end_ts_offset = duration_result
            return (full_probe, sample_probe, end_ts_offset)
        else:
            return (full_probe, sample_probe, None)


    def __runFFprobe(self, args: list[str], input_bytes: bytes | None = None) -> dict[str, Any] | None:
        """
        FFprobe を実行する

        Args:
            args (list[str]): FFprobe の引数
            input_bytes (bytes | None): FFprobe に渡すデータ

        Returns:
            dict[str, Any] | None: FFprobe の結果
        """

        try:
            cmd = [LIBRARY_PATH['FFprobe'], '-show_error', *args]
            if input_bytes is None:
                proc = subprocess.run(cmd, capture_output=True)
            else:
                proc = subprocess.run(cmd, input=input_bytes, capture_output=True)
        except (OSError, subprocess.SubprocessError) as ex:
            raise FFprobeExecutionError(f'Failed to run ffprobe for {self.recorded_file_path}') from ex

        try:
            result = cast(dict[str, Any], json.loads(proc.stdout.decode('utf-8')))
        except (UnicodeError, ValueError):
            result = {}

        if proc.returncode != 0:
            error = result.get('error')
            # AVERROR_INVALIDDATA は入力が解析対象外。実行環境や I/O のエラーは次回に再試行する
            if isinstance(error, dict) and error.get('code') == -1094995529:
                logging.warning(f'{self.recorded_file_path}: ffprobe reported invalid input data.')
                return None
            stderr = proc.stderr.decode('utf-8', errors='replace').strip()
            raise FFprobeExecutionError(f'{self.recorded_file_path}: ffprobe exited with {proc.returncode}: {stderr}')
        if not result:
            raise FFprobeExecutionError(f'{self.recorded_file_path}: ffprobe returned no valid JSON.')
        return result


if __name__ == '__main__':
    # デバッグ用: 録画ファイルのパスを引数に取り、そのファイルのメタデータを解析する
    # Usage: uv run python -m app.metadata.MetadataAnalyzer /path/to/recorded_file.ts
    def main(recorded_file_path: Path = typer.Argument(..., exists=True, file_okay=True, dir_okay=False, readable=True, resolve_path=True)):
        LoadConfig(bypass_validation=True)  # 一度実行しておかないと設定値を参照できない
        metadata_analyzer = MetadataAnalyzer(recorded_file_path)
        try:
            result = metadata_analyzer.analyze()
        except (FFprobeExecutionError, OSError) as ex:
            logging.error(f'Could not analyze {recorded_file_path}: {ex}')
            return
        if result is not None:
            print(result)
        else:
            logging.error('Not a KonomiTV playable TS file.')
    typer.run(main)
