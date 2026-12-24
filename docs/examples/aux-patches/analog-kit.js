// Synthesized drum kit mapped from GM percussion keys.
// Drum voices carry their own envelopes; trig retriggers them.
tempo(job.bpm)

const kicks = seq(notesWhere((n) => n.pitch === 36 || n.pitch === 35))
kicks.trig.kick(hz(param("kick_pitch", 50, 25, 110)), param("kick_punch", 4, 1, 12),
    param("kick_length", 0.3, 0.05, 1.5), param("kick_click", 0.3, 0, 1))
  .mul(kicks.vel).gain(param("kick_level", 0.95, 0, 1.5)).out()

const snares = seq(notesWhere((n) => n.pitch === 38 || n.pitch === 40 || n.pitch === 39))
snares.trig.snare(hz(param("snare_pitch", 180, 90, 400)), 0.4,
    param("snare_length", 0.15, 0.03, 0.8), param("snare_noise", 0.7, 0, 1))
  .mul(snares.vel).gain(param("snare_level", 0.65, 0, 1.5)).out()

const hatTone = param("hat_harshness", 0.6, 0, 1)
const hatLevel = param("hat_level", 1, 0, 2)
const hatsClosed = seq(notesWhere((n) => n.pitch === 42 || n.pitch === 44))
hatsClosed.trig.hihat(param("hat_length", 0.05, 0.01, 0.3), hatTone)
  .mul(hatsClosed.vel).gain(0.4 * hatLevel).out()

const hatsOpen = seq(notesWhere((n) => n.pitch === 46))
hatsOpen.trig.hihat(0.3, hatTone).mul(hatsOpen.vel).gain(0.35 * hatLevel).out()

const perc = seq(notesWhere((n) => [37, 54, 69, 70, 75, 76, 77].includes(n.pitch)))
perc.trig.hihat(0.03, 1).mul(perc.vel).gain(param("perc_level", 0.3, 0, 1.5)).out()
