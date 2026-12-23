<template>
    <div class="route-container">
        <HeaderBar />
        <main>
            <Navigation />
            <div class="reservations-home-container-wrapper">
                <SPHeaderBar />
                <div class="reservations-home-container">
                    <Breadcrumbs :crumbs="[
                        { name: 'ホーム', path: '/' },
                        { name: '録画予約', path: '/reservations/', disabled: true },
                    ]" />
                    <!-- 放送が近い録画予約セクション -->
                    <ReservationList
                        class="reservations-home-container__upcoming-reservations"
                        :class="{'reservations-home-container__upcoming-reservations--loading': upcomingReservations.length === 0 && isLoading}"
                        title="放送が近い録画予約"
                        :reservations="upcomingReservations"
                        :total="totalUpcomingReservations"
                        :hideSort="true"
                        :hidePagination="true"
                        :showMoreButton="true"
                        :isLoading="isLoading"
                        :showEmptyMessage="!isLoading"
                        :emptyIcon="'fluent:timer-20-regular'"
                        :emptyMessage="'まだ録画予約がありません。'"
                        :emptySubMessage="'番組表から録画予約を追加できます。'"
                        @more="$router.push('/reservations/all')"
                        @delete="handleReservationDeleted" />
                    <!-- キーワード自動予約セクション (EDCB バックエンドの場合のみ利用できる) -->
                    <ReservationConditionList ref="reservationConditionList" v-if="isEDCBBackend"
                        @changed="handleReservationConditionChanged" />
                    <!-- 予約数ランキングセクション -->
                    <ToruRanking ref="toruRanking"
                        :limit="10"
                        :show-more-button="true"
                        @more="$router.push('/reservations/ranking')"
                        @changed="updateAllSections" />
                </div>
            </div>
        </main>
    </div>
</template>
<script lang="ts" setup>

import { computed, onMounted, ref, onUnmounted } from 'vue';

import Breadcrumbs from '@/components/Breadcrumbs.vue';
import HeaderBar from '@/components/HeaderBar.vue';
import Navigation from '@/components/Navigation.vue';
import ReservationConditionList from '@/components/Reservations/ReservationConditionList.vue';
import ReservationList from '@/components/Reservations/ReservationList.vue';
import ToruRanking from '@/components/Reservations/ToruRanking.vue';
import SPHeaderBar from '@/components/SPHeaderBar.vue';
import Reservations, { IReservation } from '@/services/Reservations';
import useServerSettingsStore from '@/stores/ServerSettingsStore';
import { dayjs } from '@/utils';

// 放送が近い録画予約のリスト
const upcomingReservations = ref<IReservation[]>([]);
const totalUpcomingReservations = ref(0);

const isLoading = ref(true);

// 予約数ランキングのコンポーネントの参照
const toruRanking = ref<InstanceType<typeof ToruRanking>>();

// キーワード自動予約の一覧のコンポーネントの参照
const reservationConditionList = ref<InstanceType<typeof ReservationConditionList>>();

// キーワード自動予約は EDCB の API から取得するため、EDCB バックエンドの場合のみ表示する
const serverSettingsStore = useServerSettingsStore();
const isEDCBBackend = computed(() => serverSettingsStore.is_loaded === true && serverSettingsStore.server_settings.general.backend === 'EDCB');

// 自動更新用の interval ID を保持
const autoRefreshInterval = ref<number | null>(null);

// 自動更新の間隔 (ミリ秒)
const AUTO_REFRESH_INTERVAL = 30 * 1000;  // 30秒

// 表示上限
const UPCOMING_DISPLAY_LIMIT = 10;

