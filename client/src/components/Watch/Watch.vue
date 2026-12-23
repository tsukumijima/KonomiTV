<template>
    <div class="route-container">
        <main ref="watchContainer" class="watch-container" :class="{
                'watch-container--control-display': playerStore.is_control_display,
                'watch-container--panel-display': Utils.isSmartphoneVertical() || Utils.isTabletVertical() ? true : playerStore.is_panel_display,
                'watch-container--fullscreen': playerStore.is_fullscreen,
                'watch-container--pseudo-fullscreen': playerStore.is_pseudo_fullscreen,
                'watch-container--document-pip': playerStore.is_document_pip,
                'watch-container--video': playback_mode === 'Video',
            }">
            <button v-if="playerStore.is_pseudo_fullscreen" v-show="playerStore.is_control_display" class="pseudo-fullscreen-exit"
                type="button" aria-label="全画面を終了" title="全画面を終了" @click.stop="exitPseudoFullscreen">
                <svg class="pseudo-fullscreen-exit__icon" viewBox="0 0 24 24" aria-hidden="true" fill="none">
                    <path d="M3 9h6V3M15 3v6h6M21 15h-6v6M9 21v-6H3"
                        stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />
                </svg>
            </button>
            <WatchNavigation />
            <div class="watch-content"
                 @mousemove="playerStore.event_emitter.emit('SetControlDisplayTimer', {event: $event, is_player_region_event: true})"
                 @touchmove="playerStore.event_emitter.emit('SetControlDisplayTimer', {event: $event, is_player_region_event: true})"
                 @click="playerStore.event_emitter.emit('SetControlDisplayTimer', {event: $event, is_player_region_event: true})">
                <WatchHeader :playback_mode="playback_mode" />
                <WatchPlayer :playback_mode="playback_mode" />
            </div>
            <WatchPanel :playback_mode="playback_mode" />
        </main>
        <KeyboardShortcutList :playback_mode="playback_mode" />
        <LShapedScreenCropSettings />
    </div>
</template>
<script lang="ts">

import { mapStores } from 'pinia';
import { defineComponent, PropType } from 'vue';

import WatchHeader from '@/components/Watch/Header.vue';
import KeyboardShortcutList from '@/components/Watch/KeyboardShortcutList.vue';
import LShapedScreenCropSettings from '@/components/Watch/LShapedScreenCropSettings.vue';
import WatchNavigation from '@/components/Watch/Navigation.vue';
import WatchPanel from '@/components/Watch/Panel.vue';
import WatchPlayer from '@/components/Watch/Player.vue';
import { CreatePseudoFullscreenLayout } from '@/services/player/PseudoFullscreenLayout';
import usePlayerStore from '@/stores/PlayerStore';
import useSettingsStore from '@/stores/SettingsStore';
import Utils from '@/utils';

