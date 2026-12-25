<template>
    <div class="route-container">
        <HeaderBar />
        <main>
            <Navigation />
            <div class="videos-home-container-wrapper">
                <SPHeaderBar />
                <div class="videos-home-container">
                    <Breadcrumbs :crumbs="[
                        { name: 'ホーム', path: '/' },
                        { name: 'ビデオをみる', path: '/videos/', disabled: true },
                    ]" />
                    <!-- 録画フォルダの空き容量 -->
                    <div class="videos-storage" v-if="storage !== undefined">
                        <div class="videos-storage__failed" v-if="storage === null">
                            <Icon icon="fluent:hard-drive-20-regular" width="18px" height="18px" />
                            <span class="ml-2">録画フォルダの空き容量を取得できませんでした。しばらくすると自動で再取得します。</span>
                        </div>
                        <div class="videos-storage__folder" v-for="folder in storage?.recorded_folders ?? []" :key="folder.path"
                            :class="{'videos-storage__folder--low': folder.free_bytes / folder.total_bytes < 0.1}">
                            <div class="videos-storage__heading">
                                <Icon icon="fluent:hard-drive-20-regular" width="18px" height="18px" />
                                <span class="videos-storage__label">空き容量</span>
                                <span class="videos-storage__path">{{folder.path}}</span>
                                <span class="videos-storage__value">
                                    <strong>{{formatBytes(folder.free_bytes)}}</strong> / {{formatBytes(folder.total_bytes)}}
                                </span>
                            </div>
                            <div class="videos-storage__bar">
                                <div class="videos-storage__bar-used" :style="{width: `${folder.used_bytes / folder.total_bytes * 100}%`}"></div>
                            </div>
                        </div>
                    </div>
                    <RecordedProgramList
                        class="videos-home-container__recent-programs"
                        :class="{'videos-home-container__recent-programs--loading': recent_programs.length === 0 && is_loading}"
                        title="新着の録画番組"
                        :programs="recent_programs"
                        :total="total_programs"
                        :hideSort="true"
                        :hidePagination="true"
                        :showMoreButton="true"
                        :showSearch="true"
                        :isLoading="is_loading"
                        :showEmptyMessage="!is_loading"
                        @more="$router.push('/videos/programs')" />
                    <RecordedProgramList
                        title="マイリスト"
                        :programs="mylist_programs"
                        :total="total_mylist_programs"
                        :hideSort="true"
                        :hidePagination="true"
                        :showMoreButton="true"
                        :showEmptyMessage="!is_loading"
                        :emptyIcon="'ic:round-playlist-play'"
                        :emptyMessage="'あとで観たい番組を<br class=\'d-sm-none\'>マイリストに保存できます。'"
                        :emptySubMessage="'録画番組の右上にある ＋ ボタンから、<br class=\'d-sm-none\'>番組をマイリストに追加できます。'"
                        :isLoading="is_loading"
                        :forMylist="true"
                        @more="$router.push('/mylist/')" />
                    <RecordedProgramList
                        title="視聴履歴"
                        :programs="watched_programs"
                        :total="total_watched_programs"
                        :hideSort="true"
                        :hidePagination="true"
                        :showMoreButton="true"
                        :showEmptyMessage="!is_loading"
                        :emptyIcon="'fluent:history-20-regular'"
                        :emptyMessage="'まだ視聴履歴がありません。'"
                        :emptySubMessage="'録画番組を30秒以上みると、<br class=\'d-sm-none\'>視聴履歴に追加されます。'"
                        :isLoading="is_loading"
                        :forWatchedHistory="true"
                        @more="$router.push('/watched-history/')" />
                </div>
            </div>
        </main>
    </div>
</template>
<script lang="ts" setup>

import { onMounted, ref, onUnmounted, watch } from 'vue';

import Breadcrumbs from '@/components/Breadcrumbs.vue';
import HeaderBar from '@/components/HeaderBar.vue';
import Navigation from '@/components/Navigation.vue';
import SPHeaderBar from '@/components/SPHeaderBar.vue';
import RecordedProgramList from '@/components/Videos/RecordedProgramList.vue';
import { IRecordedFoldersStorage, IRecordedProgram } from '@/services/Videos';
import Videos from '@/services/Videos';
import useSettingsStore from '@/stores/SettingsStore';
import useUserStore from '@/stores/UserStore';

// 最近録画された番組のリスト
const recent_programs = ref<IRecordedProgram[]>([]);
const total_programs = ref(0);

