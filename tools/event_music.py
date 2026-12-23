#!/usr/bin/env python3
"""The music of Showtime's two films: "Last train", original, composed here.

    python3 tools/event_music.py [--sf2 FILE] [--out DIR] [--wav DIR]

Writes intro.opus and theatre.opus (default: assets/events/showtime). Needs
numpy, scipy, ffmpeg, fluidsynth and the FluidR3 GM sound font (MIT licence).
FluidSynth plays each instrument alone and dry; they are balanced here and put
in one small room.

A slow swing in A minor, 75 bpm, on the old scale A B C E F. The bars follow
the films. intro: the stage lights on bar 2 (3.25 s) and the last chord comes
with the page (6.45 s). theatre: the record leaves its sleeve on the clarinet's
run, faces us at 2.85 s and lands on the last chord (5.25 s). Both chords ring
on over the page."""
import argparse
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, fftconvolve, sosfilt

SR, BPM, TICKS = 48000, 75, 960
SF2 = '/usr/share/soundfonts/FluidR3_GM.sf2'
OUT = Path(__file__).resolve().parent.parent / 'assets' / 'events' / 'showtime'
LOUDNESS = -18                          # LUFS
NOTES = {n: i for i, n in enumerate('C Db D Eb E F Gb G Ab A Bb B'.split())}

# (program, pan -1..1, share sent to the room, level dB, lowpass Hz)
PLAYERS = {'clarinet': (71, -.08, .36, -2, 1300), 'piano': (0, -.28, .22, 2, 9000),
           'vibes': (11, .22, .30, 3, 9000), 'bass': (32, 0, .06, -5, 3500),
           'ride': (32, .36, .24, 6, 3200), 'hat': (32, -.36, .16, 0, 4000),
           'tap': (40, -.12, .22, 1, 6000), 'kick': (32, 0, .06, -10, 2500)}
DRUMS = {'ride': 51, 'hat': 44, 'tap': 38, 'kick': 36}      # programs are kits: 32 jazz, 40 brush

# A score: (player, beat, note or notes, beats held, velocity 0..1[, roll in seconds])
INTRO = [
    # bar 1, Am9: the ticket, and its stub torn off
    ('bass', 0, 'A2', .97, .72), ('bass', 1, 'E2', .97, .60), ('bass', 2, 'C2', .97, .62), ('bass', 3, 'Db2', .97, .64),
    ('piano', .02, 'G3 B3 C4 E4', 1.5, .44, .014), ('piano', 2.66, 'G3 B3 C4 E4', .9, .36, .010),
    ('clarinet', 1, 'E4', .66, .74), ('clarinet', 1.66, 'A4', .34, .66), ('clarinet', 2, 'B4', .66, .74),
    ('clarinet', 2.66, 'C5', .34, .66), ('clarinet', 3, 'E5', .97, .76),
    ('hat', 1, None, .1, .5), ('hat', 3, None, .1, .55), ('tap', 3, None, .2, .34),
    # bar 2, Dm9, Bm7b5, E7b9: the stage lights, the title comes
    ('bass', 4, 'D2', 1.9, .76), ('bass', 6, 'B1', .97, .66), ('bass', 7, 'E2', .97, .68),
    ('piano', 4, 'F3 A3 C4 E4', 1.5, .50, .014), ('piano', 6, 'F3 A3 D4', .9, .42, .010),
    ('piano', 7, 'Ab3 D4 F4', .9, .42, .010),
    ('clarinet', 4, 'F5', 1.3, .78), ('clarinet', 5.33, 'E5', .33, .66), ('clarinet', 5.66, 'D5', .34, .64),
    ('clarinet', 6, 'D5', .66, .72), ('clarinet', 6.66, 'C5', .34, .64), ('clarinet', 7, 'B4', .66, .72),
    ('clarinet', 7.66, 'Ab4', .34, .62),
    ('kick', 4, None, .1, .34), ('kick', 6, None, .1, .28), ('ride', 4, None, .6, .52), ('ride', 5, None, .6, .40),
    ('ride', 5.66, None, .3, .30), ('ride', 6, None, .6, .48), ('ride', 7, None, .6, .40), ('ride', 7.66, None, .3, .30),
    ('hat', 5, None, .1, .55), ('hat', 7, None, .1, .55), ('tap', 5, None, .2, .34), ('tap', 7, None, .2, .36),
    # the page: Am 6/9
    ('kick', 8, None, .1, .30), ('ride', 8, None, 1, .45), ('bass', 8, 'A1', 3.4, .76),
    ('piano', 8, 'A2 E3 C4 Gb4 B4', 3.8, .48, .05), ('clarinet', 8, 'A4', 2.9, .70),
    ('vibes', 9, 'E5', 2.8, .46), ('vibes', 9.5, 'B5', 2.6, .46), ('vibes', 10, 'E6', 2.4, .46)]
