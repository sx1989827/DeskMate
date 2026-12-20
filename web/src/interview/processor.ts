/// <reference types="audioworklet" />

class CaptureProcessor extends AudioWorkletProcessor {
  private frame = new Int16Array(320);
  private len = 0;
  constructor() {
    super();
    this.frame = new Int16Array(320);
    this.len = 0;
  }

  process(inputs:any) {
    const ch = inputs[0] && inputs[0][0]; // 单声道，只取第一个声道；麦克风还没出数据时为空
    if (!ch) return true;

    for (let i = 0; i < ch.length; i++) {
      const s = Math.max(-1, Math.min(1, ch[i])); // 截断，防止溢出
      this.frame[this.len++] = s < 0 ? s * 0x8000 : s * 0x7fff; // int16 范围不对称：-32768 ~ 32767

      if (this.len === this.frame.length) {
        // 第二个参数是 transfer list：buffer 直接转移给主线程，不拷贝
        this.port.postMessage(this.frame.buffer, [this.frame.buffer]);
        this.frame = new Int16Array(320);
        this.len = 0;
      }
    }
    return true; // 返回 true 表示节点继续存活
  }
}

registerProcessor('capture-processor', CaptureProcessor);
export {};