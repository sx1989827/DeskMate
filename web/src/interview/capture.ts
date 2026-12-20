// 麦克风采集（仅 Chrome）：16k AudioContext → AudioWorklet → 每 20ms 回调一帧 16k int16 PCM。
import processorUrl from './processor.ts?worker&url';
export class MicCapture {
  /** 每产出一帧（ArrayBuffer，内容是 Int16 小端，640 字节）就调用一次 */
  onFrame: (pcm: ArrayBuffer) => void = () => {};

  private ctx?: AudioContext;
  private stream?: MediaStream;

  /** 在用户点击的回调里调用 */
  async start(): Promise<void> {
    // 先同步创建 context：采样率直接设成 16k，麦克风的 48k 由 Chrome 内部重采样
    this.ctx = new AudioContext({ sampleRate: 16000 });

    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });

    await this.ctx.audioWorklet.addModule(processorUrl);
    const source = this.ctx.createMediaStreamSource(this.stream);
    const node = new AudioWorkletNode(this.ctx, 'capture-processor');
    node.port.onmessage = (e: MessageEvent<ArrayBuffer>) => this.onFrame(e.data);

    // 接一个音量为 0 的 GainNode 到输出端：保证 worklet 被调度，同时不会把自己的声音放出来
    const mute = this.ctx.createGain();
    mute.gain.value = 0;
    source.connect(node).connect(mute).connect(this.ctx.destination);

    await this.ctx.resume();
  }

  async stop(): Promise<void> {
    this.stream?.getTracks().forEach((t) => t.stop()); // 浏览器标签上的麦克风图标会消失
    await this.ctx?.close();
    this.stream = undefined;
    this.ctx = undefined;
  }
}