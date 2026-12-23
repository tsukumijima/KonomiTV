
import DPlayer from 'dplayer';

import PlayerManager from '@/services/player/PlayerManager';
import {
    COMMENT_JUMP_MARKERS,
    CommentJumpMarkerKey,
    ICommentForJump,
    ICommentJumpMarker,
    computeCommentDensity,
    findCommentJumpMarkers,
} from '@/utils/CommentJumpUtils';


/**
 * ビデオ視聴時に、過去ログコメントから算出した「コメントの勢い」波形と「ジャンプ」機能を提供する PlayerManager
 * komeview (https://github.com/nyumen/komeview) の勢い波形・マーカージャンプを移植したもの
 * - シークバーの上にコメントの勢い (10 秒窓のコメ/分) の波形をテーマカラーで重ねる
 * - ｷﾀ / OP / A / B / C / ED のマーカーをシークバー上に色付きの点で表示し、タップでその位置へ移動する
 * - コントロールバーに「次のマーカーまでの残り時間」付きのジャンプボタンを置く
 * - キーボード: J で次のマーカー、Shift + K / O / A / B / C / E で種類指定ジャンプ (KonomiTV 既存の K / E / C と衝突しないよう Shift 付き)
 */
class CommentJumpManager implements PlayerManager {

    public readonly restart_required_when_quality_switched = false;

    private static readonly STYLE_ELEMENT_ID = 'comment-jump-manager-style';
    // ジャンプ先の補正 (秒)。頭が切れないよう、どのマーカーもコメントが集まった位置の 3.5 秒手前へジャンプする
    private static readonly JUMP_OFFSET_SECONDS = -3.5;

    private readonly player: DPlayer;
    private readonly playback_mode: 'Live' | 'Video';
    // PlayerController が取得済みの過去ログコメントを返す関数 (未取得なら null)
    private readonly get_comments: () => ICommentForJump[] | null;
    // 録画の長さ (秒) を返す関数 (video.duration が確定する前の描画に使う)
    private readonly get_fallback_duration: () => number;

    private is_initialized = false;
    private markers: ICommentJumpMarker[] = [];
    private comments: ICommentForJump[] | null = null;
    private rendered_duration = 0;

    private wave_element: HTMLDivElement | null = null;
    private marker_layer_element: HTMLDivElement | null = null;
    private jump_button_element: HTMLDivElement | null = null;

    private readonly abort_controller_list: AbortController[] = [];
    private label_observer: ResizeObserver | null = null;

    constructor(
        player: DPlayer,
        playback_mode: 'Live' | 'Video',
        get_comments: () => ICommentForJump[] | null,
        get_fallback_duration: () => number,
    ) {
        this.player = player;
        this.playback_mode = playback_mode;
        this.get_comments = get_comments;
        this.get_fallback_duration = get_fallback_duration;
    }


