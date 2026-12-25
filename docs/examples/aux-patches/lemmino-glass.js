// Glassy FM bell for sequenced arps: bright attack that decays to a soft
// sine, with a wide dotted-eighth echo. Alternative to lemmino-pluck.
tempo(job.bpm)
const s = seq(notes)
const echoTime = 45 / job.bpm
const repeats = param("echo_repeats", 0.42, 0, 0.8)
rings(echoTime * Math.log(0.003) / Math.log(repeats)) // until 50 dB down
const body = param("body", 0.4, 0, 4)
s.fm(s.trig.ad(0.001, param("strike_length", 0.25, 0.02, 1.5))
      .scale(0, 1, body, body + param("harshness", 2.8, 0, 12)),
    param("metal", 3.5, 0.5, 9))
  .mul(s.gate.adsr(
    param("attack", 0.002, 0.001, 0.5),
    param("decay", 0.35, 0.02, 2),
    param("sustain", 0.3, 0, 1),
    param("release", 0.2, 0.01, 2)))
  .mul(s.vel.scale(0, 1, 0.35, 1))
  .lpf(param("brightness", 104, 60, 130), 0.1)
  .delay(echoTime, repeats, param("echo", 0.35, 0, 0.8), 0.4)
  .gain(0.45)
  .out()