// ライブ視聴・ビデオ視聴共通の視聴画面
export default defineComponent({
    name: 'Watch',
    components: {
        KeyboardShortcutList,
        LShapedScreenCropSettings,
        WatchHeader,
        WatchNavigation,
        WatchPanel,
        WatchPlayer,
    },
    props: {
        playback_mode: {
            type: String as PropType<'Live' | 'Video'>,
            required: true,
        },
    },
    data() {
        return {
            // ユーティリティをテンプレートで使えるように
            Utils: Object.freeze(Utils),
            pseudoFullscreenCleanup: null as (() => void) | null,
        };
    },
    methods: {
        // DPlayer の既存終了処理へ戻し、動画や再生位置はそのまま保つ。
        exitPseudoFullscreen() {
            const container = this.$refs.watchContainer as HTMLElement | undefined;
            container?.querySelector<HTMLElement>('.dplayer-full-icon')?.click();
        },
    },
    computed: {
        ...mapStores(usePlayerStore, useSettingsStore),
    },
    watch: {
        // 視聴画面が存在する間だけスクロールを抑え、通常ページへ戻す際は解除する
        'playerStore.is_pseudo_fullscreen': {
            immediate: true,
            handler(isPseudoFullscreen: boolean) {
                document.documentElement.classList.toggle('watch-pseudo-fullscreen', isPseudoFullscreen);
                this.pseudoFullscreenCleanup?.();
                this.pseudoFullscreenCleanup = null;
                if (isPseudoFullscreen) {
                    this.$nextTick(() => {
                        if (!this.playerStore.is_pseudo_fullscreen) return;
                        this.pseudoFullscreenCleanup?.();
                        const container = this.$refs.watchContainer as HTMLElement | undefined;
                        if (container) this.pseudoFullscreenCleanup = CreatePseudoFullscreenLayout(container);
                    });
                }
            },
        },
        // 前回視聴画面を開いた際にパネルが表示されていたかどうかを随時保存する
        'playerStore.is_panel_display': {
            handler() {
                this.settingsStore.settings.showed_panel_last_time = this.playerStore.is_panel_display;
            }
        }
    },
    // 開始時に実行
    created() {

        // Virtual Keyboard API に対応している場合は、仮想キーボード周りの操作を自力で行うことをブラウザに伝える
        // この視聴画面のみ
        if ('virtualKeyboard' in navigator) {
            navigator.virtualKeyboard.overlaysContent = true;
            // 仮想キーボードが表示されたり閉じられたときのイベント
            navigator.virtualKeyboard.ongeometrychange = (event) => {
                if (event.target.boundingRect.width === 0 && event.target.boundingRect.height === 0) {
                    this.playerStore.is_virtual_keyboard_display = false;
                } else {
                    this.playerStore.is_virtual_keyboard_display = true;
                }
            };
        }

        // PlayerStore に視聴画面を開いたことを伝える
        // 視聴画面に入るまでに変更されているかもしれない初期値を反映させる
        this.playerStore.startWatching();
    },
    // 終了前に実行
    beforeUnmount() {

        this.pseudoFullscreenCleanup?.();
        this.pseudoFullscreenCleanup = null;
        document.documentElement.classList.remove('watch-pseudo-fullscreen');

        // PlayerStore に視聴画面を閉じたことを伝える
        this.playerStore.stopWatching();

        // 仮想キーボード周りの操作をブラウザに戻す
        if ('virtualKeyboard' in navigator) {
            navigator.virtualKeyboard.overlaysContent = false;
        }
    }
});

</script>
<style lang="scss">

// Safari のブラウザ UI は残し、現在表示可能な領域にプレイヤー全体を収める
html.watch-pseudo-fullscreen,
html.watch-pseudo-fullscreen body {
    overflow: hidden !important;
    overscroll-behavior: none;
}

.watch-container.watch-container--fullscreen.watch-container--pseudo-fullscreen {
    position: fixed;
    top: var(--pseudo-top, 0px);
    left: var(--pseudo-left, 0px);
    z-index: 1000;
    box-sizing: border-box;
    min-width: 0 !important;
    min-height: 0 !important;
    width: var(--pseudo-width, 100%) !important;
    height: var(--pseudo-height, 100dvh) !important;
    // 横向き iPhone では下端の Home Indicator 分の余白を取らず、映像を画面の高さいっぱいに表示する
    padding: env(safe-area-inset-top) env(safe-area-inset-right) 0px env(safe-area-inset-left);
    background: rgb(var(--v-theme-black));
    transition: none;

    // パネルの保存済み表示設定は変えず、この表示中だけ映像領域を優先する
    .watch-navigation, .watch-panel {
        display: none !important;
    }
    .watch-content, .watch-player, .watch-player__dplayer {
        width: 100%;
        height: 100%;
        min-height: 0;
        aspect-ratio: auto;
    }
    .watch-content {
        flex: 1;
    }
}

// 縦長 viewport のときだけ外側コンテナを一度回転し、字幕・情報・操作 UI をまとめて配置する。
.watch-container.watch-container--fullscreen.watch-container--pseudo-fullscreen[data-pseudo-rotated="true"] {
    transform: rotate(90deg);
    transform-origin: top left;
    padding: env(safe-area-inset-right) env(safe-area-inset-bottom) env(safe-area-inset-left) env(safe-area-inset-top);

    // 回転中は画面の向きが縦のままのため、スマホ縦画面向けのスタイルが横長のプレイヤーにも適用される
    // シークバーは、スマホ縦画面向けのプレイヤーの下辺ではなく、横画面と同じく操作ボタンの上に配置する
    .watch-player__dplayer.dplayer-mobile .dplayer-controller .dplayer-bar-wrap {
        left: auto !important;
        bottom: 51px !important;
        z-index: auto;
    }
    // 設定パネルのカバーは、スマホ縦画面で画面下部に重ねて表示する設定パネル用のため非表示にする
    // 全画面では設定パネルはプレイヤー内に表示され、カバーが上に重なるとタップを受け取ってしまう
    .watch-player__dplayer-setting-cover {
        display: none;
    }
}

