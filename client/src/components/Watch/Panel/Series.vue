<template>
    <div class="series-container">
        <section class="series-info">
            <h2 class="series-info__title">{{series_title}}</h2>
            <div class="series-info__count">
                <template v-if="is_loading">
                    <Icon icon="line-md:loading-twotone-loop" class="mr-1" width="18px" height="18px" />
                    読み込んでいます...
                </template>
                <template v-else-if="series_programs !== null">録画 {{series_programs.length}}件</template>
            </div>
        </section>
        <!-- 読み込みに失敗したときと、ほかの回の録画がないときのメッセージ -->
        <div class="series-empty" v-if="!is_loading && series_programs === null">
            <Icon class="series-empty__icon" icon="fluent:warning-20-regular" width="44px" height="44px" />
            <div class="series-empty__message">同じ番組の録画を読み込めませんでした。</div>
            <v-btn class="series-empty__button" variant="flat" color="background-lighten-2" @click="fetchSeriesPrograms()">
                <Icon icon="fluent:arrow-clockwise-16-regular" width="18px" height="18px" />
                <span class="ml-1">再読み込み</span>
            </v-btn>
        </div>
        <div class="series-empty" v-else-if="!is_loading && series_programs !== null && series_programs.length <= 1">
            <Icon class="series-empty__icon" icon="fluent:video-clip-multiple-20-regular" width="44px" height="44px" />
            <div class="series-empty__message">同じ番組のほかの回の録画はありません。</div>
        </div>
        <div class="series-programs" v-if="series_programs !== null && series_programs.length > 1">
            <!-- RecordedProgram はダイアログを含む複数のルート要素を持ち、class を引き継がないため、div で包む -->
            <div class="series-programs__item" v-for="program in series_programs" :key="program.id"
                :class="{'series-programs__item--current': program.id === playerStore.recorded_program.id}">
                <RecordedProgram :program="program" />
            </div>
        </div>
    </div>
</template>
<script lang="ts">

import { mapStores } from 'pinia';
import { defineComponent } from 'vue';

import RecordedProgram from '@/components/Videos/RecordedProgram.vue';
import Videos, { IRecordedProgram } from '@/services/Videos';
import usePlayerStore from '@/stores/PlayerStore';
import { ProgramUtils } from '@/utils/ProgramUtils';

export default defineComponent({
    name: 'Panel-SeriesTab',
    components: {
        RecordedProgram,
    },
    data() {
        return {
            // 視聴中の録画番組と同じ作品の録画番組のリスト (放送日時の古い順、読み込みに失敗した場合は null)
            series_programs: [] as IRecordedProgram[] | null,
            is_loading: true,
        };
    },
    computed: {
        ...mapStores(usePlayerStore),

        // 視聴中の録画番組の作品名
        series_title(): string {
            return ProgramUtils.extractSeriesTitle(this.playerStore.recorded_program.title);
        },
    },
    watch: {
        // 再生画面のまま別の録画番組に切り替えたときも、その録画番組の作品で取得し直す
        'playerStore.recorded_program.id': {
            handler() {
                this.fetchSeriesPrograms();
            },
            immediate: true,
        },
    },
    methods: {
        /**
         * 視聴中の録画番組と同じ作品の録画番組を取得する
         * 作品名で録画番組を検索し、検索結果から作品名が一致するものだけを残す
         * (検索は部分一致のため、「ニュース」で「ニュースウオッチ9」も見つかるが、作品名が異なるので除外される)
         */
        async fetchSeriesPrograms(): Promise<void> {
            // 録画番組の情報を読み込む前 (ID が -1) は取得しない
            const recordedProgramId = this.playerStore.recorded_program.id;
            if (recordedProgramId === -1) {
                return;
            }
            const seriesTitle = this.series_title;
            this.is_loading = true;

            // 検索結果はページに分かれて返るため、すべてのページを取得する
            // 長寿番組で件数が多すぎる場合に備え、取得するページ数には上限を設ける
            const MAX_PAGES = 10;
            const programs: IRecordedProgram[] = [];
            let isFailed = false;
            let fetchedCount = 0;
            for (let page = 1; page <= MAX_PAGES; page++) {
                const result = await Videos.searchVideos(seriesTitle, 'asc', page);
                if (result === null) {
                    isFailed = true;
                    break;
                }
                fetchedCount += result.recorded_programs.length;
                for (const program of result.recorded_programs) {
                    if (ProgramUtils.extractSeriesTitle(program.title) === seriesTitle) {
                        programs.push(program);
                    }
                }
                // 最後のページまで取得したら終える
                if (result.recorded_programs.length === 0 || fetchedCount >= result.total) {
                    break;
                }
            }

            // 取得を待つ間に別の録画番組に切り替えた場合は反映しない
            if (this.playerStore.recorded_program.id !== recordedProgramId) {
                return;
            }
            this.series_programs = isFailed ? null : programs;
            this.is_loading = false;
        },
    },
});

