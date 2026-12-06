<template>
    <div class="reservation-condition-list">
        <div class="reservation-condition-list__header">
            <h2 class="reservation-condition-list__title">
                <span class="reservation-condition-list__title-text">キーワード自動予約</span>
                <div class="reservation-condition-list__title-count">
                    <template v-if="isLoading">
                        <Icon icon="line-md:loading-twotone-loop" class="mr-1 spin" width="20px" height="20px" />
                    </template>
                    <template v-else-if="conditions !== null">{{ conditions.length }}件</template>
                </div>
            </h2>
        </div>
        <div class="reservation-condition-list__grid"
            :class="{
                'reservation-condition-list__grid--loading': isLoading,
                'reservation-condition-list__grid--empty': !isLoading && (conditions === null || conditions.length === 0),
            }">
            <!-- 0件のときと、読み込みに失敗したときのメッセージ -->
            <div class="reservation-condition-list__empty" v-if="!isLoading && (conditions === null || conditions.length === 0)">
                <div class="reservation-condition-list__empty-content">
                    <Icon class="reservation-condition-list__empty-icon" icon="fluent:calendar-search-20-regular" width="54px" height="54px" />
                    <h2>{{ conditions === null ? '読み込みに失敗しました。' : 'まだキーワード自動予約がありません。' }}</h2>
                    <div class="reservation-condition-list__empty-submessage">
                        {{ conditions === null ? 'ページを再読み込みしてください。' : 'EpgTimer などで追加した自動予約の条件が、ここに表示されます。' }}
                    </div>
                </div>
            </div>
            <div class="reservation-condition" v-for="condition in conditions ?? []" :key="condition.id"
                :class="{'reservation-condition--disabled': condition.record_settings.is_enabled === false}">
                <div class="reservation-condition__main">
                    <div class="reservation-condition__keyword">{{ getDisplayKeyword(condition) }}</div>
                    <div class="reservation-condition__meta">
                        <span>{{ getDisplayChannels(condition) }}</span>
                        <span class="reservation-condition__separator">・</span>
                        <span>予約 {{ condition.reservation_count }}件</span>
                        <template v-if="condition.record_settings.is_enabled === false">
                            <span class="reservation-condition__separator">・</span>
                            <span class="reservation-condition__disabled-label">無効</span>
                        </template>
                    </div>
                </div>
                <div class="reservation-condition__actions">
                    <!-- 自動予約の有効・無効の切り替え -->
                    <v-switch color="primary" density="compact" hide-details inset
                        :model-value="condition.record_settings.is_enabled"
                        :disabled="busyConditionId === condition.id"
                        @update:model-value="toggleEnabled(condition)" />
                    <!-- 削除のほかに項目がないため、メニューにはまとめず、確認のダイアログを表示したうえで削除する -->
                    <v-btn class="reservation-condition__delete" icon variant="text" size="small" color="error"
                        :disabled="busyConditionId === condition.id"
                        @click="openDeleteDialog(condition)">
                        <Icon icon="fluent:delete-16-regular" width="20px" height="20px" />
                    </v-btn>
                </div>
            </div>
        </div>

        <!-- 削除確認ダイアログ -->
        <v-dialog max-width="440" v-model="isDeleteDialogOpen">
            <v-card v-if="deleteTarget !== null">
                <v-card-title class="d-flex justify-center pt-6 font-weight-bold">キーワード自動予約を削除しますか？</v-card-title>
                <v-card-text class="pt-2 pb-0">
                    <div class="reservation-condition-dialog__keyword">{{ getDisplayKeyword(deleteTarget) }}</div>
                    <v-checkbox color="secondary" density="compact" hide-details v-model="isDeleteRelatedReservations"
                        :label="`この条件で追加された録画予約 (${relatedReservations.length}件) も削除する`" />
                    <div class="reservation-condition-dialog__note" v-if="relatedReservations.some((reservation) => reservation.is_recording_in_progress)">
                        録画中の予約は削除せず、そのまま録画を続けます。
                    </div>
                </v-card-text>
                <v-card-actions class="pt-4 px-6 pb-6">
                    <v-spacer></v-spacer>
                    <v-btn color="text" variant="text" @click="isDeleteDialogOpen = false">
                        <Icon icon="fluent:dismiss-16-filled" width="18px" height="18px" />
                        <span class="ml-1">キャンセル</span>
                    </v-btn>
                    <v-btn class="px-3" color="error" variant="flat" height="40" :loading="isDeleting" @click="deleteCondition">
                        <Icon icon="fluent:delete-16-regular" width="18px" height="18px" />
                        <span class="ml-1">自動予約を削除</span>
                    </v-btn>
                </v-card-actions>
            </v-card>
        </v-dialog>
    </div>