// マイリストの録画番組のリスト
const mylist_programs = ref<IRecordedProgram[]>([]);
const total_mylist_programs = ref(0);

// 視聴履歴の録画番組のリスト
const watched_programs = ref<IRecordedProgram[]>([]);
const total_watched_programs = ref(0);

const is_loading = ref(true);

// 録画フォルダの空き容量
// 取得前は undefined 、取得に失敗した場合は null
const storage = ref<IRecordedFoldersStorage | null | undefined>(undefined);

// 自動更新用の interval ID を保持
const autoRefreshInterval = ref<number | null>(null);

// ページを離れたかどうか
let isUnmounted = false;

// 自動更新の間隔 (ミリ秒)
const AUTO_REFRESH_INTERVAL = 30 * 1000;  // 30秒

// マイリストの変更を監視して即座に再取得
const settingsStore = useSettingsStore();
watch(() => settingsStore.settings.mylist, async () => {
    await fetchMylistPrograms();
}, { deep: true });

// 視聴履歴の変更を監視して即座に再取得
watch(() => settingsStore.settings.watched_history, async () => {
    await fetchWatchedPrograms();
}, { deep: true });

// 最近録画された番組を取得
const fetchRecentPrograms = async () => {
    const result = await Videos.fetchVideos('desc', 1);
    if (result) {
        recent_programs.value = result.recorded_programs.slice(0, 10);  // 最新10件のみ表示
        total_programs.value = result.total;
    }
};

// マイリストの録画番組を取得
const fetchMylistPrograms = async () => {
    // マイリストに登録されている録画番組の ID を取得
    const mylist_ids = settingsStore.settings.mylist
        .filter(item => item.type === 'RecordedProgram')
        .sort((a, b) => b.created_at - a.created_at)  // 新しい順
        .map(item => item.id);

    // マイリストが空の場合は早期リターン
    if (mylist_ids.length === 0) {
        mylist_programs.value = [];
        total_mylist_programs.value = 0;
        return;
    }

    // 録画番組を取得
    const result = await Videos.fetchVideos('ids', 1, mylist_ids);
    if (result) {
        mylist_programs.value = result.recorded_programs.slice(0, 4);  // 最新4件のみ表示
        total_mylist_programs.value = result.total;
    }
};

// 視聴履歴の録画番組を取得
const fetchWatchedPrograms = async () => {
    // 視聴履歴に登録されている録画番組の ID を取得
    const watched_ids = settingsStore.settings.watched_history
        .sort((a, b) => b.updated_at - a.updated_at)  // 最後に視聴した順
        .map(history => history.video_id);

    // 視聴履歴が空の場合は早期リターン
    if (watched_ids.length === 0) {
        watched_programs.value = [];
        total_watched_programs.value = 0;
        return;
    }

    // 録画番組を取得
    const result = await Videos.fetchVideos('ids', 1, watched_ids);
    if (result) {
        watched_programs.value = result.recorded_programs.slice(0, 4);  // 最新4件のみ表示
        total_watched_programs.value = result.total;
    }
};

// 録画フォルダの空き容量を取得
const fetchStorage = async () => {
    storage.value = await Videos.fetchStorage();
};

// バイト数を GB 単位 (1TB 以上は TB 単位) の文字列に変換する
const formatBytes = (bytes: number): string => {
    const gb = bytes / 1024 ** 3;
    if (gb >= 1024) {
        return `${(gb / 1024).toFixed(2)} TB`;
    }
    return `${gb.toFixed(1)} GB`;
};

// 各セクションの更新関数を管理するオブジェクト
const sectionUpdaters = {
    recentPrograms: fetchRecentPrograms,
    mylistPrograms: fetchMylistPrograms,
    watchedPrograms: fetchWatchedPrograms,
} as const;

// 全セクションの更新を実行
const updateAllSections = async () => {

    // 録画フォルダの空き容量は、番組一覧の表示とは独立して取得する
    // ネットワークドライブなどで容量の取得に時間がかかっても、番組一覧は取得できた時点ですぐに表示する
    fetchStorage();

    try {
        // 全セクションの更新関数を実行
        await Promise.all(Object.values(sectionUpdaters).map(updater => updater()));
        is_loading.value = false;
    } catch (error) {
        console.error('Failed to update sections:', error);
        is_loading.value = false;
    }
};

