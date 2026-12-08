// Deep sine sub with a touch of triangle + saturation so it still reads
// on small speakers. Sustained, slightly soft attack.
tempo(job.bpm)
const s = seq(notes)
s.sin()
  .add(s.tri().gain(0.3))
  .shape(0.35)
  .lpf(70, 0.1)
  .mul(s.gate.adsr(0.006, 0.25, 0.85, 0.14))
  .mul(s.vel.scale(0, 1, 0.5, 1))
  .gain(0.7)
  .out()