</template>
<script lang="ts" setup>

import { computed, onMounted, ref } from 'vue';

import ReservationConditions, { IReservationCondition } from '@/services/ReservationConditions';
import Reservations, { IReservation } from '@/services/Reservations';
import useChannelsStore from '@/stores/ChannelsStore';
import { useSnackbarsStore } from '@/stores/SnackbarsStore';

// キーワード自動予約の有効・無効の切り替えや削除で、録画予約が追加・削除されたことを親コンポーネントに通知する
const emit = defineEmits<{
    (e: 'changed'): void;
}>();

const channelsStore = useChannelsStore();
const snackbarsStore = useSnackbarsStore();

// キーワード自動予約の一覧 (取得に失敗した場合は null)
const conditions = ref<IReservationCondition[] | null>([]);
const isLoading = ref(true);

// 有効・無効の切り替えや削除の処理中のキーワード自動予約の ID
const busyConditionId = ref<number | null>(null);

// 削除確認ダイアログの状態
const isDeleteDialogOpen = ref(false);
const deleteTarget = ref<IReservationCondition | null>(null);
const isDeleteRelatedReservations = ref(true);
const isDeleting = ref(false);

// 削除確認ダイアログで、削除するキーワード自動予約から追加された録画予約を探すための録画予約の一覧
const allReservations = ref<IReservation[]>([]);

/**
 * EDCB の検索キーワードの先頭に付く制御用の接頭辞 (例: "D!{100270000}") を取り除く
 * @param keyword EDCB の検索キーワード
 * @returns 接頭辞を取り除いたキーワード
 */
const stripKeywordPrefix = (keyword: string): string => {
    return keyword.replace(/^(?:[A-Za-z]!\{[^}]*\})+/, '').trim();
};

/**
 * 全角・半角や連続する空白の違いを吸収して、キーワードを比較できる形にする
 * @param text 比較する文字列
 * @returns 正規化した文字列
 */
const normalizeKeyword = (text: string): string => {
    return text.normalize('NFKC').replace(/\s+/g, ' ').trim();
};

/**
 * 一覧に表示するキーワードを取得する
 * @param condition キーワード自動予約
 * @returns 表示するキーワード
 */
const getDisplayKeyword = (condition: IReservationCondition): string => {
    const keyword = stripKeywordPrefix(condition.program_search_condition.keyword);
    if (keyword === '') {
        return '(キーワードなし)';
    }
    return keyword;
};

/**
 * 一覧に表示する検索対象のチャンネル名を取得する (3局以上は「ほか◯局」と省略する)
 * @param condition キーワード自動予約
 * @returns 表示するチャンネル名
 */
const getDisplayChannels = (condition: IReservationCondition): string => {
    const serviceRanges = condition.program_search_condition.service_ranges;
    if (serviceRanges === null || serviceRanges.length === 0) {
        return 'すべてのチャンネル';
    }

    // チャンネル一覧から、network_id と service_id が一致するチャンネルの名前を探す
    const allChannels = Object.values(channelsStore.channels_list).flat();
    const channelNames: string[] = [];
    for (const serviceRange of serviceRanges) {
        const channel = allChannels.find((channel) => {
            return channel.network_id === serviceRange.network_id && channel.service_id === serviceRange.service_id;
        });
        channelNames.push(channel !== undefined ? channel.name : `SID ${serviceRange.service_id}`);
    }

    if (channelNames.length <= 2) {
        return channelNames.join('、');
    }
    return `${channelNames.slice(0, 2).join('、')} ほか${channelNames.length - 2}局`;
};

