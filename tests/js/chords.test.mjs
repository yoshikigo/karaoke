import { test } from "node:test";
import assert from "node:assert/strict";
import { INTERVALS, TUNING, fingering, chordName, parseChord, suggestCapo, attachChords, useFlats, keyName } from "../../app/static/js/chords.js";

test("every fingering plays the right notes", () => {
  let n = 0;
  for (const q of Object.keys(INTERVALS)) for (let r = 0; r < 12; r++) {
    const fg = fingering(r, q);
    if (!fg) continue;
    const pcs = new Set(fg.frets.map((f, i) => (f === null ? null : (TUNING[i] + f) % 12)).filter((x) => x !== null));
    const want = new Set(INTERVALS[q].map((i) => (r + i) % 12));
    for (const p of pcs) assert.ok(want.has(p), `${r}:${q} plays a wrong note ${p} (${fg.frets})`);
    assert.ok(pcs.has(r), `${r}:${q} has no root`);
    const third = INTERVALS[q].find((i) => i >= 3 && i <= 5) ?? INTERVALS[q][1];
    assert.ok(pcs.has((r + third) % 12), `${r}:${q} lacks its 3rd/sus`);
    assert.ok(fg.frets.every((f) => f === null || (f >= 0 && f <= 15)), `${r}:${q} ${fg.frets}`);
    assert.ok(Math.max(...fg.frets.filter((f) => f)) - Math.min(...fg.frets.filter((f) => f)) <= 4, `${r}:${q} stretch`);
    const low = fg.frets.findIndex((f) => f !== null);
    assert.equal((TUNING[low] + fg.frets[low]) % 12, r, `${r}:${q} lowest note should be the root`);
    n++;
  }
  // all triads, 7ths, maj7, m7, sus4 exist for every root
  for (const q of ["", "m", "7", "m7", "maj7", "sus4", "dim", "aug"]) for (let r = 0; r < 12; r++) assert.ok(fingering(r, q), `${r}:${q}`);
  assert.ok(n > 150);
});

test("names, flats, simplify, parse round-trip", () => {
  assert.equal(chordName({ r: 10, q: "m7" }, 0, { flats: true }), "Bbm7");
  assert.equal(chordName({ r: 10, q: "m7" }, 2), "Cm7");
  assert.equal(chordName({ r: 7, q: "maj7", b: 11 }, 0, { simple: true }), "G");
  assert.equal(chordName({ r: 7, q: "", b: 11 }), "G/B");
  assert.equal(chordName({ r: null, q: "" }), "N.C.");
  assert.equal(keyName({ root: 3, mode: "maj" }), "Eb");
  assert.equal(keyName({ root: 1, mode: "min" }), "C#m");
  assert.ok(useFlats({ root: 5, mode: "maj" }) && !useFlats({ root: 7, mode: "maj" }));
  for (const s of ["C", "Am7", "F#m", "Bbmaj7", "G/B", "Esus4", "Bdim", "Caug", "Dm6", "Ammaj7", "C9"]) {
    const c = parseChord(s);
    assert.ok(c, s);
    const flats = s.includes("b") && s[1] === "b";
    assert.equal(chordName(c, 0, { flats }).replace("m(maj7)", "mmaj7"), s);
  }
  assert.deepEqual(parseChord("bb-"), { r: 10, q: "m" });
  assert.deepEqual(parseChord("NC"), { r: null, q: "" });
  assert.equal(parseChord("H7"), null);
  assert.equal(parseChord("Cxyz"), null);
});

test("capo suggestion prefers open shapes", () => {
  // Bb Gm Eb F (Bb major) → capo 3 = G Em C D
  const ch = [[10, ""], [7, "m"], [3, ""], [5, ""]].map(([r, q], i) => ({ t: i * 2, r, q }));
  assert.equal(suggestCapo(ch, 0, 8), 3);
  assert.equal(suggestCapo(ch, -3, 8), 0);     // transposed to G already
  const g = [[7, ""], [4, "m"], [0, ""], [2, ""]].map(([r, q], i) => ({ t: i * 2, r, q }));
  assert.equal(suggestCapo(g, 0, 8), 0);
});