THEATRE = [
    # the light finds the sleeve: Dm9; the record leaves it on the run up
    ('bass', 0, 'D2', 1.9, .74), ('bass', 2, 'C2', .97, .62), ('piano', .02, 'F3 A3 C4 E4', 1.8, .44, .03),
    ('vibes', .66, 'E5', 1.2, .40), ('hat', 1, None, .1, .5), ('tap', 2, None, .2, .30),
    ('clarinet', 1.33, 'A4', .33, .62), ('clarinet', 1.66, 'C5', .34, .66), ('clarinet', 2, 'D5', .66, .72),
    ('clarinet', 2.66, 'F5', .34, .68),
    # it faces us: Fmaj9; it goes to its place: E7b9
    ('bass', 3, 'F2', 1.9, .76), ('bass', 5, 'E2', .97, .68), ('piano', 3, 'E3 A3 C4 G4', 1.7, .50, .014),
    ('piano', 5, 'Ab3 D4 F4', .9, .42, .010), ('clarinet', 3, 'A5', 1.3, .78), ('clarinet', 4.33, 'G5', .33, .66),
    ('clarinet', 4.66, 'E5', .34, .64), ('clarinet', 5, 'F5', .66, .70), ('clarinet', 5.66, 'D5', .34, .62),
    ('kick', 3, None, .1, .30), ('ride', 3, None, .6, .48), ('ride', 4, None, .6, .38), ('ride', 4.66, None, .3, .28),
    ('ride', 5, None, .6, .44), ('ride', 5.66, None, .3, .28), ('hat', 4, None, .1, .5), ('tap', 5, None, .2, .32),
    # the page: Am 6/9
    ('kick', 6, None, .1, .28), ('ride', 6, None, 1, .42), ('bass', 6, 'A1', 3.4, .74),
    ('piano', 6, 'A2 E3 Gb3 B3 E4', 3.8, .46, .05), ('clarinet', 6, 'C5', 2.7, .68),
    ('vibes', 7, 'E5', 2.8, .42), ('vibes', 7.5, 'B5', 2.6, .42), ('vibes', 8, 'E6', 2.4, .42)]
CUES = {'intro': (INTRO, .05, 11.0), 'theatre': (THEATRE, .45, 9.8)}      # score, beat 0 at, seconds


def band(x, kind, f, order=2):
    return sosfilt(butter(order, f, kind, fs=SR, output='sos'), x)


def varlen(n):
    out = [n & 127]
    while n := n >> 7:
        out.insert(0, n & 127 | 128)
    return bytes(out)


def midi(who, notes) -> bytes:
    """One player's MIDI file. notes: (beat, note number, beats, velocity)."""
    ch = 9 if who in DRUMS else 0
    ev = [(0, 0, bytes([0xc0 | ch, PLAYERS[who][0]]))]
    for beat, note, length, vel in notes:
        a, b = round(beat * TICKS), round((beat + length) * TICKS)
        ev += [(a, 2, bytes([0x90 | ch, note, vel])), (max(a + 20, b), 1, bytes([0x80 | ch, note, 0]))]
        for k in range(9 if who == 'clarinet' else 0):      # a breath: swell, then vibrato in a long note
            p, at = k / 8, round((beat + length * k / 8) * TICKS)
            ev.append((at, 0, bytes([0xb0, 11, int(92 + 30 * np.sin(np.pi * min(1, p * 1.15) ** .8))])))
            ev.append((at, 0, bytes([0xb0, 1, int(34 * max(0, p - .35) / .65) if length > .9 else 0])))
    data, now = b'\x00\xff\x51\x03' + round(6e7 / BPM).to_bytes(3, 'big'), 0
    for at, _, msg in sorted(ev, key=lambda e: e[:2]):
        data += varlen(at - now) + msg
        now = at
    data += varlen(TICKS * 6) + b'\xff\x2f\x00'
    return (b'MThd\x00\x00\x00\x06\x00\x00\x00\x01' + TICKS.to_bytes(2, 'big')
            + b'MTrk' + len(data).to_bytes(4, 'big') + data)


