<template>
    <div class="route-container">
        <HeaderBar />
        <main>
            <Navigation />
            <div class="series-programs-container-wrapper">
                <SPHeaderBar />
                <div class="series-programs-container">
                    <Breadcrumbs :crumbs="[
                        { name: 'ホーム', path: '/' },
                        { name: 'ビデオをみる', path: '/videos/' },
                        { name: '録画番組一覧', path: '/videos/programs' },
                        { name: series_title, path: route.fullPath, disabled: true },
                    ]" />
                    <RecordedProgramList
                        :title="series_title"
                        :programs="displayPrograms"
                        :total="series_programs.length"
                        :page="current_page"
                        :sortOrder="sort_order"
                        :isLoading="is_loading"
                        :showBackButton="true"
                        :showEmptyMessage="!is_loading"
                        :emptyIcon="is_failed ? 'fluent:warning-20-regular' : 'fluent:video-clip-multiple-20-regular'"
                        :emptyMessage="is_failed ? 'この番組の録画を読み込めませんでした。' : 'この番組の録画は見つかりませんでした。'"
                        :emptySubMessage="is_failed ? 'ページを再読み込みするか、時間をおいてもう一度開いてください。' : '録画番組一覧から、ほかの番組を探してみてください。'"
                        @update:page="updatePage"
                        @update:sortOrder="updateSortOrder($event as SortOrder)"
                        @deleted="handleProgramDeleted" />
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
import RecordedProgramList from '@/components/Videos/RecordedProgramList.vue';
import { IRecordedProgram, SortOrder } from '@/services/Videos';
import Videos from '@/services/Videos';
import useUserStore from '@/stores/UserStore';

// ルーター
const route = useRoute();
const router = useRouter();

// 表示する作品名 (番組タイトルから取り出したもの)
const series_title = computed(() => (route.query.title as string | undefined) ?? '');

// この作品の録画番組のリスト (並び順に並べ替えたもの)
const series_programs = ref<IRecordedProgram[]>([]);
const is_loading = ref(true);

// 録画番組を読み込めなかったかどうか (0 件と区別して表示するため)
const is_failed = ref(false);

// 現在のページ番号
const current_page = ref(1);

// 並び順
const sort_order = ref<SortOrder>('desc');

// 現在のページに表示する録画番組 (録画番組一覧と同じく、1 ページに 30 件ずつ表示する)
const displayPrograms = computed(() => {
    return series_programs.value.slice((current_page.value - 1) * 30, current_page.value * 30);
});

// 録画番組を指定した並び順に並べ替える
// 取得した録画番組はすべて手元にあるため、サーバーに問い合わせずに並べ替える
const sortPrograms = (programs: IRecordedProgram[]): IRecordedProgram[] => {
    const sorted_programs = [...programs];
    switch (sort_order.value) {
        case 'desc':
            sorted_programs.sort((a, b) => b.start_time.localeCompare(a.start_time));
            break;
        case 'asc':
            sorted_programs.sort((a, b) => a.start_time.localeCompare(b.start_time));
            break;
        case 'file_path_asc':
            sorted_programs.sort((a, b) => a.recorded_video.file_path.localeCompare(b.recorded_video.file_path, 'ja', {numeric: true}));
            break;
        case 'file_path_desc':
            sorted_programs.sort((a, b) => b.recorded_video.file_path.localeCompare(a.recorded_video.file_path, 'ja', {numeric: true}));
            break;
    }
    return sorted_programs;
};

// この作品の録画番組を取得
const fetchSeriesPrograms = async () => {
    is_loading.value = true;
    is_failed.value = false;
    const target_title = series_title.value;
    const programs = series_title.value === '' ? [] : await Videos.fetchSeriesVideos(target_title);

    // 取得を待つ間に別の作品に移った場合は反映しない
    if (series_title.value !== target_title) {
        return;
    }
    if (programs === null) {
        is_failed.value = true;
        series_programs.value = [];
    } else {
        series_programs.value = sortPrograms(programs);
    }
    is_loading.value = false;
};

// 録画を削除したときは、取得済みの録画番組からも除き、並び順やページを変えても表示されないようにする
const handleProgramDeleted = (id: number) => {
    series_programs.value = series_programs.value.filter(program => program.id !== id);

    // 削除で録画が減り、表示中のページが最後のページより後ろになったときは、最後のページを表示する
    const last_page = Math.max(1, Math.ceil(series_programs.value.length / 30));
    if (current_page.value > last_page) {
        updatePage(last_page);
    }
};

// ページを更新
const updatePage = async (page: number) => {
    current_page.value = page;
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
    series_programs.value = sortPrograms(series_programs.value);
    await router.replace({
        query: {
            ...route.query,
            order,
            page: '1',
        },
    });
};

// クエリパラメータを同期する
const syncQuery = () => {
    current_page.value = route.query.page ? parseInt(route.query.page as string) : 1;
    sort_order.value = route.query.order ? route.query.order as SortOrder : 'desc';
};

// 作品名が変わったときは取得し直し、ページや並び順だけが変わったときは手元の録画番組を並べ替える
watch(() => route.query, async (newQuery, oldQuery) => {
    // 別の画面へ移るときにも呼ばれるため、この画面のクエリでないときは何もしない
    if (route.path !== '/videos/series') {
        return;
    }
    syncQuery();
    if (newQuery.title !== oldQuery.title) {
        await fetchSeriesPrograms();
    } else {
        series_programs.value = sortPrograms(series_programs.value);
    }
}, { deep: true });

// 開始時に実行
onMounted(async () => {
    // 事前にログイン状態を同期（トークンがあればユーザー情報を取得）
    const userStore = useUserStore();
    await userStore.fetchUser();

    // クエリパラメータから初期値を設定し、この作品の録画番組を取得
    syncQuery();
    await fetchSeriesPrograms();
});

</script>
<style lang="scss" scoped>

// 録画番組一覧 (Videos/Programs.vue) と同じ余白にそろえる
.series-programs-container-wrapper {
    display: flex;
    flex-direction: column;
    width: 100%;
    min-width: 0;
}

.series-programs-container {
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

</style>