// 端末の縮小表示でもタップしやすい、独立した終了ボタン。
.pseudo-fullscreen-exit {
    position: absolute;
    top: calc(env(safe-area-inset-top) + var(--pseudo-exit-size, 48px) * 1.25);
    right: calc(env(safe-area-inset-right) + var(--pseudo-exit-size, 48px) * .25);
    z-index: 20;
    display: flex;
    align-items: center;
    justify-content: center;
    width: var(--pseudo-exit-size, 48px);
    height: var(--pseudo-exit-size, 48px);
    padding: 0;
    border: 0;
    border-radius: 6px;
    background: transparent;
    color: rgb(var(--v-theme-text));
    opacity: .8;
    line-height: 1;
    cursor: pointer;
    touch-action: manipulation;
    &:hover, &:focus-visible { opacity: 1; background: rgba(255, 255, 255, .08); }
    &:focus-visible { outline: 2px solid currentColor; outline-offset: 2px; }
    &__icon {
        width: calc(var(--pseudo-exit-size, 48px) * .5);
        height: calc(var(--pseudo-exit-size, 48px) * .5);
        filter: drop-shadow(0 1px 2px rgba(0, 0, 0, .65));
    }
}

[data-pseudo-rotated="true"] .pseudo-fullscreen-exit {
    top: calc(env(safe-area-inset-right) + var(--pseudo-exit-size, 48px) * 1.25);
    right: calc(env(safe-area-inset-bottom) + var(--pseudo-exit-size, 48px) * .25);
}

.pseudo-rotated-range {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    min-height: 20px;
    margin: 0;
    z-index: 2;
    opacity: .001;
    cursor: pointer;
    &:focus-visible { opacity: 1; outline: 2px solid currentColor; }
    &[hidden] { display: none !important; }
}
// 上書きしたいスタイル

// コントロール表示時
.watch-container.watch-container--control-display {
    .watch-player__dplayer {
        .dplayer-controller-mask, .dplayer-controller {
            opacity: 1 !important;
            visibility: visible !important;
            .dplayer-comment-box {
                left: calc(68px + 20px);
                @include tablet-vertical {
                    left: calc(0px + 16px);
                }
                @include smartphone-horizontal {
                    left: calc(0px + 16px);
                }
                @include smartphone-vertical {
                    left: calc(0px + 16px);
                }
            }
        }
        .dplayer-notice {
            left: calc(68px + 30px);
            bottom: 62px;
            @include tablet-vertical {
                left: calc(0px + 16px);
                bottom: 62px !important;
            }
            @include smartphone-horizontal {
                left: calc(0px + 16px);
            }
            @include smartphone-vertical {
                left: calc(0px + 16px);
                bottom: 62px !important;
            }
        }
        .dplayer-info-panel {
            top: 82px;
            left: calc(68px + 30px);
            @include tablet-horizontal {
                left: calc(0px + 16px);
            }
            @include smartphone-horizontal {
                left: calc(0px + 16px);
            }
            @include smartphone-vertical {
                left: calc(0px + 16px);
            }
        }
        .dplayer-comment-setting-box {
            left: calc(68px + 20px);
            @include tablet-vertical {
                left: calc(0px + 16px);
            }
            @include smartphone-horizontal {
                left: calc(0px + 16px);
            }
            @include smartphone-vertical {
                left: calc(0px + 16px);
            }
        }
        .dplayer-mobile .dplayer-mobile-icon-wrap {
            opacity: 0.7 !important;
            visibility: visible !important;
        }
    }
}

// コントロール非表示時
.watch-container:not(.watch-container--control-display) {
    .watch-player__dplayer {
        .dplayer-danmaku {
            max-height: 100% !important;
            aspect-ratio: 16 / 9 !important;
        }
        .dplayer-notice {
            bottom: 20px !important;
        }
    }
}