def play(who, notes, n, sf2):
    with tempfile.TemporaryDirectory() as d:
        mid, wav = Path(d, 's.mid'), Path(d, 's.wav')
        mid.write_bytes(midi(who, notes))
        subprocess.run(['fluidsynth', '-ni', '-q', '-R', '0', '-C', '0', '-g', '.35', '-r', str(SR), '-T', 'wav',
                        '-O', 's24', '-F', str(wav), sf2, str(mid)], check=True, capture_output=True)
        x = wavfile.read(wav)[1].astype(float).mean(1) / 2 ** 31
    return np.pad(x, (0, max(0, n - len(x))))[:n]


def room():
    """A small club for each ear: a few early reflections, then 1.3 s that loses its top first."""
    t = np.arange(int(1.9 * SR)) / SR
    for side in (0, 1):
        r = np.random.default_rng(7 + side)
        x = sum(band(r.normal(size=len(t)), 'bandpass', f) * np.exp(-6.9 * t / rt)
                for f, rt in (([120, 500], 1.4), ([500, 2200], 1.25), ([2200, 7000], .75)))
        x *= np.clip((t - .012) / .02, 0, 1)
        for ms, g in ((11, 9), (17, 7), (23, 6), (31, 4)):
            x[int((ms + side * 1.7) * SR / 1000)] += g
        yield x / np.sqrt((x ** 2).sum())


def render(score, zero, seconds, sf2):
    r, parts, n = np.random.default_rng(3), {}, int(seconds * SR)
    for who, beat, what, length, vel, *roll in score:
        for i, name in enumerate(what.split() if what else [None]):
            at = max(0, (zero + i * (roll[0] if roll else 0) + r.normal(0, .005)) * BPM / 60 + beat)
            note = DRUMS[who] if who in DRUMS else 12 * (int(name[-1]) + 1) + NOTES[name[:-1]]
            parts.setdefault(who, []).append((at, note, length, int(np.clip(24 + 88 * vel * r.uniform(.94, 1.05), 1, 120))))
    dry, wet = np.zeros((2, n)), np.zeros(n)
    for who, notes in parts.items():
        _, pan, send, level, top = PLAYERS[who]
        x = band(play(who, notes, n, sf2), 'lowpass', top, 1) * 10 ** (level / 20)
        ang = (pan + 1) * np.pi / 4
        dry += np.stack([x * np.cos(ang), x * np.sin(ang)])
        wet += x * send
    mix = np.stack([band(d + .8 * fftconvolve(wet, h)[:n], 'highpass', 34) for d, h in zip(dry, room())])
    fade = int(2.2 * SR)
    mix[:, -fade:] *= np.cos(np.linspace(0, np.pi / 2, fade)) ** 2
    return mix / np.abs(mix).max() * .8


def loudness(path) -> float:
    err = subprocess.run(['ffmpeg', '-hide_banner', '-nostats', '-i', str(path), '-af', 'ebur128', '-f', 'null', '-'],
                         capture_output=True, text=True).stderr
    return float([ln for ln in err.splitlines() if ln.strip().startswith('I:')][-1].split()[1])


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('--sf2', default=SF2)
    ap.add_argument('--out', type=Path, default=OUT)
    ap.add_argument('--wav', type=Path, help="keep the WAVs here too")
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as d:
        keep = a.wav or Path(d)
        keep.mkdir(parents=True, exist_ok=True)
        for name, (score, zero, seconds) in CUES.items():
            wav = keep / f'{name}.wav'
            with wave.open(str(wav), 'wb') as w:
                w.setnchannels(2), w.setsampwidth(2), w.setframerate(SR)
                w.writeframes((render(score, zero, seconds, a.sf2).T * 32767).astype('<i2').tobytes())
            out = a.out / f'{name}.opus'
            subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-i', str(wav), '-af', f'volume={LOUDNESS - loudness(wav):.2f}dB',
                            '-c:a', 'libopus', '-b:a', '112k', '-map_metadata', '-1', str(out)], check=True)
            print(f"{out.name}: {out.stat().st_size // 1024} kB, {loudness(out)} LUFS")


if __name__ == '__main__':
    main()