    public async init(): Promise<void> {
        if (this.playback_mode !== 'Video') return;
        this.injectStyle();

        const bar_wrap = this.player.container.querySelector<HTMLElement>('.dplayer-bar-wrap');
        const time_element = this.player.container.querySelector<HTMLElement>('.dplayer-icons-left .dplayer-time');
        if (bar_wrap === null || time_element === null) {
            console.warn('[CommentJumpManager] Seek bar or time element not found. Comment jump is disabled.');
            return;
        }
        // 再初期化時に前回の要素が残っていれば消す
        this.player.container.querySelectorAll('.comment-jump-wave, .comment-jump-markers, .comment-jump-button').forEach((element) => element.remove());

        // 勢い波形 (シークバーの直上)
        this.wave_element = document.createElement('div');
        this.wave_element.className = 'comment-jump-wave';
        bar_wrap.prepend(this.wave_element);

        // マーカー点のレイヤー (シークバーと同じ位置)
        this.marker_layer_element = document.createElement('div');
        this.marker_layer_element.className = 'comment-jump-markers';
        bar_wrap.append(this.marker_layer_element);
        // シークバーの幅が変わったらラベルの重なりを計算し直す
        this.label_observer = new ResizeObserver(() => this.layoutMarkerLabels());
        this.label_observer.observe(this.marker_layer_element);

        // ジャンプボタン (再生時間表示の右)
        this.jump_button_element = document.createElement('div');
        this.jump_button_element.className = 'comment-jump-button';
        this.jump_button_element.setAttribute('role', 'button');
        this.jump_button_element.setAttribute('tabindex', '0');
        this.jump_button_element.hidden = true;
        time_element.after(this.jump_button_element);

        const abort = new AbortController();
        this.abort_controller_list.push(abort);
        const signal = abort.signal;

        // ジャンプボタン: DPlayer 側のクリック処理 (再生/一時停止など) に伝播させない
        for (const type of ['pointerdown', 'mousedown', 'touchstart']) {
            this.jump_button_element.addEventListener(type, (event) => event.stopPropagation(), { signal });
        }
        this.jump_button_element.addEventListener('click', (event) => {
            event.preventDefault();
            event.stopPropagation();
            this.jumpToNextMarker();
        }, { signal });
        this.jump_button_element.addEventListener('keydown', (event) => {
            if (event.code === 'Enter' || event.code === 'Space') {
                event.preventDefault();
                event.stopPropagation();
                this.jumpToNextMarker();
            }
        }, { signal });

        // 再生位置・長さの変化に合わせて表示を更新する
        // 画質の切り替えでは video 要素が差し替えられるため、差し替え後の video 要素のイベントも通知する DPlayer 経由で受け取る
        const on_update_jump_button = () => this.updateJumpButton();
        const on_render = () => this.render();
        this.player.on('timeupdate', on_update_jump_button);
        this.player.on('seeked', on_update_jump_button);
        this.player.on('durationchange', on_render);
        signal.addEventListener('abort', () => {
            this.player.off('timeupdate', on_update_jump_button);
            this.player.off('seeked', on_update_jump_button);
            this.player.off('durationchange', on_render);
        });

        // キーボードショートカット
        document.addEventListener('keydown', (event) => this.handleKeyDown(event), { signal });
        // Document Picture-in-Picture 中はプレイヤーが PiP ウインドウに移動し、キー入力も PiP ウインドウの document に届くため、そちらでも受け取る
        // PiP ウインドウの onenter は DocumentPiPManager が使っているため、addEventListener で登録する
        if ('documentPictureInPicture' in window) {
            const add_pip_key_listener = (pip_window: Window) => {
                pip_window.document.addEventListener('keydown', (event) => this.handleKeyDown(event), { signal });
            };
            if (documentPictureInPicture.window !== null) {
                add_pip_key_listener(documentPictureInPicture.window);
            }
            documentPictureInPicture.addEventListener('enter', (event) => add_pip_key_listener(event.window), { signal });
        }

        this.is_initialized = true;

        // すでにコメントを取得済みなら描画する (未取得なら PlayerController から setComments() で渡される)
        const comments = this.get_comments();
        if (comments !== null) {
            this.setComments(comments);
        }
        console.log('[CommentJumpManager] Initialized.');
    }


    public async destroy(): Promise<void> {
        for (const abort of this.abort_controller_list) abort.abort();
        this.label_observer?.disconnect();
        this.label_observer = null;
        this.abort_controller_list.length = 0;
        this.wave_element?.remove();
        this.marker_layer_element?.remove();
        this.jump_button_element?.remove();
        this.wave_element = null;
        this.marker_layer_element = null;
        this.jump_button_element = null;
        this.markers = [];
        this.comments = null;
        this.rendered_duration = 0;
        this.is_initialized = false;
    }


    /**
     * 過去ログコメントを受け取り、勢い波形とマーカーを算出・描画する
     * @param comments 過去ログコメント (time: 再生位置 [秒])
     */
    public setComments(comments: ICommentForJump[]): void {
        this.comments = comments;
        this.markers = findCommentJumpMarkers(comments);
        // 動画の長さが同じでもコメントが変われば波形とマーカーが変わるため、描画済みの長さを破棄して描画し直す
        this.rendered_duration = 0;
        if (this.is_initialized) {
            this.render();
        }
        console.log('[CommentJumpManager] Markers:', this.markers.map((m) => `${m.key}@${m.time.toFixed(1)}`).join(', '));
    }


    /** 描画に使う動画の長さ (秒) */
    private getDuration(): number {
        const duration = this.player.video.duration;
        if (Number.isFinite(duration) && duration > 0) return duration;
        return this.get_fallback_duration();
    }