// 自動更新を開始
const startAutoRefresh = () => {
    if (autoRefreshInterval.value === null) {
        // 初回更新
        updateAllSections();
        // 定期更新を開始
        autoRefreshInterval.value = window.setInterval(updateAllSections, AUTO_REFRESH_INTERVAL);
    }
};

// 自動更新を停止
const stopAutoRefresh = () => {
    if (autoRefreshInterval.value !== null) {
        clearInterval(autoRefreshInterval.value);
        autoRefreshInterval.value = null;
    }
};

// 開始時に実行
onMounted(async () => {
    // 事前にログイン状態を同期（トークンがあればユーザー情報を取得）
    const userStore = useUserStore();
    await userStore.fetchUser();

    // ログイン状態の同期を待っている間にページを離れた場合は、自動更新を開始せずに終了する
    // コンポーネントのクリーンアップはすでに終わっているため、ここで開始すると自動更新が動き続けてしまう
    if (isUnmounted === true) {
        return;
    }
    startAutoRefresh();
});

// コンポーネントのクリーンアップ
onUnmounted(() => {
    isUnmounted = true;
    stopAutoRefresh();
});

</script>
<style lang="scss" scoped>

.videos-home-container-wrapper {
    display: flex;
    flex-direction: column;
    width: 100%;
    min-width: 0;  // サイドナビゲーション横のフレックス子要素を親幅内で縮め、タブレット縦画面でのはみ出しを防ぐ
}

.videos-home-container {
    display: flex;
    flex-direction: column;
    width: 100%;
    height: 100%;
    padding: 20px;
    margin: 0 auto;
    min-width: 0;
    max-width: 1000px;
    @include smartphone-horizontal {
        padding: 16px 20px !important;
    }
    @include smartphone-horizontal-short {
        padding: 16px 16px !important;
    }
    @include smartphone-vertical {
        padding-top: 8px !important;
        padding-left: 8px !important;
        padding-right: 8px !important;
        padding-bottom: 20px !important;
    }

    :deep(.recorded-program-list) {
        & + .recorded-program-list {
            margin-top: 28px;
            @include smartphone-vertical {
                margin-top: 16px;
            }
        }
    }

    // 録画フォルダの空き容量
    .videos-storage {
        margin-bottom: 20px;
        @include smartphone-vertical {
            margin-bottom: 12px;
            padding: 0 4px;
        }
        user-select: none;

        &__failed {
            display: flex;
            align-items: center;
            font-size: 13.5px;
            color: rgb(var(--v-theme-text-darken-1));
        }

        &__folder + .videos-storage__folder {
            margin-top: 10px;
        }

        &__heading {
            display: flex;
            align-items: center;
            gap: 6px;
            font-size: 13.5px;
            color: rgb(var(--v-theme-text-darken-1));
            @include smartphone-vertical {
                flex-wrap: wrap;
            }
            svg {
                flex-shrink: 0;
            }
        }

        &__label {
            flex-shrink: 0;
        }

        // 似た名前の録画フォルダを見分けられるよう、長いパスは省略せずに折り返して全体を表示する
        &__path {
            min-width: 0;
            overflow-wrap: anywhere;
            // 横幅の狭いスマホの縦画面では、空き容量の下の行に幅いっぱいで表示する
            @include smartphone-vertical {
                order: 1;
                flex-basis: 100%;
                font-size: 12px;
            }
        }

        &__value {
            flex-shrink: 0;
            margin-left: auto;
            white-space: nowrap;
            strong {
                color: rgb(var(--v-theme-text));
                font-size: 15px;
            }
        }

        &__bar {
            height: 6px;
            margin-top: 6px;
            border-radius: 3px;
            background: rgb(var(--v-theme-background-lighten-2));
            overflow: hidden;
        }

        &__bar-used {
            height: 100%;
            border-radius: 3px;
            background: rgb(var(--v-theme-primary));
        }

        // 空き容量が全体の 10% を切ったら赤色で表示する
        &__folder--low .videos-storage__value strong {
            color: rgb(var(--v-theme-error));
        }
        &__folder--low .videos-storage__bar-used {
            background: rgb(var(--v-theme-error));
        }
    }

    &__recent-programs.videos-home-container__recent-programs--loading {
        // ローディング中にちらつかないように
        :deep(.recorded-program-list__grid) {
            height: calc(125px * 10);
            @include smartphone-vertical {
                height: calc(100px * 10);
            }
        }
    }
}

</style>