// 放送が近い録画予約を取得
const fetchUpcomingReservations = async () => {
    const result = await Reservations.fetchReservations();
    if (result) {
        const now = dayjs();
        const allFetchedReservations = result.reservations;

        // 放送が近い録画予約（24時間以内に開始）および録画中の番組を取得
        const upcomingOrRecording = allFetchedReservations
            .filter(res => {
                const startTime = dayjs(res.program.start_time);
                const isUpcoming = startTime.isAfter(now) && startTime.isBefore(now.add(24, 'hours'));
                const isRecording = res.is_recording_in_progress;
                return isUpcoming || isRecording;
            })
            .sort((a, b) => {
                // 録画中を優先、その後は開始時間順
                if (a.is_recording_in_progress && !b.is_recording_in_progress) return -1;
                if (!a.is_recording_in_progress && b.is_recording_in_progress) return 1;
                return dayjs(a.program.start_time).valueOf() - dayjs(b.program.start_time).valueOf();
            });

        totalUpcomingReservations.value = upcomingOrRecording.length;
        upcomingReservations.value = upcomingOrRecording.slice(0, UPCOMING_DISPLAY_LIMIT);
    }
};

// セクションの更新関数を管理するオブジェクト
const sectionUpdaters = {
    upcomingReservations: fetchUpcomingReservations,
    // キーワード自動予約の一覧は、表示していない (EDCB バックエンドでない) 場合は何もしない
    reservationConditions: async () => {
        await reservationConditionList.value?.fetchConditions();
    },
} as const;

// 全セクションの更新を実行
const updateAllSections = async () => {
    try {
        // 全セクションの更新関数を実行
        await Promise.all(Object.values(sectionUpdaters).map(updater => updater()));
        isLoading.value = false;
    } catch (error) {
        console.error('Failed to update reservation sections:', error);
        isLoading.value = false;
    }
};

// 録画予約が削除された時の処理
const handleReservationDeleted = (deleted_reservation_id: number) => {
    // 削除イベントを受けたらリストを即時更新
    console.log(`Reservation ${deleted_reservation_id} deleted, refreshing list...`);
    updateAllSections();
    // 削除した録画予約の番組が予約数ランキングにも含まれる場合に備えて、ランキング側の録画予約済みの表示も更新する
    void toruRanking.value?.updateReservations();
};

// キーワード自動予約の有効・無効の切り替えや削除で、録画予約が追加・削除された時の処理
const handleReservationConditionChanged = () => {
    updateAllSections();
    // 追加・削除された録画予約の番組が予約数ランキングにも含まれる場合に備えて、ランキング側の録画予約済みの表示も更新する
    void toruRanking.value?.updateReservations();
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
onMounted(() => {
    // キーワード自動予約のセクションを表示するかどうかの判定に、サーバー設定のバックエンドの種類を使う
    void serverSettingsStore.fetchServerSettingsOnce();
    startAutoRefresh();
});

// コンポーネントのクリーンアップ
onUnmounted(() => {
    stopAutoRefresh();
});

</script>
<style lang="scss" scoped>

.reservations-home-container-wrapper {
    display: flex;
    flex-direction: column;
    width: 100%;
    min-width: 0;  // very important!!! これがないと要素がはみ出す
}

.reservations-home-container {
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
        padding: 16px !important;
    }

    @include smartphone-vertical {
        padding: 8px 8px 20px !important;
    }



    // セクション間の余白は、ビデオをみるのホームに合わせる
    :deep(.reservation-list), :deep(.reservation-condition-list) {
        & + .reservation-list, & + .reservation-condition-list {
            margin-top: 28px;
            @include smartphone-vertical {
                margin-top: 16px;
            }
        }
    }

    &__upcoming-reservations--loading {
        // ローディング中にちらつかないよう、表示上限の 10 件分の高さを確保する
        // 予約カード 1 件の高さは、Reservation.vue の contain-intrinsic-height に合わせている
        :deep(.reservation-list__grid) {
            min-height: calc(90px * 10);
            @include smartphone-horizontal {
                min-height: calc(85px * 10);
            }
            @include smartphone-vertical {
                min-height: calc(105px * 10);
            }
        }
    }
}
</style>