    /** 勢い波形とマーカー点を描画し直す */
    private render(): void {
        if (this.comments === null || this.wave_element === null || this.marker_layer_element === null) return;
        const duration = this.getDuration();
        if (!(duration > 0)) return;
        // 長さがほぼ変わっていなければ描画し直さない (durationchange は細かく発火することがある)
        if (Math.abs(duration - this.rendered_duration) < 0.5 && this.wave_element.childElementCount > 0) {
            this.updateJumpButton();
            return;
        }
        this.rendered_duration = duration;

        // 勢い波形
        const density = computeCommentDensity(this.comments.map((comment) => comment.time), duration);
        this.wave_element.replaceChildren();
        if (density.bin_max > 0) {
            const count = density.bins.length;
            const points = density.bins.map((value, index) => {
                const x = (index / (count - 1)) * 100;
                const y = 100 - (value / density.bin_max) * 100;
                return `${x.toFixed(2)},${y.toFixed(2)}`;
            });
            const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
            svg.setAttribute('viewBox', '0 0 100 100');
            svg.setAttribute('preserveAspectRatio', 'none');
            const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
            path.setAttribute('d', `M0,100 L${points.join(' L')} L100,100 Z`);
            svg.append(path);
            this.wave_element.append(svg);
            this.wave_element.title =
                `コメント ${density.total.toLocaleString()} 件 / 最大 ${density.max_per_minute.toLocaleString()} コメ/分 / 平均 ${Math.round(density.average_per_minute).toLocaleString()} コメ/分`;
        }

        // マーカー点
        this.marker_layer_element.replaceChildren();
        for (const marker of this.markers) {
            const definition = COMMENT_JUMP_MARKERS.find((m) => m.key === marker.key)!;
            const dot = document.createElement('div');
            dot.className = 'comment-jump-marker';
            dot.style.left = `${Math.min(100, Math.max(0, (marker.time / duration) * 100))}%`;
            dot.style.setProperty('--comment-jump-marker-color', definition.color);
            dot.title = `${definition.short_label} へジャンプ`;
            // シークバーのすぐ下にラベル (ｷﾀ / OP / A など) を常に表示する
            const label = document.createElement('span');
            label.className = 'comment-jump-marker__label';
            label.textContent = definition.short_label;
            dot.append(label);
            for (const type of ['pointerdown', 'mousedown', 'touchstart']) {
                dot.addEventListener(type, (event) => event.stopPropagation());
            }
            dot.addEventListener('click', (event) => {
                event.preventDefault();
                event.stopPropagation();
                this.seekTo(this.getJumpTime(marker));
            });
            this.marker_layer_element.append(dot);
        }
        this.layoutMarkerLabels();
        this.updateJumpButton();
    }


    /**
     * マーカーのラベル同士が重ならないように配置する
     * 左から順に 1 段目に置き、直前のラベルと重なる場合は 2 段目に、それでも重なる場合は非表示にする
     */
    private layoutMarkerLabels(): void {
        if (this.marker_layer_element === null) return;
        const labels = [...this.marker_layer_element.querySelectorAll<HTMLElement>('.comment-jump-marker__label')];
        const row_right_edges = [-Infinity, -Infinity];
        for (const label of labels) {
            label.classList.remove('comment-jump-marker__label--row2', 'comment-jump-marker__label--hidden');
        }
        for (const label of labels) {
            const width = label.offsetWidth;
            if (width === 0) continue;  // 非表示中は測れないので次回に任せる
            // iPhone の疑似全画面ではプレイヤーごと回転するため、画面上の座標ではなくシークバー内の座標で測る
            // ラベルはマーカー点の中心に揃えて配置しており、マーカー点の中心は offsetLeft の位置にある
            const center = (label.parentElement as HTMLElement).offsetLeft;
            const rect = {left: center - width / 2, right: center + width / 2};
            const row = row_right_edges.findIndex((right_edge) => rect.left >= right_edge + 2);
            if (row === -1) {
                label.classList.add('comment-jump-marker__label--hidden');
                continue;
            }
            if (row === 1) {
                label.classList.add('comment-jump-marker__label--row2');
            }
            row_right_edges[row] = rect.right;
        }
    }


