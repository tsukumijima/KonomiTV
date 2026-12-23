
import DPlayer from 'dplayer';

import PlayerManager from '@/services/player/PlayerManager';
import useSettingsStore from '@/stores/SettingsStore';


/**
 * ビデオ視聴時のスキップ (秒送り/秒戻し) ボタンと高速シークを提供し、スマホでの操作バーのボタン配置を整理する PlayerManager
 * あわせて、ビデオ視聴時に変更した再生速度を設定に保存し、次回の再生時に復元する
 * - コントロールバーに [30秒戻し] [10秒戻し] [再生] [10秒送り] [30秒送り] の並びでボタンを配置する
 * - 幅の狭いスマホの縦画面では、全画面ボタンを置く幅を空けるため [15秒戻し] [再生] [15秒送り] の 2 つだけにする
 * - 短押し: ボタンの秒数だけスキップ (連続タップは 220ms 以内を合算して 1 回のシークにまとめる)
 * - 長押し (480ms 以上): 8倍相当の高速シーク (0.25 秒ごとに 2 秒進める/戻す、音声はミュート)
 */
class SeekControlManager implements PlayerManager {

    // ユーザー操作により DPlayer 側で画質が切り替わった際、この PlayerManager の再起動が必要かどうかを PlayerController に示す値
    public readonly restart_required_when_quality_switched = false;

    // 高速シークとみなす長押し時間 (ミリ秒)
    private static readonly HOLD_THRESHOLD_MS = 480;
    // 高速シークのシーク間隔 (ミリ秒) と 1 回あたりの移動量 (秒)。250ms ごとに 2 秒 = 8 倍相当
    private static readonly FAST_SEEK_INTERVAL_MS = 250;
    private static readonly FAST_SEEK_STEP_SECONDS = 2;
    // 連続タップの合算ウィンドウ (ミリ秒)
    private static readonly SKIP_COALESCE_MS = 220;
    // スキップボタンを 15秒戻し / 15秒送り の 2 つだけにする、スマホ縦画面の最大幅 (px)
    private static readonly NARROW_PORTRAIT_MAX_WIDTH = 419;

    // DPlayer のインスタンス
    private readonly player: DPlayer;

    // 再生モード (Live: ライブ視聴, Video: ビデオ視聴)
    private readonly playback_mode: 'Live' | 'Video';

    // 追加したボタン要素
    private buttons: HTMLDivElement[] = [];

    // 合算待ちのスキップ量 (秒) と、その適用タイマー
    private pending_skip_seconds = 0;
    private skip_timer: ReturnType<typeof setTimeout> | null = null;

    // 高速シーク中かどうかと、そのタイマー類
    private is_fast_seeking = false;
    private fast_seek_timer: ReturnType<typeof setInterval> | null = null;
    private was_muted_before_fast_seek = false;

    // 再生速度の変更を設定に保存する ratechange イベントのハンドラー (destroy 時に解除するため保持)
    private rate_change_handler: (() => void) | null = null;

    // スマホ縦画面で左右のボタン列の高さを揃えるための監視
    private align_observer: ResizeObserver | null = null;
    private align_handler: (() => void) | null = null;

    /**
     * コンストラクタ
     * @param player DPlayer のインスタンス
     * @param playback_mode 再生モード (Live: ライブ視聴, Video: ビデオ視聴)
     */
    constructor(player: DPlayer, playback_mode: 'Live' | 'Video') {
        this.player = player;
        this.playback_mode = playback_mode;
    }


