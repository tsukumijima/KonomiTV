<template>
    <div class="route-container">
        <HeaderBar />
        <main>
            <Navigation />
            <div class="recorded-programs-container-wrapper">
                <SPHeaderBar />
                <div class="recorded-programs-container">
                    <Breadcrumbs :crumbs="[
                        { name: 'ホーム', path: '/' },
                        { name: 'ビデオをみる', path: '/videos/' },
                        { name: '録画番組一覧', path: '/videos/programs', disabled: true },
                    ]" />
                    <RecordedProgramList
                        :title="Utils.isSmartphoneVertical() ? '録画番組' : '録画番組一覧'"
                        :programs="programs"
                        :total="view_mode === 'Series' ? series_list.length : total_programs"
                        :page="current_page"
                        :sortOrder="sort_order"
                        :sortItems="view_mode === 'Series' ? [
                            { title: '新しい順', value: 'desc' },
                            { title: '古い順', value: 'asc' },
                        ] : undefined"
                        :isLoading="is_loading"
                        :showBackButton="true"
                        :showEmptyMessage="!is_loading"
                        :emptyIcon="is_failed ? 'fluent:warning-20-regular' : undefined"
                        :emptyMessage="is_failed ? '録画番組を読み込めませんでした。' : undefined"
                        :emptySubMessage="is_failed ? 'ページを再読み込みするか、時間をおいてもう一度開いてください。' : undefined"
                        @update:page="updatePage"
                        @update:sortOrder="updateSortOrder($event as SortOrder)">
                        <template #actions>
                            <!-- 録画ごとの表示と、作品ごとにまとめた表示を切り替える (Google ドライブと同じく、切り替え先の表示のアイコンを表示する) -->
                            <v-btn class="recorded-programs-view-mode" variant="flat" color="background-lighten-1" rounded="lg"
                                :aria-label="view_mode === 'Series' ? '録画ごとに表示' : 'シリーズごとに表示'"
                                :title="view_mode === 'Series' ? '録画ごとに表示' : 'シリーズごとに表示'"
                                @click="updateViewMode(view_mode === 'Series' ? 'Program' : 'Series')">
                                <Icon :icon="view_mode === 'Series' ? 'fluent:list-20-regular' : 'fluent:stack-20-regular'" width="22px" height="22px" />
                            </v-btn>
                        </template>
                        <template v-if="view_mode === 'Series'" #items>
                            <!-- 録画が 1 件だけの作品は、まとめずにその録画をそのまま表示する -->
                            <template v-for="series in displaySeriesList" :key="series.title">
                                <RecordedProgram v-if="series.programs.length === 1" :program="series.programs[0]"
                                    @deleted="handleSeriesProgramDeleted" />
                                <RecordedSeries v-else :seriesTitle="series.title" :programs="series.programs" />
                            </template>
                        </template>
                    </RecordedProgramList>
                </div>
            </div>
        </main>
    </div>
</template>
<script lang="ts" setup>