    /** ジャンプボタンの表示 (次のマーカーと残り時間) を更新する */
    private updateJumpButton(): void {
        if (this.jump_button_element === null) return;
        const next = this.getNextMarker();
        if (next === null) {
            this.jump_button_element.hidden = true;
            return;
        }
        const definition = COMMENT_JUMP_MARKERS.find((m) => m.key === next.key)!;
        const remaining = Math.max(0, Math.round(this.getJumpTime(next) - this.player.video.currentTime));
        const text = `${definition.short_label} ${Math.floor(remaining / 60)}:${String(remaining % 60).padStart(2, '0')}`;
        this.jump_button_element.hidden = false;
        this.jump_button_element.style.setProperty('--comment-jump-marker-color', definition.color);
        if (this.jump_button_element.dataset.text !== text) {
            this.jump_button_element.dataset.text = text;
            this.jump_button_element.innerHTML =
                '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 6.5v11l8-5.5zM13 6.5v11l8-5.5z"/></svg>' +
                '<span class="comment-jump-button__label"></span>';
            this.jump_button_element.querySelector('.comment-jump-button__label')!.textContent = text;
            this.jump_button_element.setAttribute('aria-label', `「${definition.short_label}」へジャンプ (残り ${text.split(' ')[1]})`);
            this.jump_button_element.title = `「${definition.short_label}」へジャンプ (J)`;
        }
    }


    /** 現在位置より後の最初のマーカー */
    private getNextMarker(): ICommentJumpMarker | null {
        const current = this.player.video.currentTime;
        // ジャンプ先 (補正後) で比較し、少し手前にジャンプした直後に同じマーカーが「次」にならないようにする
        return this.markers.find((marker) => this.getJumpTime(marker) > current + 0.5) ?? null;
    }


    /** 次のマーカーへジャンプする */
    private jumpToNextMarker(): void {
        const next = this.getNextMarker();
        if (next !== null) this.seekTo(this.getJumpTime(next));
    }


    /** 種類指定ジャンプ: 現在位置より後ろの直近の同種マーカーへ。無ければ先頭の出現へ戻る */
    private jumpToMarker(key: CommentJumpMarkerKey): void {
        const list = this.markers.filter((marker) => marker.key === key);
        if (list.length === 0) {
            const definition = COMMENT_JUMP_MARKERS.find((m) => m.key === key)!;
            this.player.notice(`「${definition.short_label}」のマーカーはありません。`);
            return;
        }
        const current = this.player.video.currentTime;
        this.seekTo(this.getJumpTime(list.find((marker) => this.getJumpTime(marker) > current + 0.5) ?? list[0]));
    }


    /** マーカーへのジャンプ先 (JUMP_OFFSET_SECONDS だけ手前に補正) */
    private getJumpTime(marker: ICommentJumpMarker): number {
        return Math.max(0, marker.time + CommentJumpManager.JUMP_OFFSET_SECONDS);
    }


    private seekTo(time: number): void {
        const duration = this.getDuration();
        const target = Math.min(Math.max(time, 0), duration > 0 ? duration - 0.1 : time);
        this.player.seek(target);
        this.updateJumpButton();
    }


    private handleKeyDown(event: KeyboardEvent): void {
        if (this.markers.length === 0 || event.ctrlKey || event.metaKey || event.altKey || event.repeat) return;
        // PiP ウインドウで押されたキーは、PiP ウインドウの document でフォーカスされている要素を確認する
        const active = ((event.currentTarget as Document | null) ?? document).activeElement;
        if (active instanceof HTMLInputElement || active instanceof HTMLTextAreaElement ||
            (active instanceof HTMLElement && active.isContentEditable)) return;
        if (event.code === 'KeyJ' && event.shiftKey === false) {
            event.preventDefault();
            this.jumpToNextMarker();
            return;
        }
        if (event.shiftKey) {
            const definition = COMMENT_JUMP_MARKERS.find((m) => m.shortcut_key === event.code);
            if (definition !== undefined) {
                event.preventDefault();
                this.jumpToMarker(definition.key);
            }
        }
    }


