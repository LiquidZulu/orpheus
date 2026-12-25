// Fat filtered saw bass: velocity opens the filter.
tempo(job.bpm)
const s = seq(notes)
const env = s.gate.adsr(
  param("attack", 0.004, 0.001, 0.3),
  param("decay", 0.09, 0.01, 1),
  param("sustain", 0.55, 0, 1),
  param("release", 0.12, 0.01, 1.5))
const cutoff = s.vel.scale(0, 1, 60, param("brightness", 92, 62, 125))
s.saw()
  .lpf(cutoff, param("resonance", 0.3, 0, 0.95))
  .shape(param("harshness", 0, 0, 1))
  .mul(env)
  .mul(s.vel.scale(0, 1, 0.4, 1))
  .gain(0.55)
  .out()
