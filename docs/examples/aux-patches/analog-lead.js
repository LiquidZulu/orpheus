// Soft square lead with tape echo.
tempo(job.bpm)
const s = seq(notes)
const repeats = param("echo_repeats", 0.3, 0, 0.8)
rings(0.375 * Math.log(0.003) / Math.log(repeats)) // until 50 dB down
const env = s.gate.adsr(
  param("attack", 0.01, 0.001, 0.5),
  param("decay", 0.12, 0.01, 1),
  param("sustain", 0.6, 0, 1),
  param("release", 0.25, 0.01, 2))
s.sqr()
  .lpf(param("brightness", 96, 60, 125), param("resonance", 0.15, 0, 0.95))
  .shape(param("harshness", 0, 0, 1))
  .mul(env)
  .mul(s.vel)
  .tape({
    time: 0.375,
    feedback: repeats,
    mix: param("echo", 0.25, 0, 0.8),
  })
  .gain(0.4)
  .out()
