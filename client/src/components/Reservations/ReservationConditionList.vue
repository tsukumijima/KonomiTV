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
                :class="{'reservation-condition--disabled': isConditionEnabled(condition) === false}">
                <div class="reservation-condition__main">
                    <div class="reservation-condition__keyword">{{ getDisplayKeyword(condition) }}</div>
                    <div class="reservation-condition__meta">
                        <span>{{ getDisplayChannels(condition) }}</span>
                        <span class="reservation-condition__separator">・</span>
                        <span>予約 {{ condition.reservation_count }}件</span>
                        <template v-if="isConditionEnabled(condition) === false">
                            <span class="reservation-condition__separator">・</span>
                            <span class="reservation-condition__disabled-label">無効</span>
                        </template>
                    </div>
                </div>
                <div class="reservation-condition__actions">
                    <!-- 自動予約の有効・無効の切り替え -->
                    <v-switch color="primary" density="compact" hide-details inset
                        :model-value="isConditionEnabled(condition)"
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
                        :label="relatedReservationsLabel" />
                    <div class="reservation-condition-dialog__note" v-if="relatedReservations === null">
                        この条件で追加された録画予約を読み込めませんでした。条件だけを削除する場合は、チェックを外してください。
                    </div>
                    <div class="reservation-condition-dialog__note"
                        v-else-if="relatedReservations !== undefined && relatedReservations.some((reservation) => reservation.is_recording_in_progress)">
                        録画中の予約は削除せず、そのまま録画を続けます。
                    </div>
                </v-card-text>
                <v-card-actions class="pt-4 px-6 pb-6">
                    <v-spacer></v-spacer>
                    <v-btn color="text" variant="text" @click="isDeleteDialogOpen = false">
                        <Icon icon="fluent:dismiss-16-filled" width="18px" height="18px" />
                        <span class="ml-1">キャンセル</span>
                    </v-btn>
                    <!-- 関連する録画予約もあわせて削除するときは、録画予約を読み込めるまで削除できないようにする -->
                    <v-btn class="px-3" color="error" variant="flat" height="40" :loading="isDeleting"
                        :disabled="isDeleteRelatedReservations && !Array.isArray(relatedReservations)" @click="deleteCondition">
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

import Programs, { IProgram } from '@/services/Programs';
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

// 削除するキーワード自動予約から追加された録画予約 (読み込み中は undefined、読み込みに失敗した場合は null)
const relatedReservations = ref<IReservation[] | null | undefined>(undefined);

// 一覧の取得の世代番号 (定期更新と操作後の取得が重なったときに、最後に開始した取得の結果だけを反映するために使う)
let fetchConditionsGeneration = 0;

/**
 * EDCB の検索キーワードの先頭に付く制御用の接頭辞 (例: "D!{100270000}") を取り除く
 * @param keyword EDCB の検索キーワード
 * @returns 接頭辞を取り除いたキーワード
 */
const stripKeywordPrefix = (keyword: string): string => {
    return keyword.replace(/^(?:[A-Za-z]!\{[^}]*\})+/, '').trim();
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
 * キーワード自動予約が有効かどうかを取得する
 * EpgTimer の「無効」にあたる検索条件の is_enabled が false の場合は、番組の検索と録画予約の追加が行われない
 * 録画設定の is_enabled が false の場合も、追加された録画予約は録画されないため、無効として表示する
 * @param condition キーワード自動予約
 * @returns 有効なら true
 */