    /** この PlayerManager 用のスタイルを 1 度だけ挿入する */
    private injectStyle(): void {
        if (document.getElementById(CommentJumpManager.STYLE_ELEMENT_ID) !== null) return;
        const style = document.createElement('style');
        style.id = CommentJumpManager.STYLE_ELEMENT_ID;
        style.textContent = `
            .dplayer-bar-wrap .comment-jump-wave {
                position: absolute;
                left: 0;
                right: 0;
                bottom: 13px;
                height: 44px;
                pointer-events: none;
                opacity: 0.55;
            }
            .dplayer-bar-wrap .comment-jump-wave svg {
                display: block;
                width: 100%;
                height: 100%;
            }
            .dplayer-bar-wrap .comment-jump-wave svg path {
                fill: rgb(var(--v-theme-primary, 230, 79, 151)) !important;
            }
            .dplayer-bar-wrap .comment-jump-markers {
                position: absolute;
                left: 0;
                right: 0;
                top: 10px;
                height: 4px;
                pointer-events: none;
                /* iPhone の疑似全画面で回転中にシークバーへ重ねる range (z-index: 2) より上に配置し、マーカーをタップできるようにする */
                /* マーカー以外の部分は pointer-events: none のため、シークバーの操作は range が受け取る */
                z-index: 3;
            }
            .dplayer-bar-wrap .comment-jump-marker {
                position: absolute;
                top: 50%;
                width: 22px;
                height: 22px;
                transform: translate(-50%, -50%);
                pointer-events: auto;
                cursor: pointer;
            }
            .dplayer-bar-wrap .comment-jump-marker::before {
                content: '';
                position: absolute;
                left: 50%;
                top: 50%;
                width: 9px;
                height: 9px;
                border-radius: 50%;
                transform: translate(-50%, -50%);
                background: var(--comment-jump-marker-color);
                box-shadow: 0 0 0 1.5px rgba(0, 0, 0, 0.55);
            }
            .dplayer-bar-wrap .comment-jump-marker__label {
                position: absolute;
                left: 50%;
                top: 17px;
                transform: translateX(-50%);
                font-size: 10px;
                font-weight: 700;
                line-height: 1;
                white-space: nowrap;
                color: var(--comment-jump-marker-color);
                text-shadow: 0 0 2px rgba(0, 0, 0, 0.9), 0 0 4px rgba(0, 0, 0, 0.7);
                pointer-events: none;
            }
            .dplayer-bar-wrap .comment-jump-marker__label--row2 {
                top: 28px;
            }
            .dplayer-bar-wrap .comment-jump-marker__label--hidden {
                visibility: hidden;
            }
            /* スマホ縦画面ではシークバーが映像の下端にあり、2 段目のラベルが下の番組情報にかかるため 1 段だけにする */
            /* iPhone の疑似全画面で回転しているときは、横画面と同じくシークバーが操作ボタンの上にあるため 2 段とも表示する */
            @media (max-width: 600px) and (orientation: portrait) {
                .watch-container:not([data-pseudo-rotated="true"]) .dplayer-bar-wrap .comment-jump-marker__label--row2 {
                    visibility: hidden;
                }
            }
            .dplayer-icons-left .comment-jump-button {
                display: inline-flex;
                align-items: center;
                gap: 3px;
                height: 28px;
                margin: auto 0 auto 10px;
                padding: 0 10px 0 7px;
                border-radius: 14px;
                font-size: 13px;
                font-weight: 700;
                line-height: 1;
                white-space: nowrap;
                color: #fff;
                background: rgba(255, 255, 255, 0.14);
                border: 1.5px solid var(--comment-jump-marker-color);
                cursor: pointer;
                user-select: none;
                -webkit-tap-highlight-color: transparent;
                vertical-align: middle;
            }
            .dplayer-icons-left .comment-jump-button[hidden] {
                display: none;
            }
            .dplayer-icons-left .comment-jump-button:hover {
                background: rgba(255, 255, 255, 0.24);
            }
            .dplayer-icons-left .comment-jump-button svg {
                width: 16px;
                height: 16px;
                fill: var(--comment-jump-marker-color);
            }
            .dplayer-icons-left .comment-jump-button__label {
                font-variant-numeric: tabular-nums;
            }
            /* スマホ縦画面では幅が足りないため、アイコンを省いて細くする */
            @media (max-width: 600px) and (orientation: portrait) {
                .dplayer-icons-left .comment-jump-button {
                    margin-left: 3px;
                    padding: 0 5px;
                    height: 26px;
                    font-size: 11.5px;
                    letter-spacing: -0.2px;
                }
                .dplayer-icons-left .comment-jump-button svg {
                    display: none;
                }
            }
        `;
        document.head.append(style);
    }
}

export default CommentJumpManager;
