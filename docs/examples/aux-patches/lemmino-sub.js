// Deep sine sub with a touch of triangle + saturation so it still reads
// on small speakers. Sustained, slightly soft attack.
tempo(job.bpm)
const s = seq(notes)
s.sin()
  .add(s.tri().gain(param("triangle", 0.3, 0, 1.5)))
  .shape(param("harshness", 0.35, 0, 1))
  .lpf(param("brightness", 70, 40, 120), 0.1)
  .mul(s.gate.adsr(
    param("attack", 0.006, 0.001, 0.5),
    param("decay", 0.25, 0.02, 2),
    param("sustain", 0.85, 0, 1),
    param("release", 0.14, 0.01, 1.5)))
  .mul(s.vel.scale(0, 1, 0.5, 1))
  .gain(0.7)
  .out()
