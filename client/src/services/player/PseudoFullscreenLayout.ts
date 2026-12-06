/** iOS のデスクトップ表示では iPhone 表記が消えるため、タッチ対応も併せて判定する。 */
export function IsIOSFullscreenDevice(userAgent: string, platform: string, maxTouchPoints: number, webkitTouchCallout: boolean): boolean {
    if (/iPhone|iPad|iPod/i.test(userAgent + ' ' + platform)) return true;
    return maxTouchPoints > 0 && (webkitTouchCallout || /MacIntel|Macintosh/i.test(platform + ' ' + userAgent));
}

/** ロック状態は推測せず、実際の表示領域が縦長の iPhone だけを回転する。 */
export function GetPseudoFullscreenGeometry(width: number, height: number, isIPhone: boolean) {
    const rotated = isIPhone && height > width;
    return {rotated, width: rotated ? height : width, height: rotated ? width : height};
}

/** 同じプレイヤー DOM のレイアウトだけを変更する。配信や再生位置には触れない。 */
export function CreatePseudoFullscreenLayout(container: HTMLElement): () => void {
    const properties = ['--pseudo-width', '--pseudo-height', '--pseudo-left', '--pseudo-top', '--pseudo-exit-size', 'transform', 'transform-origin'];
    const previous = properties.map(name => [name, container.style.getPropertyValue(name), container.style.getPropertyPriority(name)]);
    const previousRotation = container.getAttribute('data-pseudo-rotated');
    const abort = new AbortController();
    const ranges: {input: HTMLInputElement, sync: () => void}[] = [];
    // 画質の切り替えやプレイヤーの再起動では video 要素が作り直されるため、参照を保持せずに毎回取得する
    // 画質の切り替え中は新旧 2 つの video 要素が並ぶため、再生に使われている方を優先する
    const getVideo = () => container.querySelector<HTMLVideoElement>('video.dplayer-video-current') ?? container.querySelector('video');
    // DPlayer のドラッグ計算は画面の X 座標を使うため、回転中だけブラウザー標準の range に任せる。
    // 通常表示・横長表示では元の操作をそのまま使う。
    const addRange = (selector: string, label: string, kind: 'Seek' | 'Volume') => {
        const parent = container.querySelector<HTMLElement>(selector);
        if (!parent || !getVideo()) return;
        const input = document.createElement('input');
        input.type = 'range';
        input.className = 'pseudo-rotated-range';
        input.setAttribute('aria-label', label);
        input.min = '0';
        input.step = kind === 'Seek' ? '0.1' : '0.01';
        input.hidden = container.getAttribute('data-pseudo-rotated') !== 'true';
        const sync = () => {
            const video = getVideo();
            if (!video) return;
            input.max = kind === 'Seek' ? String(Number.isFinite(video.duration) ? video.duration : 0) : '1';
            input.value = String(kind === 'Seek' ? video.currentTime : video.volume);
            input.disabled = Number(input.max) === 0;
        };
        sync();
        for (const event of ['pointerdown', 'mousedown', 'touchstart', 'click']) {
            input.addEventListener(event, e => e.stopPropagation(), {signal: abort.signal});
        }
        input.addEventListener('keydown', event => {
            if (event.key !== 'Escape') event.stopPropagation();
        }, {signal: abort.signal});
        input.addEventListener('input', () => {
            container.dispatchEvent(new CustomEvent(`KonomiPseudoFullscreen${kind}`, {bubbles: true, detail: Number(input.value)}));
        }, {signal: abort.signal});
        parent.append(input);
        ranges.push({input, sync});
    };
    const addRanges = () => {
        // プレイヤーの再起動で DPlayer が HTML を作り直すと、追加した range も消えるため、消えたものを追加し直す
        for (const range of ranges.splice(0)) {
            if (range.input.isConnected) ranges.push(range);
        }
        if (ranges.length > 0) return;
        if (container.classList.contains('watch-container--video')) addRange('.dplayer-bar-wrap', '再生位置', 'Seek');
        addRange('.dplayer-volume-bar-wrap', '音量', 'Volume');
    };
    addRanges();
    // video 要素のイベントはバブリングしないため、キャプチャで受け取り、作り直された video 要素にも追従する
    for (const event of ['timeupdate', 'durationchange', 'volumechange']) {
        container.addEventListener(event, () => {
            for (const range of ranges) range.sync();
        }, {capture: true, signal: abort.signal});
    }
    const dplayerContainer = container.querySelector('.watch-player__dplayer');
    const rangeObserver = new MutationObserver(addRanges);
    if (dplayerContainer) rangeObserver.observe(dplayerContainer, {childList: true});
    let frame: number | null = null;
    // iPhone のデスクトップ表示も、iOS のタッチ環境なら回転対象に含める。
    const isiOSPhone = () => IsIOSFullscreenDevice(navigator.userAgent, navigator.platform,
        navigator.maxTouchPoints, CSS.supports('-webkit-touch-callout', 'none'));
    // 画面の向きのロックがオフの iPhone を横向きにすると、Safari はアドレスバーを表示したままになり全画面にならない
    // ロックの状態は取得できないため、疑似全画面中に表示領域が横長になったことで判断し、ロックをオンにするよう 1 回だけ案内する
    // ホーム画面に追加したアプリとして開いている場合はアドレスバーが無く、横向きでも全画面で表示できるため案内しない
    const isStandalone = window.matchMedia('(display-mode: standalone)').matches ||
        (navigator as Navigator & {standalone?: boolean}).standalone === true;
    const isPhoneScreen = Math.min(screen.width, screen.height) < 600;
    let isRotationLockNoticeDispatched = false;
    const update = () => {
        frame = null;
        const viewport = window.visualViewport;
        const width = viewport?.width ?? window.innerWidth;
        const height = viewport?.height ?? window.innerHeight;
        // デスクトップ表示で縮小された場合も、実表示で48px相当のタップ領域を確保する。
        const scale = Math.max(0.1, viewport?.scale ?? 1);
        container.style.setProperty('--pseudo-exit-size', `${48 / Math.min(1, scale)}px`);
        // iPad は縦向きでも画面が広いため回転せず、画面の短辺が 600px 未満の iPhone だけを回転する
        const geometry = GetPseudoFullscreenGeometry(width, height, isiOSPhone() && Math.min(screen.width, screen.height) < 600);
        const left = (viewport?.offsetLeft ?? 0) + (geometry.rotated ? width : 0);
        container.style.setProperty('--pseudo-width', `${geometry.width}px`);
        container.style.setProperty('--pseudo-height', `${geometry.height}px`);
        container.style.setProperty('--pseudo-left', `${left}px`);
        container.style.setProperty('--pseudo-top', `${viewport?.offsetTop ?? 0}px`);
        // 回転は Safari でも確実にコンテナそのものへ適用し、終了時に元の値へ戻す。
        container.style.setProperty('transform', geometry.rotated ? 'rotate(90deg)' : 'none', 'important');
        container.style.setProperty('transform-origin', 'top left', 'important');
        container.setAttribute('data-pseudo-rotated', String(geometry.rotated));
        for (const range of ranges) range.input.hidden = !geometry.rotated;
        if (isRotationLockNoticeDispatched === false && isiOSPhone() && isPhoneScreen && isStandalone === false && geometry.rotated === false) {
            isRotationLockNoticeDispatched = true;
            container.dispatchEvent(new CustomEvent('KonomiPseudoFullscreenRotationLockRequired', {bubbles: true}));
        }
    };
    const schedule = () => {
        if (frame === null) frame = requestAnimationFrame(update);
    };
    window.addEventListener('resize', schedule);
    window.visualViewport?.addEventListener('resize', schedule);
    window.visualViewport?.addEventListener('scroll', schedule);
    update();
    return () => {
        if (frame !== null) cancelAnimationFrame(frame);
        window.removeEventListener('resize', schedule);
        window.visualViewport?.removeEventListener('resize', schedule);
        window.visualViewport?.removeEventListener('scroll', schedule);
        abort.abort();
        rangeObserver.disconnect();
        for (const range of ranges) range.input.remove();
        if (previousRotation === null) container.removeAttribute('data-pseudo-rotated');
        else container.setAttribute('data-pseudo-rotated', previousRotation);
        for (const [name, value, priority] of previous) {
            if (value) container.style.setProperty(name, value, priority);
            else container.style.removeProperty(name);
        }
    };
}