// 非フルスクリーン時
.watch-container:not(.watch-container--fullscreen) {
    .watch-player__dplayer.dplayer-mobile {
        .dplayer-setting-box {
            @include smartphone-vertical {
                // スマホ縦画面かつ非フルスクリーン時のみ、設定パネルを画面下部にオーバーレイ配置
                position: fixed;
                left: 0px !important;
                right: 0px !important;
                bottom: env(safe-area-inset-bottom) !important;  // iPhone X 以降の Home Indicator の高さ分
                width: 100% !important;
                height: 100% !important;
                background: rgb(var(--v-theme-background));
                transform: translateY(40%) !important;
                z-index: 100 !important;
            }
            &.dplayer-setting-box-open {
                transform: translateY(0%) !important;
            }
        }
    }
}
// フルスクリーン時
.watch-container.watch-container--fullscreen {
    .watch-player__dplayer {
        .dplayer-controller {
            padding-left: 20px !important;
        }
        &.dplayer-mobile .dplayer-controller {
            padding-left: 30px !important;
            @include tablet-vertical {
                padding-left: 16px !important;
            }
            @include smartphone-horizontal {
                padding-left: 16px !important;
            }
            @include smartphone-vertical {
                padding-left: 16px !important;
            }
        }
        .dplayer-comment-box, .dplayer-comment-setting-box {
            left: 20px !important;
            @include tablet-vertical {
                left: 16px !important;
            }
            @include smartphone-horizontal {
                left: 16px !important;
            }
            @include smartphone-vertical {
                left: 16px !important;
            }
        }
    }
    // 全画面時もナビゲーションの代わりに「戻る」ボタンを表示し、一覧へ戻れるようにする
    .watch-header__back-icon {
        display: flex !important;
        position: relative !important;
        align-items: center;
        justify-content: center;
        flex-shrink: 0;
        width: 40px;
        height: 40px;
        left: -8px;
        padding: 6px;
        margin-right: -3px;
        border-radius: 50%;
        color: rgb(var(--v-theme-text));
    }
}

// フルスクリーン時 + コントロール表示時
.watch-container.watch-container--fullscreen.watch-container--control-display {
    .watch-player__dplayer {
        .dplayer-notice, .dplayer-info-panel {
            left: 30px !important;
            @include tablet-vertical {
                left: 16px !important;
            }
            @include smartphone-horizontal {
                left: 16px !important;
            }
            @include smartphone-vertical {
                left: 16px !important;
            }
        }
    }
}

// Document Picture-in-Picture 時
.watch-container.watch-container--document-pip {
    // ナビゲーションを強制表示
    .watch-navigation {
        opacity: 1 !important;
        visibility: visible !important;
    }
}

// ビデオ視聴時 + コントロール表示時のみ適用されるスタイル
.watch-container.watch-container--video.watch-container--control-display {
    .watch-player__dplayer {
        .dplayer-notice {
            bottom: 74px !important;
        }
        &.dplayer-mobile .dplayer-notice {
            bottom: 71px !important;
            @include smartphone-vertical {
                bottom: 50px !important;
            }
        }
    }
}

// ビデオ視聴時 + フルスクリーン時のみ適用されるスタイル
.watch-container.watch-container--video.watch-container--fullscreen {
    .watch-player__dplayer {
        .dplayer-bar-wrap {
            width: calc(100% - (18px * 2)) !important;
        }
        &.dplayer-mobile .dplayer-bar-wrap {
            width: calc(100% - (30px * 2));
            @include tablet-horizontal {
                width: calc(100% - (30px * 2)) !important;
            }
            @include tablet-vertical {
                width: calc(100% - (18px * 2)) !important;
            }
            @include smartphone-horizontal {
                width: calc(100% - (18px * 2)) !important;
            }
            @include smartphone-vertical {
                width: calc(100% - (18px * 2)) !important;
            }
        }
    }
}

// Document Picture-in-Picture 時の「ピクチャー イン ピクチャーを再生しています」のテキスト
.watch-container {
    .playing-in-pip {
        display: flex;
        flex-direction: column;
        gap: 20px;
        align-items: center;
        justify-content: center;
        width: 100%;
        color: rgb(var(--v-theme-text-darken-1));
        font-size: 24px;
        padding: 20px;
        @include smartphone-vertical {
            aspect-ratio: 16 / 9;
        }

        &__close-button {
            padding: 12px 16px;
            border-radius: 8px;
            font-size: 15px;
            background: rgb(var(--v-theme-background-lighten-1));
            transition: background-color 0.15s;
            cursor: pointer;

            &:hover {
                background: rgb(var(--v-theme-background-lighten-2));
            }
        }
    }
}

