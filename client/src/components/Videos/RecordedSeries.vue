<template>
    <router-link v-ripple class="recorded-series" :to="{path: '/videos/series', query: {title: seriesTitle}}">
        <div class="recorded-series__container">
            <div class="recorded-series__thumbnail">
                <!-- サムネイルは最新の回のものを使う -->
                <img class="recorded-series__thumbnail-image" loading="lazy" decoding="async"
                    :src="Videos.getThumbnailURL(latestProgram)">
                <div class="recorded-series__thumbnail-count">
                    <Icon class="recorded-series__thumbnail-count-icon" icon="fluent:video-clip-multiple-16-filled" />
                    <span class="ml-1">{{programs.length}}</span>
                </div>
            </div>
            <div class="recorded-series__content">
                <div class="recorded-series__content-title">{{seriesTitle}}</div>
                <div class="recorded-series__content-meta">
                    <div class="recorded-series__content-meta-broadcaster" v-if="latestProgram.channel">
                        <img class="recorded-series__content-meta-broadcaster-icon" loading="lazy" decoding="async"
                            :src="`${Utils.api_base_url}/channels/${latestProgram.channel.id}/logo`">
                        <span class="recorded-series__content-meta-broadcaster-name">Ch: {{latestProgram.channel.channel_number}} {{latestProgram.channel.name}}</span>
                    </div>
                    <div class="recorded-series__content-meta-broadcaster" v-else>
                        <span class="recorded-series__content-meta-broadcaster-name">チャンネル情報なし</span>
                    </div>
                    <div class="recorded-series__content-meta-count">録画 {{programs.length}}件・最新 {{latestStartTime}}</div>
                </div>
                <div class="recorded-series__content-description">
                    最新の録画: <span v-html="ProgramUtils.decorateProgramInfo(latestProgram, 'title')"></span>
                </div>
            </div>
        </div>
    </router-link>
</template>
<script lang="ts" setup>

import { computed } from 'vue';

import Videos, { type IRecordedProgram } from '@/services/Videos';
import Utils, { dayjs, ProgramUtils } from '@/utils';

// Props
const props = defineProps<{
    // 番組タイトルから取り出した作品名
    seriesTitle: string;
    // この作品の録画番組のリスト (放送日時の新しい順に並べたもの、1件以上)
    programs: IRecordedProgram[];
}>();

// 最新の回の録画番組
const latestProgram = computed(() => props.programs[0]);

// 最新の回の放送日時
const latestStartTime = computed(() => {
    return Utils.apply28HourClock(dayjs(latestProgram.value.start_time).format('YYYY/MM/DD (dd) HH:mm'));
});

</script>
<style lang="scss" scoped>

