// Cinematic electronic kit: long low kick, big snare (orpheus adds the
// room via the part's reverb send), tight hats. GM percussion keys in.
tempo(job.bpm)

const kicks = seq(notesWhere((n) => n.pitch === 36 || n.pitch === 35))
kicks.trig.kick(hz(44), 5, 0.6, 0.25).mul(kicks.vel).gain(1.0).out()

const snares = seq(notesWhere((n) => [37, 38, 39, 40].includes(n.pitch)))
snares.trig.snare(hz(180), 0.6, 0.32, 0.7).mul(snares.vel).gain(0.6).out()

const hatsClosed = seq(notesWhere((n) => n.pitch === 42 || n.pitch === 44))
hatsClosed.trig.hihat(0.05, 0.3).mul(hatsClosed.vel).gain(1.4).out()

const hatsOpen = seq(notesWhere((n) => n.pitch === 46))
hatsOpen.trig.hihat(0.3, 0.25).mul(hatsOpen.vel).gain(1.0).out()

const perc = seq(notesWhere((n) => [54, 69, 70, 75, 76, 77, 81].includes(n.pitch)))
perc.trig.hihat(0.03, 0.35).mul(perc.vel).gain(0.8).out()

const toms = seq(notesWhere((n) => [41, 43, 45, 47, 48, 50].includes(n.pitch)))
toms.trig.kick(hz(90), 2, 0.35, 0.1).mul(toms.vel).gain(0.5).out()