const isConditionEnabled = (condition: IReservationCondition): boolean => {
    return condition.program_search_condition.is_enabled === true && condition.record_settings.is_enabled === true;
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

// 削除確認ダイアログの「録画予約も削除する」の文言 (読み込みの状態と件数を表示する)
const relatedReservationsLabel = computed<string>(() => {
    if (relatedReservations.value === undefined) {
        return 'この条件で追加された録画予約 (読み込み中...) も削除する';
    }
    if (relatedReservations.value === null) {
        return 'この条件で追加された録画予約も削除する';
    }
    return `この条件で追加された録画予約 (${relatedReservations.value.length}件) も削除する`;
});

/**
 * キーワード自動予約から追加された録画予約を取得する
 * EpgTimer の自動予約の予約一覧と同じく、条件で番組を検索し、検索された番組の録画予約のうち自動予約で追加されたものを返す
 * 予約のコメントのキーワードでは、同じキーワードで対象チャンネルなどが異なる別の条件の予約と区別できないため、検索結果で照合する
 * @param condition キーワード自動予約
 * @returns 録画予約のリスト (取得に失敗した場合は null)
 */
const fetchRelatedReservations = async (condition: IReservationCondition): Promise<IReservation[] | null> => {
    // 無効にした条件も、有効だったときに追加した録画予約を探せるよう、有効にした状態で検索する
    const [searchResult, reservationsResult] = await Promise.all([
        Programs.searchPrograms({...condition.program_search_condition, is_enabled: true}),
        Reservations.fetchReservations(),
    ]);
    if (searchResult === null || reservationsResult === null) {
        return null;
    }

    // 検索された番組を、network_id・service_id・event_id で引けるようにする
    const getProgramKey = (program: IProgram) => `${program.network_id}-${program.service_id}-${program.event_id}`;
    const searchedProgramKeys = new Set(searchResult.programs.map((program) => getProgramKey(program)));

    // 手動で追加した録画予約は対象外にするため、EDCB が自動予約で追加した予約のコメント (「EPG自動予約」で始まる) に限る
    const reservations: IReservation[] = [];
    for (const reservation of reservationsResult.reservations) {
        if (reservation.comment.startsWith('EPG自動予約') && searchedProgramKeys.has(getProgramKey(reservation.program))) {
            reservations.push(reservation);
        }
    }
    return reservations;
};

/**
 * キーワード自動予約の一覧を取得する
 */
const fetchConditions = async () => {
    // 定期更新と操作後の取得が重なった場合に、先に開始した取得の遅れた結果で新しい一覧を上書きしないようにする
    const generation = ++fetchConditionsGeneration;
    const result = await ReservationConditions.fetchReservationConditions();
    if (generation !== fetchConditionsGeneration) {
        return;
    }
    conditions.value = result === null ? null : result.reservation_conditions;
    isLoading.value = false;
};

/**
 * キーワード自動予約の有効・無効を切り替える
 * @param condition 切り替えるキーワード自動予約
 */
const toggleEnabled = async (condition: IReservationCondition) => {
    busyConditionId.value = condition.id;
    // 無効にするときは、EpgTimer の「無効」と同じく検索条件だけを無効にし、録画設定はそのまま残す
    // 有効にするときは、録画設定が無効になっている場合も録画されるよう、両方を有効にする
    const isEnabled = !isConditionEnabled(condition);
    const programSearchCondition = {...condition.program_search_condition, is_enabled: isEnabled};
    const recordSettings = isEnabled ? {...condition.record_settings, is_enabled: true} : condition.record_settings;
    const updatedCondition = await ReservationConditions.updateReservationCondition(
        condition.id, programSearchCondition, recordSettings);
    if (updatedCondition !== null) {
        snackbarsStore.show('success', `「${getDisplayKeyword(condition)}」の自動予約を${isEnabled ? '有効' : '無効'}にしました。`);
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
    relatedReservations.value = undefined;
    isDeleteDialogOpen.value = true;
    const result = await fetchRelatedReservations(condition);
    // レスポンスを待つ間にダイアログを閉じたり別の条件を開いたりした場合は反映しない
    if (deleteTarget.value === condition) {
        relatedReservations.value = result;
    }
};

/**
 * キーワード自動予約を削除し、選択された場合はその条件で追加された録画予約も削除する
 */
const deleteCondition = async () => {
    if (deleteTarget.value === null) {
        return;
    }

    // 押した時点の削除対象を保持しておく
    const target = deleteTarget.value;
    const isDeleteRelated = isDeleteRelatedReservations.value;

    isDeleting.value = true;
    busyConditionId.value = target.id;

    // ダイアログを開いている間に録画が始まった予約を削除しないよう、削除する直前に録画予約を取得し直す (録画中の予約は録画を続けるため削除しない)
    let reservationsToDelete: IReservation[] = [];
    if (isDeleteRelated === true) {
        const reservations = await fetchRelatedReservations(target);
        if (reservations === null) {
            // 録画予約を読み込めない場合は、条件も削除せずに中止する (エラーは API の呼び出し側で表示される)
            isDeleting.value = false;
            busyConditionId.value = null;
            return;
        }
        reservationsToDelete = reservations.filter((reservation) => reservation.is_recording_in_progress === false);
    }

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
    // 削除を待つ間に別の条件の削除確認ダイアログを開いた場合は、そのダイアログを閉じない
    if (deleteTarget.value === target) {
        isDeleteDialogOpen.value = false;
    }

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
