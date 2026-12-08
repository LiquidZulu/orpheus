// Glassy FM bell for sequenced arps: bright attack that decays to a soft
// sine, with a wide dotted-eighth echo. Alternative to lemmino-pluck.
tempo(job.bpm)
const s = seq(notes)
s.fm(s.trig.ad(0.001, 0.25).scale(0, 1, 0.4, 3.2), 3.5)
  .mul(s.gate.adsr(0.002, 0.35, 0.3, 0.2))
  .mul(s.vel.scale(0, 1, 0.35, 1))
  .lpf(104, 0.1)
  .delay(45 / job.bpm, 0.42, 0.35, 0.4)
  .gain(0.45)
  .out()
