
/**
 * 過去ログコメントから「コメントの勢い」と「ジャンプ先マーカー」を算出するユーティリティ
 * komeview (https://github.com/nyumen/komeview, MIT License, (c) kamm) の
 * src/app/density.ts と src/shared/markers.ts を、KonomiTV の過去ログコメント (秒単位の再生位置) 向けに移植したもの
 * 検出アルゴリズム・しきい値は komeview と同一にしてある
 */

/** 計算に必要なコメント情報 (time: 再生位置 [秒]) */
export interface ICommentForJump {
    time: number;
    text: string;
}

export const COMMENT_JUMP_MARKERS = [
    {
        key: 'start',
        label: 'ｷﾀ━━━━(ﾟ∀ﾟ)━━━━!!',
        short_label: 'ｷﾀ',
        shortcut_key: 'KeyK',
        color: '#22d3ee',
        regexp: /^(ｷﾀ|キタ)[ｰー━].*[!！]$|^きたあ{0,}$|^(始|はじ)まっ?た|hjmt|ｈｊｍｔ$/i,
    },
    {
        key: 'op',
        label: 'オープニング',
        short_label: 'OP',
        shortcut_key: 'KeyO',
        color: '#a78bfa',
        regexp: /^出?(OP|ＯＰ)$/i,
    },
    {
        key: 'aPart',
        label: 'Aパート',
        short_label: 'A',
        shortcut_key: 'KeyA',
        color: '#34d399',
        regexp: /^(A|Ａ)$/,
    },
    {
        key: 'bPart',
        label: 'Bパート',
        short_label: 'B',
        shortcut_key: 'KeyB',
        color: '#fbbf24',
        regexp: /^(B|Ｂ)$/,
    },
    {
        key: 'ed',
        label: 'エンディング',
        short_label: 'ED',
        shortcut_key: 'KeyE',
        color: '#f87171',
        regexp: /^(ED|ＥＤ)$/i,
    },
    {
        key: 'cPart',
        label: 'Cパート',
        short_label: 'C',
        shortcut_key: 'KeyC',
        color: '#f472b6',
        regexp: /^(C|Ｃ)$/,
    },
] as const;

export type CommentJumpMarkerKey = (typeof COMMENT_JUMP_MARKERS)[number]['key'];

/** マーカーの 1 出現 (同じ種類が複数回現れうる) */
export interface ICommentJumpMarker {
    key: CommentJumpMarkerKey;
    /** ジャンプ先の再生位置 (秒) */
    time: number;
}

/** 「密集」とみなすウィンドウ幅 (komeview / NCOverlay と同じ 8 秒) */
const CLUSTER_WINDOW_SECONDS = 8;
/** 同じ種類のマーカー同士はこれ以上離れていないと別の出現とみなさない (近接統合) */
const MIN_SEPARATION_SECONDS = 5 * 60;

/**
 * 各マーカーの出現位置 (複数可) を時系列順に返す
 * 1. 種類ごとに該当コメントを集め、8 秒ウィンドウのクラスタを列挙
 * 2. コメント数の多いクラスタから順に採用し、採用済みと 5 分未満の近接クラスタは統合 (棄却)
 * 3. 誤検出抑制: 最良クラスタは無条件で採用、2 箇所目以降は「コメント 2 件以上 かつ 最良の 20% 以上」を要求
 */
