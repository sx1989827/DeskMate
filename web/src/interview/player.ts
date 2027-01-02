// 下行播放：把服务端发来的 24k int16 PCM 块首尾相接地排进 Web Audio 时间线。
// 对应你 Python 里的 _on_output / _out_q / _leftover / PREBUFFER 这一整套。
import bg from "../assets/bg.mp3"
export class PcmPlayer {
    private ctx?: AudioContext;
    private nextTime = 0; // 下一块应该开始播放的时间点（ctx.currentTime 的时间轴）
    private sources = new Set<AudioBufferSourceNode>();
    private dropped = new Set<string>(); // 被 flush 掉的 utterance，之后迟到的块直接丢
    private voiceBus?: AudioNode;
    private ambience?: AudioBufferSourceNode;
    private ambienceGain?: GainNode;

    constructor(
        private readonly sampleRate = 24000,
        /** 预缓冲：第一块（或断流后的第一块）延后多少秒开始播，抵消网络抖动 */
        private readonly leadTime = 0.05,
    ) {
    }

    async startAmbience(url = bg, volume = 1): Promise<void> {
        const ctx = this.ctx;
        if (!ctx || this.ambience) return;
        const buf = await ctx.decodeAudioData(await (await fetch(url)).arrayBuffer());
        const src = ctx.createBufferSource();
        src.buffer = buf;
        src.loop = true;
        const gain = ctx.createGain();
        gain.gain.value = volume;
        src.connect(gain).connect(ctx.destination);
        src.start();
        this.ambience = src;
        this.ambienceGain = gain;
    }

    stopAmbience(): void {
        try {
            this.ambience?.stop();
        } catch {
        }
        this.ambience = undefined;
        this.ambienceGain = undefined;
    }

    /** Resume after the browser suspended playback (iPhone screen lock). Call from a tap. */
    async resume(): Promise<void> {
        if (this.ctx && this.ctx.state !== 'running') await this.ctx.resume().catch(() => {});
        this.nextTime = 0;
    }

    /** iOS: once the microphone is open, a suspend/resume cycle has been reported to bring playback
     *  volume back up. Harmless elsewhere; it does not help when the sound goes to the earpiece. */
    async kick(): Promise<void> {
        const ctx = this.ctx;
        if (!ctx) return;
        try {
            await ctx.suspend();
            await ctx.resume();
        } catch {
            // ignore
        }
    }

    /** 必须在用户点击的回调里调用（浏览器自动播放策略） */
    init(): void {
        this.ctx = new AudioContext({sampleRate: this.sampleRate});
        void this.ctx.resume();
        const highpass = this.ctx.createBiquadFilter();
        highpass.type = 'highpass';
        highpass.frequency.value = 400;

        const lowpass = this.ctx.createBiquadFilter();
        lowpass.type = 'lowpass';
        lowpass.frequency.value = 3400;

        highpass.connect(lowpass).connect(this.ctx.destination);
        this.voiceBus = highpass;
    }

    enqueue(utt: string, data: ArrayBuffer): void {
        const ctx = this.ctx;
        if (!ctx || this.dropped.has(utt)) return;

        // Int16 → Float32 [-1, 1)
        const i16 = new Int16Array(data);
        const f32 = new Float32Array(i16.length);
        for (let i = 0; i < i16.length; i++) f32[i] = i16[i] / 32768;

        const buf = ctx.createBuffer(1, f32.length, this.sampleRate);
        buf.copyToChannel(f32, 0);

        const src = ctx.createBufferSource();
        src.buffer = buf;
        src.connect(this.voiceBus ?? ctx.destination);

        // 队列已经播空（第一块，或网络卡顿导致断流）：重新留出预缓冲时间
        const earliest = ctx.currentTime + this.leadTime;
        if (this.nextTime < earliest) this.nextTime = earliest;

        src.start(this.nextTime);
        this.nextTime += buf.duration;

        this.sources.add(src);
        src.onended = () => this.sources.delete(src);
    }

    /** 已经排进队列的音频全部播完时 resolve */
    whenDrained(): Promise<void> {
        const ctx = this.ctx;
        if (!ctx) return Promise.resolve();
        const ms = Math.max(0, (this.nextTime - ctx.currentTime) * 1000);
        return new Promise((r) => setTimeout(r, ms));
    }

    /** 立刻停止所有正在播/排队的音频；传入 utt 则之后迟到的该句数据也会被丢弃 */
    flush(utt?: string): void {
        for (const s of this.sources) {
            try {
                s.stop();
            } catch {
                /* 还没开始的 source 调 stop 也没关系 */
            }
        }
        this.sources.clear();
        this.nextTime = 0;
        if (utt) this.dropped.add(utt);
    }

    /** 开始面试时的提示音，本地生成，不用服务端发 */
    beep(freq = 880, dur = 0.12, vol = 0.15): void {
        const ctx = this.ctx;
        if (!ctx) return;
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.frequency.value = freq;
        const t0 = ctx.currentTime;
        // 10ms 淡入淡出，避免"咔哒"声（和你 Python 里 _beep 的 fade 一个意思）
        gain.gain.setValueAtTime(0, t0);
        gain.gain.linearRampToValueAtTime(vol, t0 + 0.01);
        gain.gain.setValueAtTime(vol, t0 + dur - 0.01);
        gain.gain.linearRampToValueAtTime(0, t0 + dur);
        osc.connect(gain).connect(ctx.destination);
        osc.start(t0);
        osc.stop(t0 + dur);
    }

    async close(): Promise<void> {
        this.flush();
        await this.ctx?.close();
        this.ctx = undefined;
    }
}