// Synthesized drum kit mapped from GM percussion keys.
// Drum voices carry their own envelopes; trig retriggers them.
tempo(job.bpm)

const kicks = seq(notesWhere((n) => n.pitch === 36 || n.pitch === 35))
kicks.trig.kick().mul(kicks.vel).gain(0.95).out()

const snares = seq(notesWhere((n) => n.pitch === 38 || n.pitch === 40 || n.pitch === 39))
snares.trig.snare().mul(snares.vel).gain(0.65).out()

const hatsClosed = seq(notesWhere((n) => n.pitch === 42 || n.pitch === 44))
hatsClosed.trig.hihat(0.05).mul(hatsClosed.vel).gain(0.4).out()

const hatsOpen = seq(notesWhere((n) => n.pitch === 46))
hatsOpen.trig.hihat(0.3).mul(hatsOpen.vel).gain(0.35).out()

const perc = seq(notesWhere((n) => [37, 54, 69, 70, 75, 76, 77].includes(n.pitch)))
perc.trig.hihat(0.03, 9000).mul(perc.vel).gain(0.3).out()
