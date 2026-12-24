// Sequenced "ticking" pluck: saw + square through a snappy filter envelope,
// with a dotted-eighth echo. The investigative-documentary arp sound.
tempo(job.bpm)
const s = seq(notes)
const echoTime = 45 / job.bpm
const repeats = param("echo_repeats", 0.38, 0, 0.8)
rings(echoTime * Math.log(0.003) / Math.log(repeats)) // until 50 dB down
const fenv = s.trig.ad(0.002, param("snap", 0.14, 0.02, 1))
s.saw()
  .add(s.sqr().gain(param("square", 0.45, 0, 1.5)))
  .lpf(fenv.scale(0, 1, 64, param("brightness", 102, 66, 130)), param("resonance", 0.3, 0, 0.95))
  .shape(param("harshness", 0, 0, 1))
  .mul(s.gate.adsr(
    param("attack", 0.002, 0.001, 0.3),
    param("decay", 0.2, 0.02, 1.5),
    param("sustain", 0.2, 0, 1),
    param("release", 0.08, 0.01, 1.5)))
  .mul(s.vel.scale(0, 1, 0.35, 1))
  .delay(echoTime, repeats, param("echo", 0.32, 0, 0.8), 0.45)
  .gain(0.5)
  .out()