</script>
<style lang="scss" scoped>

.series-container {
    padding-left: 16px;
    padding-right: 16px;
    overflow-y: auto;
    @include tablet-vertical {
        margin-top: 20px;
        padding-left: 24px;
        padding-right: 24px;
    }
    @include smartphone-horizontal {
        margin-top: 12px;
    }
    @include smartphone-vertical {
        margin-top: 14px;
    }
}

.series-info {
    padding-top: 12px;
    padding-bottom: 8px;
    user-select: none;

    &__title {
        font-size: 20px;
        font-weight: bold;
        line-height: 1.45;
        @include tablet-vertical {
            font-size: 18px;
        }
        @include smartphone-horizontal {
            font-size: 18px;
        }
        @include smartphone-vertical {
            font-size: 18px;
        }
    }

    &__count {
        display: flex;
        align-items: center;
        margin-top: 4px;
        color: rgb(var(--v-theme-text-darken-1));
        font-size: 13.5px;
    }
}

.series-empty {
    display: flex;
    flex-direction: column;
    align-items: center;
    padding-top: 40px;
    padding-bottom: 40px;
    color: rgb(var(--v-theme-text-darken-1));
    user-select: none;

    &__icon {
        margin-bottom: 12px;
    }

    &__message {
        font-size: 14px;
        text-align: center;
    }

    &__button {
        margin-top: 16px;
    }
}

.series-programs {
    display: flex;
    flex-direction: column;
    gap: 4px;
    padding-bottom: 16px;

    // パネルは横幅が狭いため、録画番組の一覧の部品を、スマホ縦画面と同じくサムネイルを小さくした配置で表示する
    :deep(.recorded-program) {
        height: auto;
        padding: 0px 8px;
        border-radius: 8px;
        overflow: hidden;
        contain-intrinsic-height: auto 100px;
    }
    :deep(.recorded-program__container) {
        padding: 8px 0px;
    }
    :deep(.recorded-program__thumbnail) {
        width: 120px;
        height: auto;
    }
    :deep(.recorded-program__content) {
        margin-left: 10px;
        // 右端のマイリスト・メニューのボタンと重ならないようにする
        margin-right: 28px;
    }
    :deep(.recorded-program__content-title) {
        display: -webkit-box;
        font-size: 13px;
        line-height: 1.4;
        white-space: normal;
        -webkit-line-clamp: 2;  // 2行までに制限
        -webkit-box-orient: vertical;
    }
    :deep(.recorded-program__content-meta) {
        flex-direction: column;
        align-items: flex-start;
        font-size: 12px;
    }
    :deep(.recorded-program__content-meta-time) {
        // PC 向けの最小幅を外し、収まらない部分は省略して表示する
        min-width: 0 !important;
        max-width: 100%;
        margin-top: 1px;
        margin-left: 0px;
        overflow: hidden;
        white-space: nowrap;
        text-overflow: ellipsis;
    }
    :deep(.recorded-program__content-description) {
        font-size: 12px;
    }
    :deep(.recorded-program__mylist), :deep(.recorded-program__menu) {
        right: 4px;
    }

    // 視聴中の回は背景色を変えて、一覧のどこを見ているかを分かるようにする
    .series-programs__item--current :deep(.recorded-program) {
        background: rgb(var(--v-theme-background-lighten-2));
    }
}

</style>
