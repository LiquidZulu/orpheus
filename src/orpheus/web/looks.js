/* One setting as a small picture of what it does, over a knob. The picture turns
 * like one too: press and drag any way. Each look is `draw(g, w, h, value, item)`. */
"use strict";

/* A line through f(0..1), both ways 0..1 with 0 at the bottom. */
function plot(g, w, h, f, { from = 0, points = 80, inset = 8 } = {}) {
  g.beginPath();
  for (let i = 0; i <= points; i++) {
    g.lineTo(inset + i / points * (w - 2 * inset), h - inset - f(from + i / points * (1 - from)) * (h - 2 * inset));
  }
  g.lineWidth = 2;
  g.lineJoin = "round";
  g.stroke();
}

/* In against out, -1..1, over the straight line it would be without. */
function transfer(g, w, h, f) {
  const tint = g.strokeStyle;
  g.strokeStyle = "#ffffff22";
  plot(g, w, h, (t) => t);
  g.strokeStyle = tint;
  plot(g, w, h, (t) => clamp(f(2 * t - 1) / 2 + 0.5, 0, 1));
}

const looks = {
  // as fx.rs: how loud against how loud, -50..0 dB, bent above -25
  compress(g, w, h, v) {
    const tint = g.strokeStyle;
    g.strokeStyle = "#ffffff22";
    plot(g, w, h, (t) => t);
    g.strokeStyle = tint;
    plot(g, w, h, (t) => t - 8 * v / 50 * 2.2 * Math.max(0, t - 0.5) / 0.5);
  },
  saturation: (g, w, h, v) => transfer(g, w, h, (x) =>
    (v ? Math.tanh(x * (1 + 4 * v)) / Math.tanh(1 + 4 * v) : x)),
  drive: (g, w, h, v) => transfer(g, w, h, (x) => {
    if (!v) return x;
    const push = 0.9 * 40 ** v;
    return Math.tanh(x * push) / Math.tanh(push);
  }),
  // auxlang's shape()
  harshness: (g, w, h, v) => transfer(g, w, h, (x) =>
    x * (1 - v) + v * Math.tanh(x * (1 + 24 * v)) / Math.tanh(1 + 24 * v)),

  // the tail, over three seconds; as long as fx.rs makes it
  reverb(g, w, h, v, item) {
    const [amount, room, more] = item.room;
    const a = -1 / Math.log(0.7);
    const b = 100 / (Math.log(0.02) * a + 1);
    const feedback = 1 - Math.exp((v * amount - b) / (a * b));
    const again = 1617 / 44100 * ((room + v * more) / 100 * 0.9 + 0.1);
    const seconds = v ? again * Math.log(0.001) / Math.log(feedback) : 0;
    g.fillStyle = g.strokeStyle;
    const bars = Math.floor((w - 16) / 4);
    for (let i = 0; i < bars; i++) {
      const t = i / bars * 3;
      const level = i ? (seconds && Math.exp(-6.9 * t / seconds) * (0.55 + 0.45 * Math.abs(Math.sin(i * 12.9)))) : 1;
      const tall = Math.max(1, level * (h - 16));
      g.globalAlpha = i ? 0.8 : 1;
      g.fillRect(8 + i * 4, h - 8 - tall, 2.5, tall);
    }
    g.globalAlpha = 1;
  },
  // the level over two beats
  pump(g, w, h, v) {
    const beat = 60 / (desk.bpm || 90);
    plot(g, w, h, (t) => 0.95 * (1 - 0.75 * v * Math.exp(-((t * 2) % 1) * beat / 0.09)), { points: 160 });
    if (!player.sounding) return;
    g.fillStyle = "#e8a33d";
    g.fillRect(8 + (player.position / beat % 2) / 2 * (w - 16), 6, 1.5, h - 12);
  },
  wobble: (g, w, h, v) => plot(g, w, h, (t) => 0.5 + v * (0.34 * Math.sin(t * 9) + 0.1 * Math.sin(t * 90)),
    { points: 160 }),
  grain(g, w, h, v) {
    g.fillStyle = g.strokeStyle;
    for (let i = 0; i < 500 * v / 0.8; i++) {
      g.fillRect((i * 7919 % 997) / 997 * w, (i * 6101 % 991) / 991 * h, 1.5, 1.5);
    }
  },

  // a bar of eighths: how late the off-beats are
  swing(g, w, h, v) {
    for (let i = 0; i < 4; i++) {
      const x = (at) => 12 + (i + at) / 4 * (w - 16);
      g.fillStyle = "#ffffff22";
      g.fillRect(x(0.5) - 0.5, h / 2 - 12, 1, 24);
      g.fillStyle = "#dde3ec";
      g.beginPath(); g.arc(x(0), h / 2, 5, 0, 7); g.fill();
      g.fillStyle = g.strokeStyle;
      g.beginPath(); g.arc(x(v), h / 2, 4, 0, 7); g.fill();
    }
  },
  chords(g, w, h, v) {
    const n = 8 / v;
    for (let i = 0; i < n; i++) {
      g.fillStyle = `hsl(${168 + i * 37 % 150} 36% 50%)`;
      g.fillRect(8 + i / n * (w - 16), 14 + (i * 5 % 3) * 5, (w - 16) / n - 2, h - 38);
    }
  },
  // timing against the grid
  humanize(g, w, h, v, item) {
    for (let i = 0; i < 6; i++) {
      const x = 14 + i * (w - 28) / 5;
      g.fillStyle = "#ffffff22";
      g.fillRect(x - 0.5, 6, 1, h - 12);
      g.fillStyle = g.strokeStyle;
      const off = Math.sin(i * 2.4 + 1) * v / item.max;
      g.globalAlpha = 1 - 0.5 * v / item.max * Math.abs(Math.cos(i * 3.1));
      g.beginPath(); g.arc(x + off * 11, h / 2 + Math.sin(i * 1.7) * 10, 4, 0, 7); g.fill();
      g.globalAlpha = 1;
    }
  },
  density(g, w, h, v) {
    const order = [0, 8, 4, 12, 2, 10, 6, 14, 1, 9, 5, 13, 3, 11, 7, 15];
    order.forEach((slot, i) => {
      g.fillStyle = i < Math.round(v * 16) ? g.strokeStyle : "#ffffff14";
      g.fillRect(8 + slot * (w - 16) / 16, h / 2 - 5 - 10 * Math.sin(slot * 1.3), (w - 16) / 16 - 2, 7);
    });
  },
  rest(g, w, h, v) {
    [3, 1, 5, 7, 2, 6, 4, 0].forEach((slot, i) => {
      g.fillStyle = i >= Math.round(v * 8) ? g.strokeStyle : "#ffffff14";
      g.fillRect(8 + slot * (w - 16) / 8, h / 2 - 9, (w - 16) / 8 - 3, 18);
    });
  },
  motif(g, w, h, v) {
    for (let bar = 0; bar < 4; bar++) {
      for (let k = 0; k < 4; k++) {
        const at = (bar % v) * 4 + k;
        g.fillStyle = bar < v ? g.strokeStyle : `${g.strokeStyle}55`;
        g.fillRect(8 + (bar * 4 + k) * (w - 16) / 16, h / 2 - 4 + 14 * Math.sin(at * 1.9), (w - 16) / 16 - 2, 6);
      }
    }
  },
  // eight bars, and what happens at the end of them
  fills(g, w, h, v) {
    for (let i = 0; i < 32; i++) {
      const last = i >= 28;
      const tall = last ? 8 + (h - 24) * v * (i - 26) / 5 : i % 4 ? 5 : 11;
      g.fillStyle = last ? g.strokeStyle : "#ffffff26";
      g.fillRect(8 + i * (w - 16) / 32, h - 9 - tall, (w - 16) / 32 - 1.5, tall);
    }
  },
};