import { computed, onMounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';

import Breadcrumbs from '@/components/Breadcrumbs.vue';
import HeaderBar from '@/components/HeaderBar.vue';
import Navigation from '@/components/Navigation.vue';
import SPHeaderBar from '@/components/SPHeaderBar.vue';
import RecordedProgram from '@/components/Videos/RecordedProgram.vue';
import RecordedProgramList from '@/components/Videos/RecordedProgramList.vue';
import RecordedSeries from '@/components/Videos/RecordedSeries.vue';
import { IRecordedProgram, SortOrder } from '@/services/Videos';
import Videos from '@/services/Videos';
import useSettingsStore from '@/stores/SettingsStore';
import useUserStore from '@/stores/UserStore';
import Utils, { ProgramUtils } from '@/utils';

// ルーター
const route = useRoute();
const router = useRouter();

// 設定
const settingsStore = useSettingsStore();

// 表示方法 (録画ごと / シリーズごと)
const view_mode = computed(() => settingsStore.settings.video_programs_view_mode);

// 録画番組のリスト
const programs = ref<IRecordedProgram[]>([]);
const total_programs = ref(0);
const is_loading = ref(true);

// 録画番組を読み込めなかったかどうか (0 件と区別して表示するため)
const is_failed = ref(false);

// シリーズごとの表示で、作品名ごとにまとめた録画番組のリスト (最新の回が新しい作品の順)
const series_list = ref<{title: string; programs: IRecordedProgram[]}[]>([]);

// 並び順
const sort_order = ref<SortOrder>('desc');

// シリーズごとの表示で、現在のページに表示する作品
// 新しい順では最新の回が新しい作品から、古い順では最新の回が古い作品から並べる
// 録画番組の一覧と同じく、1 ページに 30 件ずつ表示する
const displaySeriesList = computed(() => {
    const sorted_series_list = sort_order.value === 'asc' ? [...series_list.value].reverse() : series_list.value;
    return sorted_series_list.slice((current_page.value - 1) * 30, current_page.value * 30);
});

// シリーズごとの表示で録画を削除したときは、その録画を作品から除き、録画がなくなった作品は一覧から除く
const handleSeriesProgramDeleted = (id: number) => {
    const new_series_list: {title: string; programs: IRecordedProgram[]}[] = [];
    for (const series of series_list.value) {
        const series_programs = series.programs.filter(program => program.id !== id);
        if (series_programs.length > 0) {
            new_series_list.push({title: series.title, programs: series_programs});
        }
    }
    series_list.value = new_series_list;

    // 削除で作品が減り、表示中のページが最後のページより後ろになったときは、最後のページを表示する
    const last_page = Math.max(1, Math.ceil(series_list.value.length / 30));
    if (current_page.value > last_page) {
        updatePage(last_page);
    }
};

// 現在のページ番号
const current_page = ref(1);

// 録画番組を取得した回数
// 取得を待つ間に並び順や表示方法を変えて取得し直したとき、古い取得の結果を反映しないために使う
let fetch_count = 0;

// 録画番組を取得
const fetchPrograms = async () => {
    is_failed.value = false;
    fetch_count++;
    const current_fetch_count = fetch_count;

    // シリーズごとの表示では、すべての録画番組を取得して作品名ごとにまとめる
    if (view_mode.value === 'Series') {
        const new_series_list = await fetchSeriesList();
        if (current_fetch_count !== fetch_count) {
            return;
        }
        if (new_series_list === null) {
            is_failed.value = true;
            series_list.value = [];
        } else {
            series_list.value = new_series_list;
        }
        is_loading.value = false;
        return;
    }

    const result = await Videos.fetchVideos(sort_order.value, current_page.value);
    if (current_fetch_count !== fetch_count) {
        return;
    }
    if (result) {
        programs.value = result.recorded_programs;
        total_programs.value = result.total;
    } else {
        is_failed.value = true;
    }
    is_loading.value = false;
};

// すべての録画番組を取得し、番組タイトルから取り出した作品名ごとにまとめる
// 取得に失敗した場合は null を返す
const fetchSeriesList = async (): Promise<{title: string; programs: IRecordedProgram[]}[] | null> => {

    // 録画番組の一覧 API は 30 件ずつしか返さないため、1 ページ目で総数を確認してから残りのページを取得する
    // サーバーに負荷をかけすぎないよう、残りのページは 4 ページずつ並行して取得する
    const first_page = await Videos.fetchVideos('desc', 1);
    if (first_page === null) {
        return null;
    }
    const all_programs = [...first_page.recorded_programs];
    const page_count = Math.ceil(first_page.total / 30);
    for (let page = 2; page <= page_count; page += 4) {
        const pages: number[] = [];
        for (let offset = 0; offset < 4 && page + offset <= page_count; offset++) {
            pages.push(page + offset);
        }
        const results = await Promise.all(pages.map((target_page) => Videos.fetchVideos('desc', target_page)));
        for (const result of results) {
            if (result === null) {
                return null;
            }
            all_programs.push(...result.recorded_programs);
        }
    }

    // 放送日時の新しい順に並んだ録画番組を、作品名ごとにまとめる
    // Map は追加した順を保つため、最新の回が新しい作品から順に並ぶ
    // 取得の途中で録画が増減するとページの境目がずれ、同じ録画番組が 2 回含まれることがあるため、ID で重複を除く
    const series_map = new Map<string, IRecordedProgram[]>();
    const program_ids = new Set<number>();
    for (const program of all_programs) {
        if (program_ids.has(program.id)) {
            continue;
        }
        program_ids.add(program.id);
        const series_title = ProgramUtils.extractSeriesTitle(program.title);
        const series_programs = series_map.get(series_title);
        if (series_programs === undefined) {
            series_map.set(series_title, [program]);
        } else {
            series_programs.push(program);
        }
    }
    return Array.from(series_map, ([title, series_programs]) => ({title, programs: series_programs}));
};

// 表示方法を切り替える
const updateViewMode = async (mode: 'Program' | 'Series') => {
    settingsStore.settings.video_programs_view_mode = mode;
    current_page.value = 1;  // ページを1に戻す
    is_loading.value = true;
    // 録画ごとの表示で録画が削除されていることがあるため、以前に取得した作品のリストを破棄して取得し直す
    series_list.value = [];
    // シリーズごとの表示にはファイル名順がないため、ファイル名順で表示していたときは新しい順に戻す
    const is_file_path_order = sort_order.value === 'file_path_asc' || sort_order.value === 'file_path_desc';
    if (mode === 'Series' && is_file_path_order) {
        sort_order.value = 'desc';
    }
    // ページと並び順がすでにクエリと同じときはクエリが変わらず再取得されないため、ここで取得する
    if ((route.query.page === undefined || route.query.page === '1') && (mode === 'Program' || is_file_path_order === false)) {
        await fetchPrograms();
        return;
    }
    await router.replace({
        query: {
            ...route.query,
            order: sort_order.value,
            page: '1',
        },
    });
};

// ページを更新
const updatePage = async (page: number) => {
    current_page.value = page;
    is_loading.value = true;
    await router.replace({
        query: {
            ...route.query,
            page: page.toString(),
        },
    });
};

// 並び順を更新
const updateSortOrder = async (order: SortOrder) => {
    sort_order.value = order;
    current_page.value = 1;  // ページを1に戻す
    is_loading.value = true;
    await router.replace({
        query: {
            ...route.query,
            order,
            page: '1',
        },
    });
};

// クエリパラメータが変更されたら録画番組を再取得
watch(() => route.query, async (newQuery) => {
    // ページ番号を同期
    if (newQuery.page) {
        current_page.value = parseInt(newQuery.page as string);
    }
    // ソート順を同期
    if (newQuery.order) {
        sort_order.value = newQuery.order as SortOrder;
    }
    // シリーズごとの表示では、取得済みの作品のリストからページを切り出して表示するため、取得し直さない
    if (view_mode.value === 'Series' && series_list.value.length > 0) {
        is_loading.value = false;
        return;
    }
    await fetchPrograms();
}, { deep: true });

// 開始時に実行
onMounted(async () => {
    // 事前にログイン状態を同期（トークンがあればユーザー情報を取得）
    const userStore = useUserStore();
    await userStore.fetchUser();

    // クエリパラメータから初期値を設定
    if (route.query.page) {
        current_page.value = parseInt(route.query.page as string);
    }
    if (route.query.order) {
        sort_order.value = route.query.order as SortOrder;
    }

    // 録画番組を取得
    await fetchPrograms();
});

</script>
<style lang="scss" scoped>

.recorded-programs-container-wrapper {
    display: flex;
    flex-direction: column;
    width: 100%;
    min-width: 0;  // サイドナビゲーション横のフレックス子要素を親幅内で縮め、タブレット縦画面でのはみ出しを防ぐ
}

.recorded-programs-container {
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
        padding: 16px 8px !important;
        padding-top: 8px !important;
    }
}

// 表示方法の切り替えボタン (並び順の選択欄と同じ高さにそろえる)
.recorded-programs-view-mode {
    min-width: 40px !important;
    width: 40px;
    height: 40px !important;
    padding: 0px !important;
    margin-left: 12px;
    color: rgb(var(--v-theme-text)) !important;
    @include smartphone-vertical {
        margin-left: 8px;
    }
}

</style>