// 削除するキーワード自動予約から追加された録画予約
// EDCB は自動予約で追加した録画予約のコメントに「EPG自動予約(キーワード)」を記録するため、そのキーワードで照合する
const relatedReservations = computed<IReservation[]>(() => {
    if (deleteTarget.value === null) {
        return [];
    }
    const keyword = normalizeKeyword(stripKeywordPrefix(deleteTarget.value.program_search_condition.keyword));
    const reservations: IReservation[] = [];
    for (const reservation of allReservations.value) {
        const comment = normalizeKeyword(reservation.comment);
        if (comment.startsWith('EPG自動予約') && comment.includes(`(${keyword})`)) {
            reservations.push(reservation);
        }
    }
    return reservations;
});

/**
 * キーワード自動予約の一覧を取得する
 */
const fetchConditions = async () => {
    const result = await ReservationConditions.fetchReservationConditions();
    conditions.value = result === null ? null : result.reservation_conditions;
    isLoading.value = false;
};

/**
 * キーワード自動予約の有効・無効を切り替える
 * @param condition 切り替えるキーワード自動予約
 */
const toggleEnabled = async (condition: IReservationCondition) => {
    busyConditionId.value = condition.id;
    const recordSettings = {...condition.record_settings, is_enabled: !condition.record_settings.is_enabled};
    const updatedCondition = await ReservationConditions.updateReservationCondition(
        condition.id, condition.program_search_condition, recordSettings);
    if (updatedCondition !== null) {
        snackbarsStore.show('success', `「${getDisplayKeyword(condition)}」の自動予約を${recordSettings.is_enabled ? '有効' : '無効'}にしました。`);
    }
    // 切り替えに失敗した場合もスイッチの表示を実際の状態に戻すため、一覧を取得し直す
    await fetchConditions();
    busyConditionId.value = null;
    emit('changed');
};

/**
 * 削除確認ダイアログを開き、削除するキーワード自動予約から追加された録画予約を探すために録画予約の一覧を取得する
 * @param condition 削除するキーワード自動予約
 */
const openDeleteDialog = async (condition: IReservationCondition) => {
    deleteTarget.value = condition;
    isDeleteRelatedReservations.value = true;
    allReservations.value = [];
    isDeleteDialogOpen.value = true;
    const result = await Reservations.fetchReservations();
    // レスポンスを待つ間にダイアログを閉じたり別の条件を開いたりした場合は反映しない
    if (result !== null && deleteTarget.value === condition) {
        allReservations.value = result.reservations;
    }
};

/**
 * キーワード自動予約を削除し、選択された場合はその条件で追加された録画予約も削除する
 */
const deleteCondition = async () => {
    if (deleteTarget.value === null) {
        return;
    }

    // 押した時点の削除対象と、削除する録画予約を保持しておく (録画中の予約は録画を続けるため削除しない)
    const target = deleteTarget.value;
    const isDeleteRelated = isDeleteRelatedReservations.value;
    const reservationsToDelete = relatedReservations.value.filter((reservation) => reservation.is_recording_in_progress === false);

    isDeleting.value = true;
    busyConditionId.value = target.id;
    const isDeleted = await ReservationConditions.deleteReservationCondition(target.id);
    let deletedReservationCount = 0;
    if (isDeleted === true && isDeleteRelated === true) {
        for (const reservation of reservationsToDelete) {
            if (await Reservations.deleteReservation(reservation.id) === true) {
                deletedReservationCount++;
            }
        }
    }
    isDeleting.value = false;
    busyConditionId.value = null;
    isDeleteDialogOpen.value = false;

    if (isDeleted === true) {
        if (isDeleteRelated === true) {
            snackbarsStore.show('success', `「${getDisplayKeyword(target)}」の自動予約と、録画予約 ${deletedReservationCount}件を削除しました。`);
        } else {
            snackbarsStore.show('success', `「${getDisplayKeyword(target)}」の自動予約を削除しました。`);
        }
    }
    await fetchConditions();
    emit('changed');
};

onMounted(async () => {
    // チャンネル名の表示に使うチャンネル一覧は、取得を待たずに一覧を取得する (取得が完了した時点でチャンネル名の表示も更新される)
    void channelsStore.update();
    await fetchConditions();
});