    /**
     * スキップボタンを追加し、操作バーのボタン配置を整える
     */
    public async init(): Promise<void> {

        // ビデオ視聴時のみ有効 (ライブ視聴では登録自体されないが、念のためガードする)
        if (this.playback_mode !== 'Video') {
            return;
        }

        // 万が一すでにボタンが存在していた場合は削除する
        for (const element of this.player.container.querySelectorAll('.dplayer-skip-icon')) {
            element.remove();
        }
        this.buttons = [];

        // 再生ボタンの要素を基準に、その前後にスキップボタンを挿入する
        const play_icon = this.player.container.querySelector('.dplayer-play-icon');
        if (play_icon === null) {
            console.warn('[SeekControlManager] Play icon not found. Skip buttons are disabled.');
            return;
        }


        // 再生ボタンの前に 30秒戻し / 10秒戻し、後ろに 10秒送り / 30秒送り を挿入する
        // 幅の狭いスマホの縦画面では、これら 4 つの代わりに 15秒戻し / 15秒送り の 2 つだけを表示する (表示の切り替えは CSS で行う)
        const back_large = this.createSkipButton(-30, '30秒戻し', 'dplayer-skip-icon--wide');
        const back_compact = this.createSkipButton(-15, '15秒戻し', 'dplayer-skip-icon--narrow');
        const back_small = this.createSkipButton(-10, '10秒戻し', 'dplayer-skip-icon--wide');
        play_icon.before(back_large, back_compact, back_small);
        const forward_small = this.createSkipButton(10, '10秒送り', 'dplayer-skip-icon--wide');
        const forward_compact = this.createSkipButton(15, '15秒送り', 'dplayer-skip-icon--narrow');
        const forward_large = this.createSkipButton(30, '30秒送り', 'dplayer-skip-icon--wide');
        play_icon.after(forward_small, forward_compact, forward_large);
        this.buttons = [back_large, back_compact, back_small, forward_small, forward_compact, forward_large];
        SeekControlManager.injectStyle();

        // スマホ縦画面では、右側のボタン列 (↻・字幕・設定) が左側 (スキップ・再生時間) より下にずれて表示されるため、
        // 実際の表示位置を測って右側の列を左側の高さに揃える
        let align_frame: number | null = null;
        this.align_handler = () => {
            if (align_frame !== null) return;
            align_frame = requestAnimationFrame(() => {
                align_frame = null;
                this.alignIconRows();
            });
        };
        this.align_observer = new ResizeObserver(this.align_handler);
        this.align_observer.observe(this.player.container);
        window.addEventListener('resize', this.align_handler);
        this.player.on('fullscreen', this.align_handler);
        this.player.on('fullscreen_cancel', this.align_handler);
        this.alignIconRows();

        // 前回変更した再生速度を復元する
        // 画質の切り替えなどで PlayerController が再生速度を引き継いだ場合はそちらを優先し、現在の再生速度が 1 倍のときだけ適用する
        const settings_store = useSettingsStore();
        const playback_speeds = this.player.options.playbackSpeed;
        const saved_rate = settings_store.settings.video_playback_rate;
        if (saved_rate !== 1 && playback_speeds.includes(saved_rate) && this.player.video.playbackRate === 1) {
            this.player.speed(saved_rate);
        }

        // 再生速度の変更を検知して設定に保存する
        // コメントの固定表示などで一時的に playbackRate を 0 にする場合があるため、再生速度の選択肢にある値だけを保存する
        this.rate_change_handler = () => {
            const rate = this.player.video.playbackRate;
            if (playback_speeds.includes(rate) && settings_store.settings.video_playback_rate !== rate) {
                settings_store.settings.video_playback_rate = rate;
            }
        };
        // 画質の切り替えでは video 要素が差し替えられるため、差し替え後の video 要素のイベントも通知する DPlayer 経由で受け取る
        this.player.on('ratechange', this.rate_change_handler);

        console.log('[SeekControlManager] Initialized.');
    }


    /**
     * 追加したボタンとイベントを破棄する
     */
    public async destroy(): Promise<void> {
        this.stopFastSeek();
        if (this.rate_change_handler !== null) {
            this.player.off('ratechange', this.rate_change_handler);
            this.rate_change_handler = null;
        }
        this.align_observer?.disconnect();
        this.align_observer = null;
        if (this.align_handler !== null) {
            window.removeEventListener('resize', this.align_handler);
            this.align_handler = null;
        }
        const icons_right = this.player.container.querySelector<HTMLElement>('.dplayer-icons-right');
        if (icons_right !== null) icons_right.style.removeProperty('transform');
        if (this.skip_timer !== null) {
            clearTimeout(this.skip_timer);
            this.skip_timer = null;
        }
        this.pending_skip_seconds = 0;
        for (const button of this.buttons) {
            button.remove();
        }
        this.buttons = [];
    }