/* The control for a setting with a look. */
function lookControl(item) {
  const { get, set, reset } = setting(item.path);
  const canvas = picture("look", item.label, (g, w, h) => {
    const part = partOf(item.path);
    g.strokeStyle = store.changed(item.path) ? "#e8a33d" : part && part !== "texture"
      ? hex(part) : "#5fb3a1";
    looks[item.look](g, w, h, get(), item);
  });
  turnable(canvas, item, { get, set, });
  canvas.addEventListener("dblclick", reset);
  const turn = knob(item, { get, set, reset });
  const val = numberBox(item, { get, set });
  return {
    className: "turn wide", input: turn.node,
    nodes: [canvas, el("div", { className: "under" }, turn.node, val)],
    show(value, base) {
      turn.show(value, base);
      val.show();
    },
  };
}

/* A part's colour as #rrggbb, which can take an alpha behind it. */
function hex(part) {
  const [h, s, l] = [HUES[part], 0.6, 0.62];
  const f = (n) => {
    const k = (n + h / 30) % 12;
    const c = l - s * Math.min(l, 1 - l) * Math.max(-1, Math.min(k - 3, 9 - k, 1));
    return Math.round(255 * c).toString(16).padStart(2, "0");
  };
  return `#${f(0)}${f(8)}${f(4)}`;
}
