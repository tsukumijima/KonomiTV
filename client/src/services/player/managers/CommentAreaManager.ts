
import DPlayer from 'dplayer';

import PlayerManager from '@/services/player/PlayerManager';


/**
 * コメント描画領域の挙動を調整する PlayerManager
 * - DPlayer はコメントの行数を「描画領域の高さ ÷ 1 行の高さ」の端数込みで数えるため、最下段の行が描画領域の下端からはみ出して
 *   見切れることがある (コメント数が多いときに目立つ)。描画領域の高さを 1 行の高さの整数倍に切り捨てて DPlayer に見せることで、
 *   すべての行が領域内に収まるようにする
 * - コントロール表示時にコメント描画領域を狭める処理は、Player.vue の CSS 側で無効化している (描画領域が伸縮すると行の位置がずれて見づらいため)
 */
class CommentAreaManager implements PlayerManager {

    public readonly restart_required_when_quality_switched = false;

    private readonly player: DPlayer;
    private patched_element: HTMLElement | null = null;

    constructor(player: DPlayer) {
        this.player = player;
    }

    public async init(): Promise<void> {
        const danmaku = this.player.danmaku as unknown as { container: HTMLElement; options: { fontSize: number } } | undefined;
        if (danmaku === undefined || danmaku.container === undefined) return;
        const element = danmaku.container;
        const native_getter = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'offsetHeight')!.get!;
        // DPlayer の Danmaku.draw() と同じ式で 1 行の高さを求め、高さをその整数倍に切り捨てて返す
        Object.defineProperty(element, 'offsetHeight', {
            configurable: true,
            get(this: HTMLElement) {
                const height = native_getter.call(this) as number;
                let scale = this.offsetWidth / 1024 * 1.25;
                if (scale >= 1) scale = 1;
                const row_height = danmaku.options.fontSize * scale + 6 * scale;
                if (!(row_height > 0) || height <= row_height) return height;
                return Math.floor(height / row_height) * row_height;
            },
        });
        this.patched_element = element;
    }

    public async destroy(): Promise<void> {
        if (this.patched_element !== null) {
            // インスタンスに定義したプロパティを消し、HTMLElement.prototype の本来の getter に戻す
            delete (this.patched_element as unknown as Record<string, unknown>).offsetHeight;
            this.patched_element = null;
        }
    }
}

export default CommentAreaManager;