    /**
     * スキップボタンの HTML 要素を生成し、押下イベントを登録する
     * @param delta_seconds スキップ量 (秒、負数で戻し)
     * @param label ボタンの aria-label
     * @param variant_class_name 画面幅に応じた表示の出し分けに使うクラス名
     */
    private createSkipButton(delta_seconds: number, label: string, variant_class_name: string): HTMLDivElement {
        const button = document.createElement('div');
        button.className = `dplayer-icon dplayer-skip-icon ${variant_class_name}`;
        button.setAttribute('aria-label', label);
        button.setAttribute('data-balloon-nofocus', '');
        button.setAttribute('data-balloon-pos', 'up');
        // Android TV のリモコン等でフォーカス移動・決定操作できるよう、ボタンとしてフォーカス可能にする
        button.setAttribute('tabindex', '0');
        button.setAttribute('role', 'button');
        const seconds = Math.abs(delta_seconds);
        const flip = delta_seconds > 0 ? ' transform="scale(-1,1) translate(-24,0)"' : '';
        button.innerHTML = `
            <span class="dplayer-icon-content">
                <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
                    <g${flip}>
                        <path d="M12 5V1.8L6.8 6 12 10.2V7c3.3 0 6 2.7 6 6s-2.7 6-6 6-6-2.7-6-6H4c0 4.4 3.6 8 8 8s8-3.6 8-8-3.6-8-8-8z"></path>
                    </g>
                    <text x="12" y="17.2" font-size="6.8" font-weight="700" text-anchor="middle" fill="#ffffff">${seconds}</text>
                </svg>
            </span>
        `;

        let hold_timer: ReturnType<typeof setTimeout> | null = null;
        let pointer_is_down = false;
        let fast_seek_started = false;

        button.addEventListener('pointerdown', (event) => {
            event.preventDefault();
            pointer_is_down = true;
            fast_seek_started = false;
            hold_timer = setTimeout(() => {
                // 押している間に destroy() でボタンが破棄された場合は、高速シークを開始しない
                if (pointer_is_down === false || this.buttons.includes(button) === false) return;
                fast_seek_started = true;
                this.startFastSeek(delta_seconds > 0 ? 1 : -1);
            }, SeekControlManager.HOLD_THRESHOLD_MS);
        });

        const finish_pointer = (event: Event) => {
            if (pointer_is_down === false) return;
            pointer_is_down = false;
            if (hold_timer !== null) {
                clearTimeout(hold_timer);
                hold_timer = null;
            }
            if (fast_seek_started) {
                fast_seek_started = false;
                this.stopFastSeek();
                event.preventDefault();
            } else if (event.type === 'pointerup') {
                this.queueSkip(delta_seconds);
            }
        };
        button.addEventListener('pointerup', finish_pointer);
        button.addEventListener('pointercancel', finish_pointer);
        button.addEventListener('pointerleave', finish_pointer);
        // pointer イベントで処理するため、click は伝播だけ止める
        button.addEventListener('click', (event) => {
            event.preventDefault();
            event.stopPropagation();
        });
        // リモコン・キーボードの決定キー (Enter / Space) でもスキップできるようにする
        // キーリピート (長押し) 時は OS 側のリピートで連続スキップになる
        button.addEventListener('keydown', (event) => {
            if (event.code === 'Enter' || event.code === 'Space') {
                event.preventDefault();
                event.stopPropagation();
                // キーリピート中は合算を待たずにその都度スキップする
                // 合算のタイマーはキーリピートのたびに延期されるため、待つとキーを離すまでシークされない
                if (event.repeat) {
                    this.applySeek(delta_seconds);
                    return;
                }
                this.queueSkip(delta_seconds);
            }
        });

        return button;
    }


    /**
     * スマホ縦画面のとき、右側のボタン列の縦位置を左側のボタン列 (スキップボタン) の中心に揃える
     * それ以外の画面では補正を解除する
     */
    private alignIconRows(): void {
        const container = this.player.container;
        const icons_right = container.querySelector<HTMLElement>('.dplayer-icons-right');
        if (icons_right === null) return;
        icons_right.style.removeProperty('transform');
        const is_portrait_phone = window.matchMedia('(max-width: 600px) and (orientation: portrait)').matches;
        const is_rotated = container.closest('[data-pseudo-rotated="true"]') !== null;
        if (is_portrait_phone === false || is_rotated) return;
        // 画面幅によって一部のスキップボタンは非表示 (高さ 0) になるため、表示されているものを基準にする
        const left_reference = Array.from(container.querySelectorAll<HTMLElement>('.dplayer-icons-left .dplayer-skip-icon'))
            .find(element => element.getBoundingClientRect().height > 0) ?? null;
        const right_reference = container.querySelector<HTMLElement>('.dplayer-icons-right .dplayer-setting-icon');
        if (left_reference === null || right_reference === null) return;
        const left_rect = left_reference.getBoundingClientRect();
        const right_rect = right_reference.getBoundingClientRect();
        if (left_rect.height === 0 || right_rect.height === 0) return;
        const delta = (left_rect.top + left_rect.height / 2) - (right_rect.top + right_rect.height / 2);
        if (Math.abs(delta) >= 1) {
            icons_right.style.setProperty('transform', `translateY(${delta.toFixed(1)}px)`);
        }
    }


