// Cinematic electronic kit: long low kick, big snare (orpheus adds the
// room via the part's reverb send), tight hats. GM percussion keys in.
tempo(job.bpm)

const kicks = seq(notesWhere((n) => n.pitch === 36 || n.pitch === 35))
kicks.trig.kick(hz(param("kick_pitch", 44, 25, 110)), param("kick_punch", 5, 1, 12),
    param("kick_length", 0.6, 0.05, 1.5), param("kick_click", 0.25, 0, 1))
  .mul(kicks.vel).gain(param("kick_level", 1.0, 0, 1.5)).out()

const snares = seq(notesWhere((n) => [37, 38, 39, 40].includes(n.pitch)))
snares.trig.snare(hz(param("snare_pitch", 180, 90, 400)), 0.6,
    param("snare_length", 0.32, 0.03, 0.8), param("snare_noise", 0.7, 0, 1))
  .mul(snares.vel).gain(param("snare_level", 0.6, 0, 1.5)).out()

const hatTone = param("hat_harshness", 0.3, 0, 1)
const hatLevel = param("hat_level", 1, 0, 2)
const hatsClosed = seq(notesWhere((n) => n.pitch === 42 || n.pitch === 44))
hatsClosed.trig.hihat(param("hat_length", 0.05, 0.01, 0.3), hatTone)
  .mul(hatsClosed.vel).gain(1.4 * hatLevel).out()

const hatsOpen = seq(notesWhere((n) => n.pitch === 46))
hatsOpen.trig.hihat(0.3, 0.25).mul(hatsOpen.vel).gain(hatLevel).out()

const perc = seq(notesWhere((n) => [54, 69, 70, 75, 76, 77, 81].includes(n.pitch)))
perc.trig.hihat(0.03, 0.35).mul(perc.vel).gain(param("perc_level", 0.8, 0, 1.5)).out()

const toms = seq(notesWhere((n) => [41, 43, 45, 47, 48, 50].includes(n.pitch)))
toms.trig.kick(hz(90), 2, 0.35, 0.1).mul(toms.vel).gain(param("tom_level", 0.5, 0, 1.5)).out()
