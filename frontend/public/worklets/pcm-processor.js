// public/worklets/pcm-processor.js
// WebAudio AudioWorkletProcessor thu âm PCM mono 16kHz từ microphone track

class PCMProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.bufferSize = 4096; // Kích thước buffer mỗi lần phát sự kiện
    this.buffer = new Float32Array(this.bufferSize);
    this.bufferIndex = 0;
    this.port.onmessage = (event) => {
      if (event.data?.type !== "flush") return;
      const partial = this.toInt16(this.bufferIndex);
      this.buffer = new Float32Array(this.bufferSize);
      this.bufferIndex = 0;
      this.port.postMessage({ type: "flushed", buffer: partial.buffer }, [partial.buffer]);
    };
  }

  toInt16(length) {
    const int16Array = new Int16Array(length);
    for (let j = 0; j < length; j++) {
      const s = Math.max(-1, Math.min(1, this.buffer[j]));
      int16Array[j] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    return int16Array;
  }

  process(inputs, outputs, parameters) {
    const input = inputs[0];
    if (!input || input.length === 0) return true;

    const channelData = input[0]; // Kênh audio mono (kênh 0)

    for (let i = 0; i < channelData.length; i++) {
      this.buffer[this.bufferIndex++] = channelData[i];

      if (this.bufferIndex >= this.bufferSize) {
        // Chuyển đổi Float32 [-1.0, 1.0] sang Int16 [-32768, 32767]
        const int16Array = this.toInt16(this.bufferSize);

        // Gửi mảng Int16 ArrayBuffer về main thread
        this.port.postMessage(int16Array.buffer, [int16Array.buffer]);

        // Reset buffer
        this.buffer = new Float32Array(this.bufferSize);
        this.bufferIndex = 0;
      }
    }

    return true;
  }
}

registerProcessor('pcm-processor', PCMProcessor);