export function findCommentJumpMarkers(comments: ICommentForJump[]): ICommentJumpMarker[] {
    const sorted = [...comments].sort((a, b) => a.time - b.time);
    if (sorted.length === 0) return [];

    const result: ICommentJumpMarker[] = [];
    for (const { key, regexp } of COMMENT_JUMP_MARKERS) {
        const matched = sorted.filter(({ text }) => regexp.test(text));
        if (matched.length === 0) continue;

        // 8 秒ウィンドウのクラスタを列挙 (開始点を各該当コメントに置く)
        const clusters: { time: number; count: number }[] = [];
        for (let i = 0; i < matched.length; i++) {
            const first = matched[i];
            let j = i;
            while (j + 1 < matched.length && matched[j + 1].time - first.time <= CLUSTER_WINDOW_SECONDS) {
                j++;
            }
            const last = matched[j];
            // komeview と同じ位置補正 (クラスタ先頭からわずかに後ろへ)。komeview の ms 単位の切り捨てに合わせる
            const adjust_offset = Math.trunc((last.time - first.time) * 1000 / 10) / 1000;
            clusters.push({ time: first.time + adjust_offset, count: j - i + 1 });
        }

        // コメント数の多い順に採用し、採用済みの 5 分以内は統合 (棄却)
        const accepted: { time: number; count: number }[] = [];
        const by_count = [...clusters].sort((a, b) => b.count - a.count || a.time - b.time);
        for (const cluster of by_count) {
            if (accepted.some((a) => Math.abs(a.time - cluster.time) < MIN_SEPARATION_SECONDS)) continue;
            accepted.push(cluster);
        }
        if (accepted.length === 0) continue;

        // 誤検出抑制: 2 箇所目以降は最低件数と相対件数を要求
        const best_count = accepted[0].count;
        accepted
            .filter((c, index) => index === 0 || (c.count >= 2 && c.count >= best_count * 0.2))
            .forEach((c) => result.push({ key, time: c.time }));
    }
    return result.sort((a, b) => a.time - b.time);
}

/** sorted_times から target 以上になる最初のインデックスを返す (二分探索) */
function lowerBound(sorted_times: number[], target: number): number {
    let lo = 0;
    let hi = sorted_times.length;
    while (lo < hi) {
        const mid = (lo + hi) >> 1;
        if (sorted_times[mid] < target) lo = mid + 1;
        else hi = mid;
    }
    return lo;
}

/** コメントの勢いの算出結果 */
export interface ICommentDensity {
    /** 総コメント数 */
    total: number;
    /** 平均 (総数 ÷ 総時間 [分]) */
    average_per_minute: number;
    /** 最大 (60 秒スライディング窓のコメ/分の最大値) */
    max_per_minute: number;
    /** 勢い波形用のビン (各ビン = コメ/分、中心化 W=10 秒) */
    bins: number[];
    /** bins の最大値 (描画の正規化用) */
    bin_max: number;
}

/**
 * コメントの勢い (コメ/分) をスライディングウィンドウ方式で算出する (komeview の computeDensity と同一)
 * @param comment_times コメントの再生位置 (秒) のリスト
 * @param duration_seconds 動画の長さ (秒)
 * @param bin_count 波形のサンプリング点数
 */
export function computeCommentDensity(comment_times: number[], duration_seconds: number, bin_count = 400): ICommentDensity {
    const sorted = [...comment_times].sort((a, b) => a - b);
    const total = sorted.length;
    const average_per_minute = duration_seconds > 0 ? total / (duration_seconds / 60) : 0;

    // max: 60 秒スライディング窓に入る最大コメント数 (= コメ/分)
    let max_count = 0;
    let lo = 0;
    for (let hi = 0; hi < sorted.length; hi++) {
        while (sorted[hi] - sorted[lo] > 60) lo++;
        max_count = Math.max(max_count, hi - lo + 1);
    }

    // bins: 中心化 W=10 秒 の勢いを bin_count 点サンプリング
    const WINDOW_SECONDS = 10;
    const bins = new Array<number>(bin_count).fill(0);
    let bin_max = 0;
    for (let i = 0; i < bin_count; i++) {
        const center = ((i + 0.5) / bin_count) * duration_seconds;
        const count = lowerBound(sorted, center + WINDOW_SECONDS / 2) - lowerBound(sorted, center - WINDOW_SECONDS / 2);
        bins[i] = count * (60 / WINDOW_SECONDS);
        bin_max = Math.max(bin_max, bins[i]);
    }

    return { total, average_per_minute, max_per_minute: max_count, bins, bin_max };
}
