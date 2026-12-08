// Sequenced "ticking" pluck: saw + square through a snappy filter envelope,
// with a dotted-eighth echo. The investigative-documentary arp sound.
tempo(job.bpm)
const s = seq(notes)
const fenv = s.trig.ad(0.002, 0.14)
s.saw()
  .add(s.sqr().gain(0.45))
  .lpf(fenv.scale(0, 1, 64, 102), 0.3)
  .mul(s.gate.adsr(0.002, 0.2, 0.2, 0.08))
  .mul(s.vel.scale(0, 1, 0.35, 1))
  .delay(45 / job.bpm, 0.38, 0.32, 0.45)
  .gain(0.5)
  .out()