test("attach chords to words, carry and interludes", () => {
  const w = (s, e, t) => ({ s, e, t });
  const lines = [
    { start: 10, end: 14, text: "一二三四", words: [w(10, 11, "一"), w(11, 12, "二"), w(12, 13, "三"), w(13, 14, "四")] },
    { start: 14, end: 18, text: "五六七八", words: [w(14, 15, "五"), w(15, 16, "六"), w(16, 17, "七"), w(17, 18, "八")] },
    { start: 30, end: 32, text: "九十", words: [w(30, 31, "九"), w(31, 32, "十")] },
  ];
  const ch = [{ t: 0, r: null, q: "" }, { t: 2, r: 0, q: "" }, { t: 6, r: 7, q: "" }, { t: 9.9, r: 9, q: "m" },
    { t: 12.05, r: 5, q: "" }, { t: 20, r: 7, q: "" }, { t: 24, r: 0, q: "" }, { t: 26, r: 0, q: "" }];
  const off = 0;
  const a = attachChords(lines, ch, off);
  assert.deepEqual(a.gaps[0].map((x) => x.c.r), [0, 7]);           // intro
  assert.deepEqual(a.lines[0].map((x) => [x.w, x.c.r]), [[0, 9], [2, 5]]);
  assert.deepEqual(a.lines[1].map((x) => [x.w, x.c.r, !!x.carry]), [[0, 5, true]]);
  assert.deepEqual(a.gaps[2].map((x) => x.c.r), [7, 0]);           // interlude, repeat dropped
  assert.deepEqual(a.lines[2].map((x) => [x.w, x.c.r, !!x.carry]), [[0, 0, true]]);
  // lyric offset shifts the whole thing
  const b = attachChords(lines, ch.map((c) => ({ ...c, t: c.t - 1 })), 1);
  assert.deepEqual(b.lines[0].map((x) => [x.w, x.c.r]), [[0, 9], [2, 5]]);
});

import { compressRepeats } from "../../app/static/js/chords.js";
test("repeats collapse", () => {
  const r = compressRepeats([..."abcdabcdabcde"]);
  assert.deepEqual(r.map((g) => [g.items.join(""), g.times]), [["abcd", 3], ["e", 1]]);
  assert.deepEqual(compressRepeats([..."aab"]).map((g) => [g.items.join(""), g.times]), [["a", 2], ["b", 1]]);
  assert.deepEqual(compressRepeats([]), []);
});

import { sheetText, chordPro, textWidth } from "../../app/static/js/chords.js";
test("text and ChordPro export", () => {
  const w = (s, e, t) => ({ s, e, t });
  const lines = [
    { start: 10, end: 14, text: "春天的花", words: [w(10, 11, "春"), w(11, 12, "天"), w(12, 13, "的"), w(13, 14, "花")] },
    { start: 14, end: 18, text: "Walking home", words: [w(14, 16, "Walking"), w(16, 18, "home")] },
  ];
  const ch = [{ t: 2, r: 7, q: "" }, { t: 4, r: 4, q: "m" }, { t: 6, r: 7, q: "" }, { t: 8, r: 4, q: "m" },
    { t: 10, r: 7, q: "" }, { t: 12, r: 0, q: "maj7" }, { t: 12.4, r: 2, q: "" }, { t: 16, r: 4, q: "m" }];
  const at = attachChords(lines, ch, 0);
  const fmt = (c) => chordName(c);
  const txt = sheetText(lines, at, fmt, ["T"]).split("\n");
  assert.equal(txt[2], "[前奏] | G Em | x2");
  // chord row: G over 春 (col 0), Cmaj7 over 的 (col 4) — D (same word) right after it
  assert.equal(txt[4], "G   Cmaj7 D");
  assert.equal(txt[5], "春天的花");
  assert.equal(txt[7].indexOf("Em"), "Walking ".length);
  assert.equal(txt[8], "Walking home");
  assert.equal(textWidth("春a"), 3);
  const cho = chordPro(lines, at, fmt, { title: "測試", capo: 3, key: "G" }).split("\n");
  assert.deepEqual(cho.slice(0, 3), ["{title: 測試}", "{key: G}", "{capo: 3}"]);
  assert.ok(cho.includes("[G] [Em] x2"));
  assert.ok(cho.includes("[G]春天[Cmaj7][D]的花"));
  assert.ok(cho.includes("[D]Walking [Em]home"));
});
