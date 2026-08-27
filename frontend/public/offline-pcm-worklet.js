class OfflinePcmProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.outputRate = 16000;
    this.pending = [];
    this.pendingLength = 0;
    this.port.onmessage = (event) => {
      if (event.data === "flush") {
        this.emit();
        this.port.postMessage("flushed");
      }
    };
  }

  emit() {
    if (!this.pendingLength) return;
    const chunk = new Float32Array(this.pendingLength);
    let offset = 0;
    this.pending.forEach((item) => { chunk.set(item, offset); offset += item.length; });
    this.pending = [];
    this.pendingLength = 0;
    this.port.postMessage(chunk.buffer, [chunk.buffer]);
  }

  process(inputs) {
    const input = inputs[0]?.[0];
    if (!input?.length) return true;
    const ratio = sampleRate / this.outputRate;
    const part = new Float32Array(Math.max(1, Math.floor(input.length / ratio)));
    for (let i = 0; i < part.length; i += 1) {
      part[i] = input[Math.min(input.length - 1, Math.floor(i * ratio))];
    }
    this.pending.push(part);
    this.pendingLength += part.length;
    if (this.pendingLength >= this.outputRate) {
      this.emit();
    }
    return true;
  }
}

registerProcessor("offline-pcm-processor", OfflinePcmProcessor);