    /**
     * スキップボタンの間隔と、スマホでのボタンの出し分けのスタイルを挿入する
     * スマホでは画面の向きと全画面かどうかに応じて、スキップボタンを詰めたり PiP・全画面・キャプチャボタンを隠したりして操作バーの幅を空ける
     * スタイルは destroy() 後も同じタブに残るため、ライブ視聴にもあるボタンの指定は録画再生 (.watch-container--video) に限定する
     */
    private static injectStyle(): void {
        const STYLE_ELEMENT_ID = 'seek-control-manager-style';
        if (document.getElementById(STYLE_ELEMENT_ID) !== null) return;
        const style = document.createElement('style');
        style.id = STYLE_ELEMENT_ID;
        style.textContent = `
            /* スキップボタンの幅 */
            .dplayer-controller .dplayer-icons.dplayer-icons-left .dplayer-skip-icon {
                width: 38px !important;
                padding-left: 6px !important;
                padding-right: 6px !important;
            }
            /* DPlayer の CSS がボタンの outline を消しているため、キーボードやリモコンで選択中のスキップボタンに枠線を表示する */
            .dplayer-controller .dplayer-icons .dplayer-skip-icon:focus-visible {
                outline: 2px solid rgba(255, 255, 255, 0.85) !important;
                outline-offset: -2px;
                border-radius: 6px;
            }
            /* 15秒戻し / 15秒送り は、幅の狭いスマホの縦画面でのみ表示する */
            .dplayer-controller .dplayer-icons.dplayer-icons-left .dplayer-skip-icon--narrow {
                display: none !important;
            }
            /* 幅の狭いスマホの縦画面: 全画面ボタンを置く幅を空けるため、スキップボタンを 15秒戻し / 15秒送り の 2 つにする
               (縦向きのまま全画面にして 90 度回転表示しているときは、操作バーが横長になるため 4 つのまま) */
            @media (max-width: ${SeekControlManager.NARROW_PORTRAIT_MAX_WIDTH}px) and (orientation: portrait) {
                .watch-container:not([data-pseudo-rotated="true"]) .dplayer-controller .dplayer-icons.dplayer-icons-left .dplayer-skip-icon--wide {
                    display: none !important;
                }
                .watch-container:not([data-pseudo-rotated="true"]) .dplayer-controller .dplayer-icons.dplayer-icons-left .dplayer-skip-icon--narrow {
                    display: inline-block !important;
                }
            }
            /* スマホ横画面: 全画面でないとき (番組情報パネル表示時) は PiP を隠す */
            @media (max-width: 960px) and (orientation: landscape) {
                /* 操作バーが狭いため、縦画面と同じくスキップボタン・再起動ボタン・ジャンプボタンを詰める */
                .watch-container:not(.watch-container--fullscreen) .dplayer-controller .dplayer-icons.dplayer-icons-left .dplayer-skip-icon {
                    width: 31px !important;
                    padding-left: 4px !important;
                    padding-right: 4px !important;
                    margin-left: -2px !important;
                    margin-right: -2px !important;
                }
                .watch-container--video:not(.watch-container--fullscreen) .dplayer-icons-right .dplayer-player-restart-icon {
                    width: 34px !important;
                    padding-left: 5px !important;
                    padding-right: 5px !important;
                }
                .watch-container:not(.watch-container--fullscreen) .dplayer-icons-left .comment-jump-button {
                    margin-left: 3px !important;
                    padding: 0 5px !important;
                    font-size: 12px !important;
                }
                .watch-container:not(.watch-container--fullscreen) .dplayer-icons-left .comment-jump-button svg {
                    display: none !important;
                }
                .watch-container--video:not(.watch-container--fullscreen) .dplayer-icons-right .dplayer-pip-icon {
                    display: none !important;
                }
            }
            /* スマホ縦画面: スキップボタンをさらに詰め、PiP ボタンは隠す (全画面ボタンは、縦向きのまま 90 度回転した全画面表示に入るために残す) */
            @media (max-width: 600px) and (orientation: portrait) {
                .dplayer-controller .dplayer-icons.dplayer-icons-left .dplayer-skip-icon {
                    width: 31px !important;
                    padding-left: 4px !important;
                    padding-right: 4px !important;
                    margin-left: -2px !important;
                    margin-right: -2px !important;
                }
                /* スキップボタンの間隔を広げた分、再起動ボタン・ジャンプボタン・再生時間を少し詰める */
                .watch-container--video .dplayer-icons-right .dplayer-player-restart-icon {
                    width: 34px !important;
                    padding-left: 5px !important;
                    padding-right: 5px !important;
                }
                .dplayer-controller .comment-jump-button {
                    margin-left: 1px !important;
                }
                .watch-container--video .dplayer-controller .dplayer-time {
                    font-size: 12.5px !important;
                }
                .watch-container--video .dplayer-icons-right .dplayer-pip-icon {
                    display: none !important;
                }
            }
            /* スマホでは、キャプチャボタンは横向きの全画面表示のときだけ表示する (番組情報パネル表示時などにボタンが重なるため) */
            @media (max-width: 960px) and (orientation: landscape), (max-width: 600px) and (orientation: portrait) {
                .watch-container--video:not(.watch-container--fullscreen) .dplayer-capture-icon,
                .watch-container--video:not(.watch-container--fullscreen) .dplayer-comment-capture-icon {
                    display: none !important;
                }
            }
            @media (max-width: 600px) and (orientation: portrait) {
                .watch-container--video:not([data-pseudo-rotated="true"]) .dplayer-capture-icon,
                .watch-container--video:not([data-pseudo-rotated="true"]) .dplayer-comment-capture-icon {
                    display: none !important;
                }
            }
        `;
        document.head.append(style);
    }