// 録画番組のカード (RecordedProgram.vue) と同じ大きさ・配置にそろえる
.recorded-series {
    display: flex;
    position: relative;
    width: 100%;
    min-width: 0;
    max-width: 100%;
    height: 125px;
    padding: 0px 16px;
    color: rgb(var(--v-theme-text));
    background: rgb(var(--v-theme-background-lighten-1));
    transition: background-color 0.15s;
    text-decoration: none;
    user-select: none;
    box-sizing: border-box;
    cursor: pointer;
    content-visibility: auto;
    contain-intrinsic-height: auto 125px;
    @include smartphone-vertical {
        height: auto;
        padding: 0px 9px;
        contain-intrinsic-height: auto 115px;
    }

    &:hover {
        background: rgb(var(--v-theme-background-lighten-2));
    }
    // タッチデバイスで hover を無効にする
    @media (hover: none) {
        &:hover {
            background: rgb(var(--v-theme-background-lighten-1));
        }
    }

    // 最後の項目以外の下にボーダーを追加
    &:not(:last-child) > .recorded-series__container {
        border-bottom: 1px solid rgb(var(--v-theme-background-lighten-2));
    }

    &__container {
        display: flex;
        align-items: center;
        width: 100%;
        min-width: 0;
        height: 100%;
        padding: 12px 0px;
        @include smartphone-vertical {
            padding: 8px 0px;
        }
    }

    &__thumbnail {
        display: flex;
        align-items: center;
        flex-shrink: 0;
        aspect-ratio: 16 / 9;
        height: 100%;
        border-radius: 4px;
        position: relative;
        // 複数の録画をまとめたことが分かるよう、右側に重ねたカードの縁を見せる
        box-shadow: 4px 0px 0px -1px rgb(var(--v-theme-background-lighten-2)), 8px 0px 0px -2px rgb(var(--v-theme-gray));
        margin-right: 8px;
        @include smartphone-vertical {
            width: 120px;
            height: auto;
            aspect-ratio: 3 / 2;
        }

        &-image {
            width: 100%;
            border-radius: 4px;
            aspect-ratio: 16 / 9;
            object-fit: cover;
            @include smartphone-vertical {
                aspect-ratio: 3 / 2;
            }
        }

        &-count {
            display: flex;
            align-items: center;
            position: absolute;
            right: 4px;
            bottom: 4px;
            padding: 4px 6px;
            border-radius: 3px;
            background: rgba(0, 0, 0, 0.7);
            color: #fff;
            font-size: 13.5px;
            font-weight: 700;
            line-height: 1;
            @include smartphone-vertical {
                padding: 3px 5px;
                font-size: 12.5px;
            }

            &-icon {
                width: 17px;
                height: 17px;
                @include smartphone-vertical {
                    width: 15px;
                    height: 15px;
                }
            }
        }
    }

    &__content {
        display: flex;
        flex-direction: column;
        justify-content: center;
        flex-grow: 1;
        min-width: 0;
        margin-left: 16px;
        margin-right: 40px;
        @include tablet-vertical {
            margin-right: 16px;
        }
        @include smartphone-horizontal {
            margin-right: 20px;
        }
        @include smartphone-vertical {
            margin-left: 8px;
            margin-right: 0px;
        }

        &-title {
            min-width: 0;
            overflow: hidden;
            white-space: nowrap;
            text-overflow: ellipsis;
            font-size: 17px;
            font-weight: 600;
            font-feature-settings: "palt" 1;  // 文字詰め
            letter-spacing: 0.07em;  // 字間を少し空ける
            @include tablet-vertical {
                display: -webkit-box;
                font-size: 15px;
                line-height: 1.4;
                white-space: normal;
                -webkit-line-clamp: 2;  // 2行までに制限
                -webkit-box-orient: vertical;
            }
            @include smartphone-horizontal {
                font-size: 14px;
            }
            @include smartphone-vertical {
                display: -webkit-box;
                font-size: 13px;
                line-height: 1.4;
                white-space: normal;
                -webkit-line-clamp: 2;  // 2行までに制限
                -webkit-box-orient: vertical;
            }
        }

        &-meta {
            display: flex;
            align-items: center;
            margin-top: 4px;
            font-size: 13.8px;
            @include tablet-vertical {
                flex-wrap: wrap;
            }
            @include smartphone-horizontal {
                margin-top: 6px;
                flex-direction: column;
                align-items: flex-start;
            }
            @include smartphone-vertical {
                flex-direction: column;
                align-items: flex-start;
                margin-top: 4px;
                font-size: 12px;
            }

            &-broadcaster {
                display: flex;
                align-items: center;
                min-width: 0;

                &-icon {
                    flex-shrink: 0;
                    width: 28px;
                    height: 16px;
                    margin-right: 10px;
                    border-radius: 2px;
                    // 読み込まれるまでのアイコンの背景
                    background: linear-gradient(150deg, rgb(var(--v-theme-gray)), rgb(var(--v-theme-background-lighten-2)));
                    object-fit: cover;
                    @include smartphone-horizontal {
                        margin-right: 8px;
                    }
                    @include smartphone-vertical {
                        margin-right: 4px;
                        width: 24px;
                        height: 14px;
                    }
                }

                &-name {
                    color: rgb(var(--v-theme-text-darken-1));
                    overflow: hidden;
                    white-space: nowrap;
                    text-overflow: ellipsis;
                    @include tablet-vertical {
                        font-size: 13px;
                    }
                    @include smartphone-horizontal {
                        font-size: 13px;
                    }
                    @include smartphone-vertical {
                        margin-left: 4px;
                        font-size: 11.5px;
                    }
                }
            }

            &-count {
                display: inline-block;
                flex-shrink: 0;
                margin-left: auto;
                color: rgb(var(--v-theme-text-darken-1));
                height: 16px;
                line-height: 15.5px;
                @include desktop {
                    min-width: 236.5px;
                }
                @include tablet-horizontal {
                    min-width: 236.5px;
                }
                @include tablet-vertical {
                    margin-top: 2px;
                    margin-left: 0px;
                    font-size: 12px;
                }
                @include smartphone-horizontal {
                    margin-top: 2px;
                    margin-left: 0px;
                    font-size: 12px;
                }
                @include smartphone-vertical {
                    margin-top: 1px;
                    margin-left: 0px;
                    font-size: 11px;
                }
            }
        }

        &-description {
            display: -webkit-box;
            margin-top: 6px;
            color: rgb(var(--v-theme-text-darken-1));
            font-size: 11.5px;
            line-height: 1.55;
            overflow-wrap: break-word;
            font-feature-settings: "palt" 1;  // 文字詰め
            letter-spacing: 0.07em;  // 字間を少し空ける
            overflow: hidden;
            -webkit-line-clamp: 2;  // 2行までに制限
            -webkit-box-orient: vertical;
            @include tablet-vertical {
                display: block;
                margin-top: 3.5px;
                font-size: 11px;
                overflow-wrap: normal;
                white-space: nowrap;
                text-overflow: ellipsis;
            }
            @include smartphone-horizontal {
                margin-top: 3.5px;
                font-size: 11px;
            }
            @include smartphone-vertical {
                margin-top: 2.5px;
                margin-right: 12px;
                font-size: 10px;
                line-height: 1.45;
            }
        }
    }
}

</style>
