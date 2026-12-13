// Integrate each 16 kHz output interval over the device's native samples. Keep
// fractional input frames between render blocks, including at 44.1 kHz.
class LivePcm extends AudioWorkletProcessor {
  constructor() {
    super();
    this.samples = new Float32Array(1600);
    this.used = this.area = this.phase = 0;
  }
  process(inputs) {
    const channel = inputs[0]?.[0];
    if (channel) {
      for (const sample of channel) {
        let left = 16000;
        while (left > 0) {
          const taken = Math.min(sampleRate - this.phase, left);
          this.area += sample * taken;
          this.phase += taken;
          left -= taken;
          if (this.phase === sampleRate) {
            this.samples[this.used++] = this.area / sampleRate;
            this.phase = this.area = 0;
            if (this.used === this.samples.length) {
              this.port.postMessage(this.samples, [this.samples.buffer]);
              this.samples = new Float32Array(1600);
              this.used = 0;
            }
          }
        }
      }
    }
    return true;
  }
}
registerProcessor("live-pcm", LivePcm);