// 親コンポーネントの自動更新から、一覧を取得し直せるようにする
defineExpose({
    fetchConditions,
});

</script>
<style lang="scss" scoped>

.reservation-condition-list {
    display: flex;
    flex-direction: column;
    width: 100%;
    min-width: 0;

    &__header {
        display: flex;
        align-items: center;
        min-width: 0;
        @include smartphone-vertical {
            padding: 0px 8px;
        }
    }

    &__title {
        display: flex;
        align-items: center;
        min-width: 0;
        font-size: 24px;
        font-weight: 700;
        padding-top: 8px;
        padding-bottom: 20px;
        @include smartphone-vertical {
            font-size: 22px;
            padding-bottom: 16px;
        }
        @include smartphone-vertical-short {
            font-size: 20px;
        }

        &-text {
            min-width: 0;
            overflow: hidden;
            text-overflow: ellipsis;
            white-space: nowrap;
        }

        &-count {
            display: flex;
            align-items: center;
            flex-shrink: 0;
            padding-top: 8px;
            margin-left: 12px;
            font-size: 14px;
            font-weight: 400;
            color: rgb(var(--v-theme-text-darken-1));

            .spin {
                animation: spin 1.15s linear infinite;
            }

            @keyframes spin {
                from {
                    transform: rotate(0deg);
                }
                to {
                    transform: rotate(360deg);
                }
            }
        }
    }

    &__grid {
        display: flex;
        flex-direction: column;
        position: relative;
        width: 100%;
        min-width: 0;
        background: rgb(var(--v-theme-background-lighten-1));
        border-radius: 8px;
        overflow: hidden;

        // 読み込み中も枠の高さを確保し、読み込み後に下のセクションが押し下げられて見えるのを抑える
        &--loading, &--empty {
            min-height: 200px;
        }
    }

    &__empty {
        display: flex;
        justify-content: center;
        align-items: center;
        flex-grow: 1;
        padding: 28px 12px 40px;

        &-content {
            text-align: center;

            .reservation-condition-list__empty-icon {
                color: rgb(var(--v-theme-text-darken-1));
            }

            h2 {
                font-size: 21px;
                @include smartphone-vertical {
                    font-size: 19px !important;
                }
            }
        }

        &-submessage {
            margin-top: 8px;
            color: rgb(var(--v-theme-text-darken-1));
            font-size: 15px;
            @include smartphone-vertical {
                font-size: 13px !important;
                margin-top: 7px !important;
                line-height: 1.65;
            }
        }
    }
}

.reservation-condition {
    display: flex;
    align-items: center;
    column-gap: 12px;
    min-width: 0;
    padding: 12px 12px 12px 20px;
    @include smartphone-vertical {
        padding: 10px 6px 10px 14px;
    }

    // 最後の項目以外の下にボーダーを追加
    &:not(:last-child) {
        border-bottom: 1px solid rgb(var(--v-theme-background-lighten-2));
    }

    // 無効にしたキーワード自動予約は薄く表示する
    &--disabled {
        .reservation-condition__main {
            opacity: 0.55;
        }
    }

    &__main {
        flex-grow: 1;
        min-width: 0;
    }

    &__keyword {
        font-size: 16px;
        font-weight: 700;
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
        @include smartphone-vertical {
            font-size: 15px;
        }
    }

    &__meta {
        margin-top: 2px;
        color: rgb(var(--v-theme-text-darken-1));
        font-size: 13px;
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
        @include smartphone-vertical {
            font-size: 12px;
        }
    }

    &__separator {
        margin: 0 2px;
    }

    &__disabled-label {
        color: rgb(var(--v-theme-text));
    }

    &__actions {
        display: flex;
        align-items: center;
        flex-shrink: 0;
        column-gap: 4px;
        user-select: none;
    }
}

.reservation-condition-dialog {
    &__keyword {
        margin-bottom: 8px;
        font-size: 16px;
        font-weight: 700;
        text-align: center;
        word-break: break-all;
    }

    &__note {
        margin-top: 4px;
        color: rgb(var(--v-theme-text-darken-1));
        font-size: 13px;
    }
}

</style>
