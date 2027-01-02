// Small helpers for phones: iOS detection and keeping the screen on during an interview.

export const isIOS = (): boolean =>
    /iPhone|iPad|iPod/.test(navigator.userAgent) ||
    (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1); // iPadOS reports as a Mac

type Sentinel = { release: () => Promise<void>; addEventListener: (t: 'release', f: () => void) => void };

/** Keeps the screen from turning off while wanted (Screen Wake Lock API; iOS Safari 18.4+, Chrome 84+).
 *  The browser drops the lock whenever the page is hidden, so call acquire() again when it is visible. */
export class ScreenKeeper {
    private sentinel?: Sentinel;
    private wanted = false;

    async acquire(): Promise<void> {
        this.wanted = true;
        const wl = (navigator as Navigator & { wakeLock?: { request: (t: 'screen') => Promise<Sentinel> } }).wakeLock;
        if (!wl || this.sentinel || document.visibilityState !== 'visible') return;
        try {
            this.sentinel = await wl.request('screen');
            this.sentinel.addEventListener('release', () => (this.sentinel = undefined));
        } catch {
            // not allowed (battery saver, unsupported): the interview still works, the screen may turn off
        }
    }

    async release(): Promise<void> {
        this.wanted = false;
        const s = this.sentinel;
        this.sentinel = undefined;
        await s?.release().catch(() => {});
    }

    get isWanted(): boolean {
        return this.wanted;
    }
}