    /**
     * スキップを合算キューに入れ、短時間に連続した操作を 1 回のシークにまとめる
     * @param delta_seconds スキップ量 (秒、負数で戻し)
     */
    private queueSkip(delta_seconds: number): void {
        this.pending_skip_seconds += delta_seconds;
        if (this.skip_timer !== null) {
            clearTimeout(this.skip_timer);
        }
        this.skip_timer = setTimeout(() => {
            this.skip_timer = null;
            const delta = this.pending_skip_seconds;
            this.pending_skip_seconds = 0;
            if (delta !== 0) {
                this.applySeek(delta);
            }
        }, SeekControlManager.SKIP_COALESCE_MS);
    }


    /**
     * 再生可能範囲内にクランプしてシークする
     * @param delta_seconds 現在位置からの移動量 (秒、負数で戻し)
     */
    private applySeek(delta_seconds: number): void {
        const video = this.player.video;
        const end = this.getSeekableEndSeconds();
        const target = Math.min(Math.max(video.currentTime + delta_seconds, 0), end);
        if (Math.abs(target - video.currentTime) < 0.05) {
            return;
        }
        this.player.seek(target);
    }


    /**
     * 現在のメディアでシーク可能な末尾 (秒) を返す
     * 追いかけ再生中は seekable の末尾 (= 録画先端) を優先し、先端を超えたシークを防ぐ
     */
    private getSeekableEndSeconds(): number {
        const video = this.player.video;
        // 追いかけ再生中は duration が録画先端より先の値になることがあるため、seekable の末尾を先に参照する
        if (video.seekable.length > 0) {
            return Math.max(0, video.seekable.end(video.seekable.length - 1) - 0.1);
        }
        // seekable を取得できないときだけ、duration を代わりに使う
        if (Number.isFinite(video.duration) && video.duration > 0) {
            return Math.max(0, video.duration - 0.1);
        }
        return video.currentTime;
    }


    /**
     * 高速シークを開始する (音声をミュートし、一定間隔でシークを繰り返す)
     * @param direction 方向 (1: 早送り, -1: 巻き戻し)
     */
    private startFastSeek(direction: 1 | -1): void {
        if (this.is_fast_seeking) {
            return;
        }
        this.is_fast_seeking = true;
        const video = this.player.video;
        this.was_muted_before_fast_seek = video.muted;
        video.muted = true;
        this.player.notice(direction > 0 ? '高速早送り中 (長押し)' : '高速巻き戻し中 (長押し)');
        const step = direction * SeekControlManager.FAST_SEEK_STEP_SECONDS;
        this.applySeek(step);
        this.fast_seek_timer = setInterval(() => {
            // 先端・先頭に到達したらそれ以上は進めない (applySeek 側でクランプされる)
            this.applySeek(step);
        }, SeekControlManager.FAST_SEEK_INTERVAL_MS);
    }


    /**
     * 高速シークを終了し、ミュート状態を元に戻す
     */
    private stopFastSeek(): void {
        if (this.fast_seek_timer !== null) {
            clearInterval(this.fast_seek_timer);
            this.fast_seek_timer = null;
        }
        if (this.is_fast_seeking) {
            this.is_fast_seeking = false;
            this.player.video.muted = this.was_muted_before_fast_seek;
        }
    }
}

export default SeekControlManager;
