// Return one tenth of a second of mono audio. The output stays silent.
class LivePcm extends AudioWorkletProcessor {
  constructor() {
    super();
    this.samples = new Float32Array(1600);
    this.used = 0;
  }
  process(inputs) {
    const channel = inputs[0]?.[0];
    if (channel) {
      for (const sample of channel) {
        this.samples[this.used++] = sample;
        if (this.used === this.samples.length) {
          this.port.postMessage(this.samples, [this.samples.buffer]);
          this.samples = new Float32Array(1600);
          this.used = 0;
        }
      }
    }
    return true;
  }
}
registerProcessor("live-pcm", LivePcm);