</style>
<style lang="scss" scoped>

.route-container {
    height: 100vh !important;
    height: 100dvh !important;
    border-bottom: env(safe-area-inset-bottom) solid rgb(var(--v-theme-background));  // Home Indicator 分浮かせる余白の背景色
    background: rgb(var(--v-theme-black)) !important;
    overflow: hidden;
    // タブレット横画面・スマホ横画面のみ Home Indicator 分浮かせる余白の背景色を rgb(var(--v-theme-black)) にする
    // 映像の左右の黒い余白と背景色を合わせる
    @include tablet-horizontal {
        border-bottom: env(safe-area-inset-bottom) solid rgb(var(--v-theme-black));
        // 横画面ではカメラ (ノッチ / Dynamic Island) を避けるため左の Safe Area 分の余白を空ける
        // 右側は番組情報パネル側なので余白を空けず、その分を映像の表示領域に回す
        border-left: env(safe-area-inset-left) solid rgb(var(--v-theme-black));
    }
    @include smartphone-horizontal {
        border-bottom: env(safe-area-inset-bottom) solid rgb(var(--v-theme-black));
        // 横画面ではカメラ (ノッチ / Dynamic Island) を避けるため左の Safe Area 分の余白を空ける
        // 右側は番組情報パネル側なので余白を空けず、その分を映像の表示領域に回す
        border-left: env(safe-area-inset-left) solid rgb(var(--v-theme-black));
    }
}

.watch-container {
    display: flex;
    width: calc(100% + 352px);  // パネルの幅分はみ出す
    height: 100%;
    transition: width 0.4s cubic-bezier(0.26, 0.68, 0.55, 0.99);
    @include tablet-vertical {
        flex-direction: column;
        width: 100%;
    }
    @include smartphone-horizontal {
        width: calc(100% + 310px); // パネルの幅分はみ出す
    }
    @include smartphone-vertical {
        flex-direction: column;
        width: 100%;
    }

    // コントロール表示時
    &.watch-container--control-display {
        .watch-content {
            cursor: auto !important;
        }
        .watch-navigation, .watch-header {
            opacity: 1 !important;
            visibility: visible !important;
        }
        // :deep() で子コンポーネントにも CSS が効くようにする
        // ref: https://qiita.com/buntafujikawa/items/b1703a2a4344fd326fe0
        .watch-player :deep() {
            .watch-player__button {
                opacity: 1 !important;
                visibility: visible !important;
            }
        }
    }

    // パネル表示時
    &.watch-container--panel-display {
        width: 100%;  // 画面幅に収めるように

        // パネルアイコンをハイライト
        .switch-button-panel .switch-button-icon {
            color: rgb(var(--v-theme-primary));
        }

        // タッチデバイスのみ、content-visibility: visible で明示的にパネルを描画する
        .watch-panel {
            @media (hover: none) {
                content-visibility: auto;
            }
        }
    }
    @include tablet-vertical {
        width: 100%;
        .watch-panel {
            @media (hover: none) {
                content-visibility: auto;
            }
        }
    }
    @include smartphone-vertical {
        width: 100%;
        .watch-panel {
            @media (hover: none) {
                content-visibility: auto;
            }
        }
    }

    // フルスクリーン時
    &.watch-container--fullscreen {

        // ナビゲーションを非表示
        .watch-navigation {
            display: none;
        }
        // ナビゲーションの分の余白を削除
        .watch-content {
            .watch-header {
                padding-left: 30px;
                @include tablet-vertical {
                    padding-left: 16px;
                }
                @include smartphone-horizontal {
                    padding-left: 16px;
                }
                @include smartphone-horizontal {
                    padding-left: 16px;
                }
            }
        }
    }

    .watch-content {
        display: flex;
        position: relative;
        width: 100%;
        cursor: none;
        @include smartphone-vertical {
            z-index: 5;  // スマホ縦画面のみ、シークバーのつまみを少しはみ出るように配置する
        }
    }
}

</style>
