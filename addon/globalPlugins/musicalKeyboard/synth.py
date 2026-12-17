# -*- coding: utf-8 -*-
"""Musical Keyboard: every sound comes from a real instrument.

Each instrument is played from a handful of notes recorded from the real
thing, taken from the Fluid R3 General MIDI soundfont (see LICENCE.txt). A
note that was not recorded is made by playing the nearest recorded note a
little faster or a little slower, which keeps every key in tune. Blown, bowed
and reed instruments carry the loop the soundfont gives them, so a note holds
for as long as the key is held; struck and plucked instruments ring their own
length and die away.

Nothing about a note depends on a file being present at the right moment: the
samples are read once, when the note is first prepared, and every note is
prepared in full before it is played.

If a sample cannot be read at all, that instrument falls back to the synthesis
it used to be built from, so the keyboard still makes a sound. The synthesis
is kept for exactly that reason and is not used when the samples are there.

Written for the NVDA screen reader. Author: Pawan Kumar.
"""

# ---------------------------------------------------------------------------
# Instruments
# ---------------------------------------------------------------------------
# The fallback sound: the same instruments built from a physical model.
#
# This is what the add-on used before it played real samples, kept so that an
# instrument whose sample cannot be read still makes a sound. Each instrument is built from a small physical
# model rather than a stack of sine waves:
#
# * piano and guitar are plucked and struck strings made from a delay line with a
#   damping filter in the loop, which is what makes a real string lose its
#   brightness as it rings; the piano also has a stiffness filter that pushes its
#   partials off exact whole multiples, and a two stage decay so the note blooms
#   and then settles;
# * the sitar uses the same string with a soft saturation in the loop, which is
#   the buzzing jawari bridge, and two lightly coupled sympathetic strings;
# * flute and violin are a table oscillator with breath or bow noise, shaped by
#   resonances, with vibrato that arrives after the note has started;
# * the organ is drawbar harmonics that simply hold;
# * the electric and bass guitars are the same string heard through a magnetic
#   pickup, which cannot hear the harmonics that sit at its own place on the
#   string, and the bass leans on its fundamental with a short wooden thump;
# * the harp and the veena are plucked strings with a warm body under them, the
#   veena with the same curved bridge buzz as the sitar but far gentler;
# * the santoor is several light strings struck at once, so the note shimmers
#   with the tiny differences between them, and the marimba is a wooden bar,
#   whose partials sit near four and ten times the note instead of on whole
#   multiples;
# * the saxophone, trumpet, harmonium and bansuri are table oscillators shaped by
#   the resonances of the body they are blown through, with breath on top; the
#   harmonium has two reeds a breath apart, which is the slow beat in its note;
# * the cello is a bowed string with a wooden body under it, darker and slower to
#   speak than the violin.
#
# Held instruments carry a loop point, so a note keeps sounding for as long as
# the key is held. Notes also carry the time their own damper needs, which the
# mixer uses when the key is let go.
#
# There is no short or reduced version of a note. `render_note` makes a note in
# full, whether the background thread makes it ahead of time or a key press has
# to have it at once.
#
# Written for the NVDA screen reader. Author: Pawan Kumar.


import array
import collections
import math
import os
import sys
import threading
import time
import wave

RATE = 44100
TABLE = 4096

#: Where the recorded notes live inside the add-on.
SAMPLE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "samples")

try:
    from samplemap import SAMPLE_MAP
except Exception:
    try:
        from .samplemap import SAMPLE_MAP
    except Exception:
        SAMPLE_MAP = {}

try:
    from logHandler import log as _log
except Exception:
    import logging as _logging

    _log = _logging.getLogger("musicalKeyboard")


def _problem(message):
    """One line in the NVDA log, and never an exception of its own."""
    try:
        _log.error("musicalKeyboard: %s" % (message,))
    except Exception:
        pass


_sampleLock = threading.Lock()
#: File name to the recorded note, or to None when it could not be read.
_sampleFiles = {}
#: The rate each recording was saved at. The recordings are kept at 32 kHz to
#: keep the add-on small; a note is stepped through the file at the rate its
#: pitch and that sampling rate together ask for.
_sampleRates = {}


def _sampleFrames(name):
    """One recorded note, read once and kept as 16 bit samples.

    A file that cannot be read is remembered as a failure and reported once,
    so a damaged or missing sample can never raise on the key path: the caller
    sees None and plays the built-in voice for that instrument instead.
    """
    with _sampleLock:
        if name in _sampleFiles:
            return _sampleFiles[name]
    path = os.path.join(SAMPLE_DIR, name)
    data = None
    rate = RATE
    try:
        handle = wave.open(path, "rb")
        try:
            frames = handle.readframes(handle.getnframes())
            channels = handle.getnchannels()
            width = handle.getsampwidth()
            rate = handle.getframerate() or RATE
        finally:
            handle.close()
        if width != 2:
            raise ValueError("it is not 16 bit (sample width %r)" % (width,))
        if not frames:
            raise ValueError("it holds no sound")
        data = array.array("h")
        data.frombytes(frames)
        if channels > 1:
            data = array.array("h", data[0::channels])
    except Exception as error:
        data = None
        _problem(
            "sample %s could not be read (%s: %s)"
            % (path, type(error).__name__, error)
        )
    with _sampleLock:
        _sampleFiles[name] = data
        if data is not None:
            _sampleRates[name] = rate
    return data


def _sampleRate(name):
    """The rate a recording was saved at, so it is played at its real pitch."""
    with _sampleLock:
        return _sampleRates.get(name, RATE)


def release_samples(keep=()):
    """Forget every recorded note except the ones named, to keep memory small."""
    keep = set(keep)
    with _sampleLock:
        for name in list(_sampleFiles):
            if name not in keep:
                del _sampleFiles[name]


def load_instrument(instrumentId):
    """Read one instrument's recorded notes now.

    Only the instrument being played is kept in memory. Anything that cannot
    be read is named in the log and the note falls back to the built-in voice
    for that instrument. Returns the file names that failed.
    """
    instrument = BY_ID.get(instrumentId)
    if instrument is None:
        _problem("there is no instrument called %r" % (instrumentId,))
        return []
    samples = instrument.get("samples") or []
    if not samples:
        _problem(
            "%s has no recorded notes, so it is played by the built-in voice"
            % (instrument.get("name", instrumentId),)
        )
        return []
    release_samples([item["file"] for item in samples])
    failed = []
    for item in samples:
        if _sampleFrames(item["file"]) is None:
            failed.append(item["file"])
    if len(failed) == len(samples):
        _problem(
            "none of the recordings for %s could be read, so it is played by "
            "the built-in voice" % (instrument.get("name", instrumentId),)
        )
    return failed


def _resample(data, ratio):
    """Read `data` at `ratio` frames per output frame, between the samples.

    A ratio below one reads more slowly, which plays the note lower; a ratio
    above one reads faster, which plays it higher.
    """
    total = len(data)
    if total < 2 or ratio <= 0:
        return []
    count = int(total / ratio)
    if count < 2:
        return []
    out = [0.0] * count
    last = total - 1
    position = 0.0
    for index in range(count):
        base = int(position)
        if base >= last:
            out[index] = data[last] / 32768.0
            position += ratio
            continue
        fraction = position - base
        first = data[base]
        out[index] = (first + (data[base + 1] - first) * fraction) / 32768.0
        position += ratio
    return out


def _renderSampled(instrument, note):
    """One note, played from the nearest recorded note of its instrument.

    If the nearest recording cannot be read, the next nearest is tried, so one
    damaged file costs that instrument a little brightness rather than its
    whole sound.
    """
    samples = instrument.get("samples")
    if not samples:
        return None
    midi = note_number(note) + int(instrument.get("transpose", 0))
    ordered = sorted(samples, key=lambda item: abs(item["root"] - midi))
    for nearest in ordered[:3]:
        data = _sampleFrames(nearest["file"])
        if not data:
            continue
        try:
            entry = _renderFromRecording(data, nearest, midi, instrument)
        except Exception as error:
            _problem(
                "sample %s could not be used (%s: %s)"
                % (nearest.get("file"), type(error).__name__, error)
            )
            entry = None
        if entry is not None:
            return entry
    return None


def _renderFromRecording(data, nearest, midi, instrument):
    """Build one note from one recording, read faster or slower to its pitch."""
    # The recording sounds at its own root note; read faster to go up, slower
    # to go down. Reading faster means taking a larger step through the file.
    ratio = 2.0 ** ((midi - nearest["root"]) / 12.0)
    # A recording is not always exactly on the note its file is named after:
    # the clarinet's high E is 23 cents sharp. The difference is measured when
    # the recordings are cut and taken out here, so every key is in tune.
    detune = nearest.get("detune") or 0
    if detune:
        ratio *= 2.0 ** (-float(detune) / 1200.0)
    # The loop points were placed where the recording matches itself, and the
    # crossfade is as long as that recording has room for: 45 ms on the low
    # notes of a clarinet, less on a recording that only holds a short stretch
    # of steady sound. A short loop that joins cleanly is still a loop; there
    # is no case here for dropping to the built-in voice.
    crossfadeMs = nearest.get("crossfade")
    if crossfadeMs is None:
        crossfadeMs = XFADE * 1000.0
    fade = int(float(crossfadeMs) * RATE / 1000.0)
    loopStart = nearest.get("loopStart") or 0
    loopEnd = nearest.get("loopEnd") or 0
    if loopEnd > loopStart + 32 and loopEnd <= len(data):
        head = _resample(data[:loopStart], ratio)
        body = _resample(data[loopStart:loopEnd], ratio)
        if len(body) < 64:
            return None
        # the loop is played as many times as it takes to be longer than the
        # crossfade, so even a very short loop joins itself cleanly
        passes = 1
        while len(body) * passes < fade + 64:
            passes += 1
        rendered = head + body * passes
        loopAt = len(head)
    else:
        rendered = _resample(data, ratio)
        loopAt = None
    if len(rendered) < 256:
        return None
    # a recording can start part way up its own waveform; a very short fade in
    # keeps that first step out of the sound without touching the attack
    fadeIn = min(int(0.003 * RATE), len(rendered) // 8)
    for index in range(fadeIn):
        rendered[index] *= 0.5 - 0.5 * math.cos(math.pi * index / float(fadeIn))
    # Every recording was measured when the add-on was built: `gain` is what
    # brings it to the same loudness as every other instrument, so a note is
    # played at that gain and its own attack and decay are left alone.
    gain = nearest.get("gain")
    if gain is None:
        gain = 1.0
    return _finish(rendered, loopAt, instrument.get("release", 180), 1.0,
                   scale=float(gain) * float(instrument.get("level", 1.0)),
                   crossfadeMs=crossfadeMs)


def note_number(note):
    """The MIDI number of a note name such as C4 or Ds5."""
    name = note[0].upper()
    rest = note[1:]
    sharp = rest.startswith("s") or rest.startswith("#")
    if sharp:
        rest = rest[1:]
    return 12 * (int(rest) + 1) + _NOTE_OFFSETS[name] + (1 if sharp else 0)

XFADE = 0.012          # seconds of crossfade where a held note joins its loop
LOOP_TARGET = 0.85     # seconds of loop region for a held instrument

#: How long one note lasts when it is played through NVDA's tone generator.
#: That generator plays a whole tone and stops; it has no key to hold. A beep
#: is therefore the one instrument that does not ring for as long as its key is
#: held: every beep sounds for this long and then stops, held or tapped, and a
#: beep in the layer behaves the same way.
TONE_LENGTH = 300

TARGET_LOUDNESS = 0.062  # loudness of the first 400ms, matched across instruments
PEAK_CAP = 0.62        # one note never goes past this, so chords have room

_NOTE_OFFSETS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


class _Noise(object):
    """Small deterministic noise source, so a note sounds the same each time."""

    __slots__ = ("state",)

    def __init__(self, seed=12345):
        self.state = seed & 0x7FFFFFFF

    def next(self):
        self.state = (1103515245 * self.state + 12345) & 0x7FFFFFFF
        return (self.state / 1073741823.0) - 1.0


_sineTable = None


def _sine():
    """One cycle of a sine, with a repeated last sample for interpolation."""
    global _sineTable
    if _sineTable is None:
        table = [0.0] * (TABLE + 1)
        for i in range(TABLE):
            table[i] = math.sin(2.0 * math.pi * i / TABLE)
        table[TABLE] = table[0]
        _sineTable = table
    return _sineTable


def _harmonicTable(partials, size=None):
    """One cycle built from (harmonic number, strength) pairs.

    Partials that would pass the top of what can be heard are left out, so a
    high note cannot fold a harmonic back down into a wrong pitch.
    """
    if size is None:
        size = TABLE
    table = [0.0] * (size + 1)
    for number, amplitude in partials:
        if amplitude <= 0:
            continue
        step = 2.0 * math.pi * number / size
        for i in range(size):
            table[i] += amplitude * math.sin(step * i)
    peak = 0.0
    for value in table:
        if value > peak:
            peak = value
        elif -value > peak:
            peak = -value
    if peak <= 0:
        peak = 1.0
    for i in range(size + 1):
        table[i] /= peak
    return table


def _resonator(freq, q, gain):
    """Band pass resonator coefficients (RBJ cookbook)."""
    if freq > RATE * 0.45:
        freq = RATE * 0.45
    w = 2.0 * math.pi * freq / RATE
    alpha = math.sin(w) / (2.0 * q)
    a0 = 1.0 + alpha
    return (alpha * gain / a0, 0.0, -alpha * gain / a0, -2.0 * math.cos(w) / a0, (1.0 - alpha) / a0)


def _allpassDelay(coefficient, freq):
    """How many samples a first order allpass holds this frequency back."""
    if coefficient == 0.0:
        return 0.0
    w = 2.0 * math.pi * freq / RATE
    numRe = coefficient + math.cos(w)
    numIm = -math.sin(w)
    denRe = 1.0 + coefficient * math.cos(w)
    denIm = -coefficient * math.sin(w)
    angle = math.atan2(numIm, numRe) - math.atan2(denIm, denRe)
    if angle > 0.0:
        angle -= 2.0 * math.pi
    return -angle / w


def _interpolationDelay(fraction, freq):
    """How many samples reading between two taps holds this frequency back."""
    if fraction <= 0.0:
        return 0.0
    w = 2.0 * math.pi * freq / RATE
    re = (1.0 - fraction) + fraction * math.cos(w)
    im = -fraction * math.sin(w)
    return -math.atan2(im, re) / w


def _shelfDelay(pole, mix, freq):
    """Phase delay of the damping shelf, which is unity low and softer high."""
    w = 2.0 * math.pi * freq / RATE
    lowRe = (1.0 - pole) * (1.0 - pole * math.cos(w))
    lowIm = -(1.0 - pole) * pole * math.sin(w)
    denRe = 1.0 - pole * math.cos(w)
    denIm = pole * math.sin(w)
    den = denRe * denRe + denIm * denIm
    if den <= 0.0:
        return 0.0
    re = lowRe / den
    im = lowIm / den
    re = mix + (1.0 - mix) * re
    im = (1.0 - mix) * im
    return -math.atan2(im, re) / w


def _allpassForDelay(freq, delay):
    """Coefficient of a first order allpass that delays this frequency by
    `delay` samples.

    An allpass is used instead of reading between two samples because it holds
    the wave back without taking any energy out of it: a string tuned by
    interpolation loses its ring far too quickly.
    """
    low = -0.96
    high = 0.98
    for _ in range(40):
        middle = 0.5 * (low + high)
        if _allpassDelay(middle, freq) > delay:
            low = middle
        else:
            high = middle
    return 0.5 * (low + high)


def _stringTuning(period, freq, fixed):
    """Delay line length plus the allpass coefficient that tune the string.

    `fixed` is everything else in the loop that holds the wave back: the
    damping shelf and the stiffness allpass. Whatever is left over is split
    between whole samples in the line and the fractional part in the tuning
    allpass, so the fundamental lands exactly on pitch.
    """
    target = period - fixed
    size = int(target) - 1
    if size < 8:
        return 8, 0.0
    return size, _allpassForDelay(freq, target - size)


def _excitation(size, period, strike, noise, brightness=0.5, length=0.0016, comb=0.35):
    """The strike or pluck itself: a short burst placed on the string.

    A smooth burst keeps the note's own pitch at the front of the sound instead
    of whatever the noise happened to favour, and the small noise on top gives
    the attack its grit. Subtracting a copy delayed by the point that was struck
    gives the comb shaped spectrum a real string has, because the strike point
    cannot move the whole string at once.
    """
    exc = [0.0] * size
    plen = int(length * RATE)
    if plen > size:
        plen = size
    if plen < 2:
        plen = 2
    previous = 0.0
    for i in range(plen):
        window = 0.5 - 0.5 * math.cos(2.0 * math.pi * (i + 1) / (plen + 1))
        value = window * (1.0 + 0.55 * noise.next())
        previous = value + brightness * (previous - value)
        exc[i] = previous
    # a string has no steady offset, and neither should its starting shape
    total = 0.0
    for value in exc:
        total += value
    offset = total / float(size)
    for i in range(size):
        exc[i] -= offset
    hit = int(period * strike)
    if 2 < hit < size:
        for i in range(size - 1, hit - 1, -1):
            exc[i] -= comb * exc[i - hit]
    return exc


# ---------------------------------------------------------------------------
# Instruments
# ---------------------------------------------------------------------------


def _buildPiano(freq):
    """Two struck strings, inharmonic, with a two stage decay."""
    dur = 4.4 * (261.63 / freq) ** 0.30
    dur = max(2.2, min(5.0, dur))
    total = int(dur * RATE)

    # A string loses its top partials long before its fundamental, and it does
    # so relative to its own pitch, not to a fixed frequency, so the damping is
    # scaled to the note.
    pole = math.exp(-2.0 * math.pi * 8.0 * freq / RATE)
    mix = 0.87
    stiffness = 0.12 + 0.16 * min(1.0, freq / 1100.0)
    t60 = 9.0
    loss = math.exp(-6.9078 / (t60 * freq))
    noise = _Noise(3301 + int(freq))
    strings = []
    for detune, gain in ((1.0, 1.0), (1.0006, 0.75)):
        stringFreq = freq * detune
        period = RATE / stringFreq
        fixed = _shelfDelay(pole, mix, stringFreq) + _allpassDelay(stiffness, stringFreq)
        size, tune = _stringTuning(period, stringFreq, fixed)
        strings.append([
            _excitation(size, period, 0.09, noise, 0.55, 0.0012, 0.30),
            size, tune, gain,
        ])

    out = [0.0] * total
    attack = max(1, int(0.0018 * RATE))
    slow = math.exp(-1.0 / (dur / 1.5 * RATE))
    fast = math.exp(-1.0 / (0.26 * RATE))
    level = 0.62
    bloom = 0.38
    buf0, size0, tune0, gain0 = strings[0]
    buf1, size1, tune1, gain1 = strings[1]
    pos0 = pos1 = 0
    low0 = low1 = 0.0
    tuneIn0 = tuneIn1 = 0.0
    tuneOut0 = tuneOut1 = 0.0
    stiffIn0 = stiffIn1 = 0.0
    stiffOut0 = stiffOut1 = 0.0
    soundboard = 0.0
    dcIn = 0.0
    dcOut = 0.0
    step = 1.0 - pole
    for i in range(total):
        sample0 = buf0[pos0]
        low0 += step * (sample0 - low0)
        shaped0 = low0 + mix * (sample0 - low0)
        tuned0 = tune0 * shaped0 + tuneIn0 - tune0 * tuneOut0
        tuneIn0 = shaped0
        tuneOut0 = tuned0
        value0 = stiffness * tuned0 + stiffIn0 - stiffness * stiffOut0
        stiffIn0 = tuned0
        stiffOut0 = value0
        buf0[pos0] = value0 * loss
        pos0 += 1
        if pos0 >= size0:
            pos0 = 0

        sample1 = buf1[pos1]
        low1 += step * (sample1 - low1)
        shaped1 = low1 + mix * (sample1 - low1)
        tuned1 = tune1 * shaped1 + tuneIn1 - tune1 * tuneOut1
        tuneIn1 = shaped1
        tuneOut1 = tuned1
        value1 = stiffness * tuned1 + stiffIn1 - stiffness * stiffOut1
        stiffIn1 = tuned1
        stiffOut1 = value1
        buf1[pos1] = value1 * loss
        pos1 += 1
        if pos1 >= size1:
            pos1 = 0

        mixed = sample0 * gain0 + sample1 * gain1
        # a string carries no steady offset, so neither should the note
        blocked = mixed - dcIn + 0.9955 * dcOut
        dcIn = mixed
        dcOut = blocked
        # the soundboard is what gives the low end its weight
        soundboard += 0.075 * (blocked - soundboard)
        envelope = level + bloom
        if i < attack:
            envelope *= i / float(attack)
        out[i] = (blocked + soundboard * 0.85) * envelope
        level *= slow
        bloom *= fast
    return out, None, 165


def _buildGuitar(freq):
    """A plucked steel string with the body it is strung across."""
    dur = 3.0 * (261.63 / freq) ** 0.25
    dur = max(1.7, min(3.4, dur))
    total = int(dur * RATE)

    pole = math.exp(-2.0 * math.pi * 6.0 * freq / RATE)
    mix = 0.85
    stiffness = 0.05
    t60 = 6.5
    loss = math.exp(-6.9078 / (t60 * freq))
    noise = _Noise(5501 + int(freq))
    strings = []
    for detune, gain in ((1.0, 1.0), (1.0018, 0.40)):
        stringFreq = freq * detune
        period = RATE / stringFreq
        fixed = _shelfDelay(pole, mix, stringFreq) + _allpassDelay(stiffness, stringFreq)
        size, tune = _stringTuning(period, stringFreq, fixed)
        strings.append([
            _excitation(size, period, 0.11, noise, 0.25, 0.0014, 0.30),
            size, tune, gain,
        ])

    body = [
        (_resonator(104.0, 1.7, 0.55), [0.0, 0.0, 0.0, 0.0]),
        (_resonator(208.0, 2.4, 0.38), [0.0, 0.0, 0.0, 0.0]),
        (_resonator(395.0, 2.0, 0.16), [0.0, 0.0, 0.0, 0.0]),
    ]

    out = [0.0] * total
    raw = [0.0] * total
    attack = max(1, int(0.0015 * RATE))
    slow = math.exp(-1.0 / (dur / 1.8 * RATE))
    fast = math.exp(-1.0 / (0.20 * RATE))
    level = 0.72
    bloom = 0.28
    step = 1.0 - pole
    for buf, size, tune, gain in strings:
        pos = 0
        low = 0.0
        tuneIn = 0.0
        tuneOut = 0.0
        stiffIn = 0.0
        stiffOut = 0.0
        for i in range(total):
            sample = buf[pos]
            low += step * (sample - low)
            shaped = low + mix * (sample - low)
            tuned = tune * shaped + tuneIn - tune * tuneOut
            tuneIn = shaped
            tuneOut = tuned
            value = stiffness * tuned + stiffIn - stiffness * stiffOut
            stiffIn = tuned
            stiffOut = value
            buf[pos] = value * loss
            pos += 1
            if pos >= size:
                pos = 0
            raw[i] += sample * gain

    dcIn = 0.0
    dcOut = 0.0
    for i in range(total):
        value = raw[i] - dcIn + 0.9955 * dcOut
        dcIn = raw[i]
        dcOut = value
        shaped = 0.0
        for coefficients, state in body:
            b0, b1, b2, a1, a2 = coefficients
            outValue = b0 * value + state[0]
            state[0] = b1 * value - a1 * outValue + state[1]
            state[1] = b2 * value - a2 * outValue
            shaped += outValue
        envelope = level + bloom
        if i < attack:
            envelope *= i / float(attack)
        out[i] = (value * 0.60 + shaped * 0.85) * envelope
        level *= slow
        bloom *= fast
    return out, None, 140


def _buildSitar(freq):
    """A plucked string against the curved jawari bridge, plus sympathetic strings."""
    dur = 4.2 * (261.63 / freq) ** 0.22
    dur = max(2.2, min(4.8, dur))
    total = int(dur * RATE)

    pole = math.exp(-2.0 * math.pi * 10.0 * freq / RATE)
    mix = 0.90
    stiffness = 0.05
    t60 = 14.0
    loss = math.exp(-6.9078 / (t60 * freq))
    noise = _Noise(7717 + int(freq))
    period = RATE / freq
    fixed = _shelfDelay(pole, mix, freq) + _allpassDelay(stiffness, freq)
    size, tune = _stringTuning(period, freq, fixed)
    buf = _excitation(size, period, 0.07, noise, 0.20, 0.0018, 0.25)

    # two sympathetic strings, tuned to the fifth and the octave
    sympathetic = []
    for ratio, gain, ring in ((1.5, 0.18, 0.9945), (2.0, 0.10, 0.9925)):
        symFreq = freq * ratio
        symSize, symTune = _stringTuning(RATE / symFreq, symFreq, 0.0)
        sympathetic.append([[0.0] * symSize, symSize, symTune, gain, ring])

    out = [0.0] * total
    attack = max(1, int(0.0012 * RATE))
    slow = math.exp(-1.0 / (dur / 1.6 * RATE))
    fast = math.exp(-1.0 / (0.30 * RATE))
    level = 0.58
    bloom = 0.42
    pos = 0
    low = 0.0
    tuneIn = 0.0
    tuneOut = 0.0
    stiffIn = 0.0
    stiffOut = 0.0
    previous = 0.0
    dcIn = 0.0
    dcOut = 0.0
    symBuf0, symSize0, symTune0, symGain0, symRing0 = sympathetic[0]
    symBuf1, symSize1, symTune1, symGain1, symRing1 = sympathetic[1]
    symPos0 = symPos1 = 0
    symIn0 = symIn1 = 0.0
    symOut0 = symOut1 = 0.0
    step = 1.0 - pole
    for i in range(total):
        sample = buf[pos]
        low += step * (sample - low)
        shaped = low + mix * (sample - low)
        tuned = tune * shaped + tuneIn - tune * tuneOut
        tuneIn = shaped
        tuneOut = tuned
        value = stiffness * tuned + stiffIn - stiffness * stiffOut
        stiffIn = tuned
        stiffOut = value
        # the bridge curves away under the string: the further it swings, the
        # less of it the bridge catches, and that is the buzz
        driven = value - 0.85 * value * value * value
        if driven > 1.4:
            driven = 1.4
        elif driven < -1.4:
            driven = -1.4
        buf[pos] = driven * loss
        pos += 1
        if pos >= size:
            pos = 0
        buzz = driven - value
        blocked = sample - dcIn + 0.9955 * dcOut
        dcIn = sample
        dcOut = blocked
        edge = blocked - previous
        previous = blocked

        symSample0 = symBuf0[symPos0]
        symTuned0 = symTune0 * symSample0 + symIn0 - symTune0 * symOut0
        symIn0 = symSample0
        symOut0 = symTuned0
        symBuf0[symPos0] = symTuned0 * symRing0 + blocked * 0.02
        symPos0 += 1
        if symPos0 >= symSize0:
            symPos0 = 0

        symSample1 = symBuf1[symPos1]
        symTuned1 = symTune1 * symSample1 + symIn1 - symTune1 * symOut1
        symIn1 = symSample1
        symOut1 = symTuned1
        symBuf1[symPos1] = symTuned1 * symRing1 + blocked * 0.014
        symPos1 += 1
        if symPos1 >= symSize1:
            symPos1 = 0

        envelope = level + bloom
        if i < attack:
            envelope *= i / float(attack)
        out[i] = (blocked + buzz * 2.2 + edge * 0.30
                  + symTuned0 * symGain0 + symTuned1 * symGain1) * envelope
        level *= slow
        bloom *= fast
    return out, None, 240


def _buildFlute(freq):
    """A sine core with breath, a soft chiff and vibrato that arrives late."""
    period = RATE / freq
    cycles = max(1, int(round(LOOP_TARGET * RATE / period)))
    length = int(round(cycles * period))
    vibratoCycles = max(2, int(round(5.2 * length / RATE)))
    vibratoRate = vibratoCycles * RATE / length
    swellCycles = max(1, int(round(0.8 * length / RATE)))
    swellRate = swellCycles * RATE / length
    pre = int(1.30 * RATE)
    total = pre + length + int(XFADE * RATE)

    table = _harmonicTable([(1, 1.0), (2, 0.05), (3, 0.018)])
    out = [0.0] * total
    noise = _Noise(2211 + int(freq))
    phase = 0.0
    increment = TABLE * freq / RATE
    attack = max(1, int(0.055 * RATE))
    chiffEnd = int(0.06 * RATE)
    chiffDecay = math.exp(-1.0 / (0.012 * RATE))
    chiff = 0.30
    breathHigh = 0.0
    breathLow = 0.0
    chiffLow = 0.0
    # two one-pole filters band the breath into a flute's airy range
    highCut = 0.35
    lowCut = 0.12
    invRate = 1.0 / RATE
    rampStart = 0.25
    rampEnd = 0.90
    depthMax = 0.0036
    swellDepth = 0.05
    for i in range(total):
        if not (i & 31):
            seconds = i * invRate
            depth = 0.0
            if seconds > rampStart:
                depth = depthMax * min(1.0, (seconds - rampStart) / (rampEnd - rampStart))
            frequency = freq
            if seconds < 0.09:
                frequency *= 1.0 - 0.022 * math.exp(-seconds / 0.05)
            if depth:
                frequency *= 1.0 + depth * math.sin(2.0 * math.pi * vibratoRate * seconds)
            increment = TABLE * frequency / RATE
        index = int(phase)
        fraction = phase - index
        sample = table[index] + (table[index + 1] - table[index]) * fraction
        raw = noise.next()
        breathLow += lowCut * (raw - breathLow)
        breathHigh += highCut * (breathLow - breathHigh)
        air = breathLow - breathHigh
        sample += air * 0.55
        if i < chiffEnd:
            chiffLow += 0.5 * (raw - chiffLow)
            sample += (raw - chiffLow) * chiff
            chiff *= chiffDecay
        envelope = 1.0 + swellDepth * math.sin(2.0 * math.pi * swellRate * i * invRate)
        if i < attack:
            envelope *= 0.5 - 0.5 * math.cos(math.pi * i / attack)
        out[i] = sample * envelope
        phase += increment
        if phase >= TABLE:
            phase -= TABLE
    return out, (pre if pre < total else None), 150


def _buildViolin(freq):
    """A bowed sawtooth through body resonances, with bow noise and vibrato."""
    period = RATE / freq
    cycles = max(1, int(round(LOOP_TARGET * RATE / period)))
    length = int(round(cycles * period))
    vibratoCycles = max(2, int(round(5.6 * length / RATE)))
    vibratoRate = vibratoCycles * RATE / length
    pre = int(1.30 * RATE)
    total = pre + length + int(XFADE * RATE)

    top = int(RATE * 0.45 / freq)
    if top > 36:
        top = 36
    partials = [(number, 1.0 / (number ** 0.92)) for number in range(1, top + 1)]
    table = _harmonicTable(partials, 2048)
    size = 2048

    body = [
        (_resonator(310.0, 1.1, 1.0), [0.0, 0.0, 0.0, 0.0]),
        (_resonator(760.0, 2.0, 0.85), [0.0, 0.0, 0.0, 0.0]),
        (_resonator(1850.0, 1.4, 0.55), [0.0, 0.0, 0.0, 0.0]),
        (_resonator(3100.0, 1.0, 0.25), [0.0, 0.0, 0.0, 0.0]),
    ]

    out = [0.0] * total
    noise = _Noise(6613 + int(freq))
    phase = 0.0
    increment = size * freq / RATE
    attack = max(1, int(0.075 * RATE))
    scratch = int(0.05 * RATE)
    scratchDecay = math.exp(-1.0 / (0.02 * RATE))
    scratchLevel = 0.16
    bowLow = 0.0
    bowBand = 0.0
    invRate = 1.0 / RATE
    rampStart = 0.30
    rampEnd = 1.05
    depthMax = 0.0042
    for i in range(total):
        if not (i & 31):
            seconds = i * invRate
            depth = 0.0
            if seconds > rampStart:
                depth = depthMax * min(1.0, (seconds - rampStart) / (rampEnd - rampStart))
            frequency = freq
            if depth:
                frequency *= 1.0 + depth * math.sin(2.0 * math.pi * vibratoRate * seconds)
            increment = size * frequency / RATE
        index = int(phase)
        fraction = phase - index
        sample = table[index] + (table[index + 1] - table[index]) * fraction
        raw = noise.next()
        bowLow += 0.45 * (raw - bowLow)
        bowBand += 0.25 * (bowLow - bowBand)
        sample += (bowLow - bowBand) * 0.11
        if i < scratch:
            sample += raw * scratchLevel
            scratchLevel *= scratchDecay
        shaped = sample * 0.45
        for coefficients, state in body:
            b0, b1, b2, a1, a2 = coefficients
            value = b0 * sample + state[0]
            state[0] = b1 * sample - a1 * value + state[1]
            state[1] = b2 * sample - a2 * value
            shaped += value
        envelope = 1.0
        if i < attack:
            envelope = 0.5 - 0.5 * math.cos(math.pi * i / attack)
        out[i] = shaped * envelope
        phase += increment
        if phase >= size:
            phase -= size
    return out, (pre if pre < total else None), 210


def _buildOrgan(freq):
    """Drawbar harmonics that hold flat, with a key click and a slow tremolo."""
    period = RATE / freq
    cycles = max(1, int(round(LOOP_TARGET * RATE / period)))
    length = int(round(cycles * period))
    tremoloCycles = max(1, int(round(5.4 * length / RATE)))
    tremoloRate = tremoloCycles * RATE / length
    pre = int(0.05 * RATE)
    total = pre + length + int(XFADE * RATE)

    drawbars = [
        (1, 1.00), (2, 0.55), (3, 0.22), (4, 0.42), (6, 0.16),
        (8, 0.26), (10, 0.10), (12, 0.11), (16, 0.06),
    ]
    partials = [(number, strength) for number, strength in drawbars if freq * number < RATE * 0.45]
    table = _harmonicTable(partials)

    out = [0.0] * total
    noise = _Noise(4409 + int(freq))
    phase = 0.0
    increment = TABLE * freq / RATE
    attack = max(1, int(0.010 * RATE))
    clickEnd = int(0.009 * RATE)
    clickDecay = math.exp(-1.0 / (0.0025 * RATE))
    click = 0.22
    clickLow = 0.0
    invRate = 1.0 / RATE
    for i in range(total):
        index = int(phase)
        fraction = phase - index
        sample = table[index] + (table[index + 1] - table[index]) * fraction
        if i < clickEnd:
            raw = noise.next()
            clickLow += 0.6 * (raw - clickLow)
            sample += (raw - clickLow) * click
            click *= clickDecay
        envelope = 1.0 + 0.055 * math.sin(2.0 * math.pi * tremoloRate * i * invRate)
        if i < attack:
            envelope *= 0.5 - 0.5 * math.cos(math.pi * i / attack)
        out[i] = sample * envelope
        phase += increment
        if phase >= TABLE:
            phase -= TABLE
    return out, (pre if pre < total else None), 90


def _stringVoice(freq, dur, poleRate, mix, stiffness, t60, strings, strike,
                 excBright, excLen, comb, body, direct, bodyMix, level, bloom,
                 attack=0.0015, fast=0.20, drive=0.0, pickup=0.0,
                 pickupDepth=0.0, thump=0.0, releaseMs=140, seed=0):
    """A plucked or struck string, or several of them, through a body.

    One string is a delay line with a damping shelf in the loop, so it loses
    its brightness as it rings, and a stiffness allpass, so its partials are
    not exact whole multiples. `drive` bends the wave inside the loop, which is
    a curved bridge buzzing, and `pickup` is where a magnetic pickup listens
    along the string, which notches out the harmonics it cannot hear.
    """
    total = int(dur * RATE)
    pole = math.exp(-2.0 * math.pi * poleRate * freq / RATE)
    loss = math.exp(-6.9078 / (t60 * freq))
    noise = _Noise(seed + int(freq))
    prepared = []
    for detune, gain in strings:
        stringFreq = freq * detune
        period = RATE / stringFreq
        fixed = _shelfDelay(pole, mix, stringFreq) + _allpassDelay(stiffness, stringFreq)
        size, tune = _stringTuning(period, stringFreq, fixed)
        prepared.append([
            _excitation(size, period, strike, noise, excBright, excLen, comb),
            size, tune, gain,
        ])

    raw = [0.0] * total
    step = 1.0 - pole
    for buf, size, tune, gain in prepared:
        pos = 0
        low = 0.0
        tuneIn = 0.0
        tuneOut = 0.0
        stiffIn = 0.0
        stiffOut = 0.0
        for i in range(total):
            sample = buf[pos]
            low += step * (sample - low)
            shaped = low + mix * (sample - low)
            tuned = tune * shaped + tuneIn - tune * tuneOut
            tuneIn = shaped
            tuneOut = tuned
            value = stiffness * tuned + stiffIn - stiffness * stiffOut
            stiffIn = tuned
            stiffOut = value
            if drive:
                value -= drive * value * value * value
            buf[pos] = value * loss
            pos += 1
            if pos >= size:
                pos = 0
            raw[i] += sample * gain

    if pickup and pickupDepth:
        delay = int(round(RATE / freq * pickup))
        if delay < 1:
            delay = 1
        if delay < total:
            for i in range(total - 1, delay - 1, -1):
                raw[i] -= pickupDepth * raw[i - delay]

    out = [0.0] * total
    dcIn = 0.0
    dcOut = 0.0
    lowThump = 0.0
    attackSamples = max(1, int(attack * RATE))
    slow = math.exp(-1.0 / (dur / 1.8 * RATE))
    fastDecay = math.exp(-1.0 / (fast * RATE))
    for i in range(total):
        value = raw[i] - dcIn + 0.9955 * dcOut
        dcIn = raw[i]
        dcOut = value
        shaped = 0.0
        for coefficients, state in body:
            b0, b1, b2, a1, a2 = coefficients
            outValue = b0 * value + state[0]
            state[0] = b1 * value - a1 * outValue + state[1]
            state[1] = b2 * value - a2 * outValue
            shaped += outValue
        sample = value * direct + shaped * bodyMix
        if thump:
            lowThump += thump * (value - lowThump)
            sample += lowThump * 0.9
        envelope = level + bloom
        if i < attackSamples:
            envelope *= i / float(attackSamples)
        out[i] = sample * envelope
        level *= slow
        bloom *= fastDecay
    return out, None, releaseMs


def _buildElectricGuitar(freq):
    """A clean electric guitar: long ringing string, pickup notch, warm amp."""
    dur = 3.0 * (261.63 / freq) ** 0.22
    dur = max(1.8, min(3.4, dur))
    return _stringVoice(
        freq, dur,
        poleRate=4.0, mix=0.70, stiffness=0.06, t60=10.0,
        strings=[(1.0, 1.0), (1.0022, 0.32)],
        strike=0.10, excBright=0.70, excLen=0.0013, comb=0.30,
        body=[(_resonator(240.0, 1.4, 0.30), [0.0, 0.0, 0.0, 0.0]),
              (_resonator(900.0, 1.8, 0.20), [0.0, 0.0, 0.0, 0.0])],
        direct=0.85, bodyMix=0.55,
        level=0.70, bloom=0.30, fast=0.16,
        pickup=0.18, pickupDepth=0.50, releaseMs=150, seed=8801,
    )


def _buildBassGuitar(freq):
    """A bass guitar: heavy fundamental, short bright attack, quick bloom."""
    dur = 2.8 * (261.63 / freq) ** 0.28
    dur = max(1.6, min(3.2, dur))
    return _stringVoice(
        freq, dur,
        poleRate=3.0, mix=0.70, stiffness=0.02, t60=8.0,
        strings=[(1.0, 1.0), (1.0016, 0.30)],
        strike=0.12, excBright=0.55, excLen=0.0018, comb=0.25,
        body=[(_resonator(95.0, 1.6, 0.55), [0.0, 0.0, 0.0, 0.0]),
              (_resonator(190.0, 2.2, 0.35), [0.0, 0.0, 0.0, 0.0])],
        direct=0.90, bodyMix=0.60,
        level=0.74, bloom=0.26, fast=0.14,
        pickup=0.14, pickupDepth=0.45, thump=0.35, releaseMs=150, seed=9901,
    )


def _buildHarp(freq):
    """A harp: a gut string plucked gently, warm and even, ringing a long time."""
    dur = 3.6 * (261.63 / freq) ** 0.24
    dur = max(2.0, min(4.0, dur))
    return _stringVoice(
        freq, dur,
        poleRate=5.5, mix=0.88, stiffness=0.03, t60=9.0,
        strings=[(1.0, 1.0), (1.0012, 0.42)],
        strike=0.14, excBright=0.32, excLen=0.0016, comb=0.28,
        body=[(_resonator(130.0, 1.3, 0.45), [0.0, 0.0, 0.0, 0.0]),
              (_resonator(310.0, 1.9, 0.35), [0.0, 0.0, 0.0, 0.0]),
              (_resonator(720.0, 1.6, 0.18), [0.0, 0.0, 0.0, 0.0])],
        direct=0.55, bodyMix=0.95,
        level=0.72, bloom=0.28, fast=0.22,
        attack=0.003, releaseMs=200, seed=3307,
    )


def _buildVeena(freq):
    """A veena: a long ringing string over a gently curved bridge."""
    dur = 4.4 * (261.63 / freq) ** 0.22
    dur = max(2.4, min(5.0, dur))
    return _stringVoice(
        freq, dur,
        poleRate=7.0, mix=0.88, stiffness=0.05, t60=13.0,
        strings=[(1.0, 1.0), (1.0018, 0.45)],
        strike=0.09, excBright=0.30, excLen=0.0017, comb=0.30,
        body=[(_resonator(180.0, 1.5, 0.35), [0.0, 0.0, 0.0, 0.0]),
              (_resonator(430.0, 1.9, 0.30), [0.0, 0.0, 0.0, 0.0]),
              (_resonator(1100.0, 1.4, 0.14), [0.0, 0.0, 0.0, 0.0])],
        direct=0.70, bodyMix=0.70,
        level=0.66, bloom=0.34, fast=0.26,
        drive=0.30, releaseMs=240, seed=5507,
    )


def _buildSantoor(freq):
    """A santoor: many light strings struck at once, bright and shimmering."""
    dur = 2.4 * (261.63 / freq) ** 0.20
    dur = max(1.4, min(2.8, dur))
    return _stringVoice(
        freq, dur,
        poleRate=9.0, mix=0.82, stiffness=0.16, t60=5.0,
        strings=[(1.0, 1.0), (1.0035, 0.62), (0.9962, 0.55)],
        strike=0.06, excBright=0.85, excLen=0.0011, comb=0.18,
        body=[(_resonator(420.0, 1.6, 0.30), [0.0, 0.0, 0.0, 0.0]),
              (_resonator(1050.0, 2.0, 0.22), [0.0, 0.0, 0.0, 0.0]),
              (_resonator(2400.0, 1.2, 0.12), [0.0, 0.0, 0.0, 0.0])],
        direct=0.80, bodyMix=0.50,
        level=0.70, bloom=0.30, fast=0.12,
        drive=0.12, releaseMs=160, seed=6607,
    )


def _buildMarimba(freq):
    """A marimba bar: a wooden bar over a tube, struck with a soft mallet.

    A bar does not sound like a string. Its partials sit near four and ten
    times the note, which is what gives a marimba its hollow knock, and each
    partial dies away at its own rate, the note outlasting the knock above it.
    """
    dur = 1.7 * (261.63 / freq) ** 0.25
    dur = max(1.0, min(2.0, dur))
    total = int(dur * RATE)
    out = [0.0] * total

    size = 1024
    table = _harmonicTable([(1, 1.0)], size)
    # (partial ratio, strength, seconds to fall by 60 dB)
    partials = [(1.0, 1.0, dur * 1.05), (3.93, 0.34, 0.30), (9.24, 0.11, 0.10)]
    phases = [0.0, 0.0, 0.0]
    increments = [size * freq * ratio / RATE for ratio, strength, decay in partials]
    decays = [math.exp(-6.9078 / (decay * RATE)) for ratio, strength, decay in partials]
    gains = [strength for ratio, strength, decay in partials]

    noise = _Noise(7703 + int(freq))
    malletEnd = int(0.0035 * RATE)
    malletLevel = 0.5
    malletDecay = math.exp(-1.0 / (0.0009 * RATE))
    malletLow = 0.0

    # the tube under the bar gives the note a short wooden bloom
    tube = _resonator(freq, 2.2, 0.35)
    tubeState = [0.0, 0.0, 0.0, 0.0]
    b0, b1, b2, a1, a2 = tube

    attack = max(1, int(0.002 * RATE))
    for i in range(total):
        value = 0.0
        for index in range(3):
            phase = phases[index]
            position = int(phase)
            fraction = phase - position
            sample = table[position] + (table[position + 1] - table[position]) * fraction
            value += sample * gains[index]
            phase += increments[index]
            if phase >= size:
                phase -= size
            phases[index] = phase
            gains[index] *= decays[index]
        if i < malletEnd:
            raw = noise.next()
            malletLow += 0.35 * (raw - malletLow)
            value += (raw - malletLow) * malletLevel
            malletLevel *= malletDecay
        struck = b0 * value + tubeState[0]
        tubeState[0] = b1 * value - a1 * struck + tubeState[1]
        tubeState[1] = b2 * value - a2 * struck
        envelope = 1.0
        if i < attack:
            envelope = i / float(attack)
        out[i] = (value + struck * 0.8) * envelope
    return out, None, 120

def _heldTone(freq, partials, formants=(), noiseLevel=0.0, noiseLow=0.45,
              noiseHigh=0.25, attack=0.03, vibratoDepth=0.003,
              vibratoRate=5.4, vibratoStart=0.25, vibratoRamp=0.8,
              beat=0.0, beatGain=0.0, scoop=0.0, scoopTime=0.05,
              tremolo=0.0, tremoloRate=5.0, chiff=0.0, chiffDecay=0.008,
              preTime=1.30, releaseMs=180, seed=0, tableSize=2048):
    """A note that is blown or bowed, so it holds for as long as it is held.

    A table oscillator built from the instrument's own partials, shaped by the
    resonances of the body it is blown or bowed through, with breath or bow
    noise on top, a scoop into the note, and vibrato that arrives after the
    note has started the way a player's does.
    """
    partials = [(number, strength) for number, strength in partials
                if strength > 0 and freq * number < RATE * 0.45]
    table = _harmonicTable(partials, tableSize)
    period = RATE / freq
    cycles = max(1, int(round(LOOP_TARGET * RATE / period)))
    length = int(round(cycles * period))
    vibratoCycles = max(2, int(round(vibratoRate * length / RATE)))
    vibratoRate = vibratoCycles * RATE / length
    beatCycles = max(1, int(round(beat * length / RATE))) if beat else 0
    beatStep = beatCycles * RATE / length if beat else 0.0
    tremoloCycles = max(1, int(round(tremoloRate * length / RATE))) if tremolo else 0
    tremoloStep = tremoloCycles * RATE / length if tremolo else 0.0
    pre = int(preTime * RATE)
    total = pre + length + int(XFADE * RATE)

    out = [0.0] * total
    noise = _Noise(seed + int(freq))
    phase = 0.0
    beatPhase = 0.0
    increment = tableSize * freq / RATE
    beatIncrement = tableSize * (freq + beatStep) / RATE
    attackSamples = max(1, int(attack * RATE))
    chiffEnd = int(0.05 * RATE)
    chiffLevel = chiff
    chiffDecay = math.exp(-1.0 / (chiffDecay * RATE))
    chiffLow = 0.0
    breathLow = 0.0
    breathHigh = 0.0
    invRate = 1.0 / RATE
    rampStart = vibratoStart
    rampEnd = vibratoStart + vibratoRamp
    depthMax = vibratoDepth
    for i in range(total):
        if not (i & 31):
            seconds = i * invRate
            depth = 0.0
            if seconds > rampStart:
                depth = depthMax * min(1.0, (seconds - rampStart) / (rampEnd - rampStart))
            frequency = freq
            if scoop and seconds < scoopTime * 4.0:
                frequency *= 1.0 - scoop * math.exp(-seconds / scoopTime)
            if depth:
                frequency *= 1.0 + depth * math.sin(2.0 * math.pi * vibratoRate * seconds)
            increment = tableSize * frequency / RATE
            if beatStep:
                beatIncrement = tableSize * (frequency + beatStep) / RATE
        index = int(phase)
        fraction = phase - index
        sample = table[index] + (table[index + 1] - table[index]) * fraction
        if beatGain:
            beatIndex = int(beatPhase)
            beatFraction = beatPhase - beatIndex
            sample += beatGain * (table[beatIndex]
                                  + (table[beatIndex + 1] - table[beatIndex]) * beatFraction)
            beatPhase += beatIncrement
            if beatPhase >= tableSize:
                beatPhase -= tableSize
        raw = noise.next()
        if noiseLevel:
            breathLow += noiseLow * (raw - breathLow)
            breathHigh += noiseHigh * (breathLow - breathHigh)
            sample += (breathLow - breathHigh) * noiseLevel
        if i < chiffEnd and chiffLevel > 1e-6:
            chiffLow += 0.5 * (raw - chiffLow)
            sample += (raw - chiffLow) * chiffLevel
            chiffLevel *= chiffDecay
        shaped = sample
        for coefficients, state in formants:
            b0, b1, b2, a1, a2 = coefficients
            value = b0 * sample + state[0]
            state[0] = b1 * sample - a1 * value + state[1]
            state[1] = b2 * sample - a2 * value
            shaped += value
        envelope = 1.0
        if tremoloStep:
            envelope += tremolo * math.sin(2.0 * math.pi * tremoloStep * i * invRate)
        if i < attackSamples:
            envelope *= 0.5 - 0.5 * math.cos(math.pi * i / attackSamples)
        out[i] = shaped * envelope
        phase += increment
        if phase >= tableSize:
            phase -= tableSize
    return out, (pre if pre < total else None), releaseMs


def _buildSaxophone(freq):
    """A saxophone: a single reed through a brass tube, breathy and reedy."""
    top = int(RATE * 0.45 / freq)
    if top > 28:
        top = 28
    partials = [(number, 1.0 / (number ** 0.88)) for number in range(1, top + 1)]
    return _heldTone(
        freq, partials,
        formants=[(_resonator(880.0, 1.2, 0.95), [0.0, 0.0, 0.0, 0.0]),
                  (_resonator(1520.0, 1.8, 0.65), [0.0, 0.0, 0.0, 0.0]),
                  (_resonator(2650.0, 1.2, 0.22), [0.0, 0.0, 0.0, 0.0])],
        noiseLevel=0.16, noiseLow=0.45, noiseHigh=0.20,
        attack=0.035, vibratoDepth=0.0042, vibratoRate=5.2,
        vibratoStart=0.30, vibratoRamp=0.85,
        scoop=0.018, scoopTime=0.045, chiff=0.16, chiffDecay=0.010,
        releaseMs=200, seed=1201,
    )


def _buildTrumpet(freq):
    """A trumpet: a lip reed, bright and even, with a firm front to the note."""
    top = int(RATE * 0.45 / freq)
    if top > 34:
        top = 34
    partials = [(number, 1.0 / (number ** 0.68)) for number in range(1, top + 1)]
    return _heldTone(
        freq, partials,
        formants=[(_resonator(1250.0, 1.3, 0.80), [0.0, 0.0, 0.0, 0.0]),
                  (_resonator(2400.0, 1.6, 0.55), [0.0, 0.0, 0.0, 0.0]),
                  (_resonator(3700.0, 1.0, 0.25), [0.0, 0.0, 0.0, 0.0])],
        noiseLevel=0.06, noiseLow=0.55, noiseHigh=0.30,
        attack=0.020, vibratoDepth=0.0022, vibratoRate=5.5,
        vibratoStart=0.40, vibratoRamp=0.80,
        scoop=0.010, scoopTime=0.040, chiff=0.10, chiffDecay=0.006,
        releaseMs=160, seed=1301,
    )


def _buildHarmonium(freq):
    """A harmonium: two free reeds a breath apart, so the note slowly beats."""
    top = int(RATE * 0.45 / freq)
    if top > 18:
        top = 18
    partials = [(number, 1.0 / (number ** 0.88)) for number in range(1, top + 1)]
    return _heldTone(
        freq, partials,
        formants=[(_resonator(700.0, 1.1, 0.55), [0.0, 0.0, 0.0, 0.0]),
                  (_resonator(1400.0, 1.7, 0.30), [0.0, 0.0, 0.0, 0.0])],
        noiseLevel=0.06, noiseLow=0.40, noiseHigh=0.20,
        attack=0.014, beat=1.7, beatGain=0.42,
        chiff=0.08, chiffDecay=0.006, preTime=0.20,
        releaseMs=120, seed=1401,
    )


def _buildBansuri(freq):
    """A bansuri: a bamboo flute, soft and airy, with a breathy front."""
    partials = [(1, 1.0), (2, 0.11), (3, 0.035), (4, 0.012)]
    return _heldTone(
        freq, partials,
        formants=[(_resonator(1150.0, 1.1, 0.22), [0.0, 0.0, 0.0, 0.0]),
                  (_resonator(2500.0, 1.3, 0.10), [0.0, 0.0, 0.0, 0.0])],
        noiseLevel=0.20, noiseLow=0.40, noiseHigh=0.20,
        attack=0.055, vibratoDepth=0.0044, vibratoRate=5.0,
        vibratoStart=0.28, vibratoRamp=0.90,
        scoop=0.010, scoopTime=0.060, chiff=0.22, chiffDecay=0.012,
        releaseMs=150, seed=1501,
    )


def _buildCello(freq):
    """A cello: a bowed string through a wooden body, warm and a little slow."""
    top = int(RATE * 0.45 / freq)
    if top > 36:
        top = 36
    partials = [(number, 1.0 / (number ** 1.30)) for number in range(1, top + 1)]
    return _heldTone(
        freq, partials,
        formants=[(_resonator(255.0, 1.1, 1.05), [0.0, 0.0, 0.0, 0.0]),
                  (_resonator(420.0, 1.6, 0.70), [0.0, 0.0, 0.0, 0.0]),
                  (_resonator(1000.0, 1.5, 0.30), [0.0, 0.0, 0.0, 0.0]),
                  (_resonator(2600.0, 1.1, 0.10), [0.0, 0.0, 0.0, 0.0])],
        noiseLevel=0.10, noiseLow=0.40, noiseHigh=0.22,
        attack=0.090, vibratoDepth=0.0046, vibratoRate=5.6,
        vibratoStart=0.35, vibratoRamp=0.90, chiff=0.10, chiffDecay=0.020,
        releaseMs=220, seed=1601,
    )

#: id, name, the fallback it uses if its samples cannot be read, its level.
_SPEC = [
    ("beep", "Beep", _buildPiano, 1.00),
    ("piano", "Piano", _buildPiano, 1.30),
    ("epiano", "Electric piano", _buildPiano, 1.10),
    ("organ", "Organ", _buildOrgan, 0.95),
    ("churchorgan", "Church organ", _buildOrgan, 0.95),
    ("harpsichord", "Harpsichord", _buildPiano, 1.00),
    ("harmonium", "Harmonium", _buildHarmonium, 1.00),
    ("accordion", "Accordion", _buildHarmonium, 1.00),
    ("harmonica", "Harmonica", _buildSaxophone, 1.00),
    ("distguitar", "Distortion guitar", _buildElectricGuitar, 1.00),
    ("aguitar", "Acoustic guitar", _buildGuitar, 1.35),
    ("ukulele", "Ukulele", _buildGuitar, 1.20),
    ("eguitar", "Electric guitar", _buildElectricGuitar, 1.00),
    ("bassguitar", "Bass guitar", _buildBassGuitar, 1.00),
    ("harp", "Harp", _buildHarp, 1.00),
    ("sitar", "Sitar", _buildSitar, 1.15),
    ("santoor", "Santoor", _buildSantoor, 1.00),
    ("dantranh", "Dan tranh", _buildSantoor, 1.00),
    ("violin", "Violin", _buildViolin, 0.95),
    ("cello", "Cello", _buildCello, 1.00),
    ("strings", "String ensemble", _buildCello, 1.00),
    ("flute", "Flute", _buildFlute, 0.95),
    ("saxophone", "Saxophone", _buildSaxophone, 1.00),
    ("trumpet", "Trumpet", _buildTrumpet, 1.00),
    ("clarinet", "Clarinet", _buildSaxophone, 1.00),
    ("choir", "Choir", _buildCello, 1.00),
    ("choiraah", "Choir aah", _buildCello, 1.00),
    ("marimba", "Marimba", _buildMarimba, 1.00),
    ("xylophone", "Xylophone", _buildMarimba, 1.00),
    ("glockenspiel", "Glockenspiel", _buildMarimba, 0.90),
    ("vibraphone", "Vibraphone", _buildMarimba, 0.95),
    ("steelpan", "Steel pan", _buildMarimba, 1.00),
    ("balafon", "Balafon", _buildMarimba, 1.00),
    ("banjo", "Banjo", _buildGuitar, 1.10),
    ("pad", "Synth pad", _buildHarmonium, 1.00),
]

INSTRUMENTS = []
for _identifier, _name, _builder, _level in _SPEC:
    _entry = SAMPLE_MAP.get(_identifier) or {}
    INSTRUMENTS.append({
        "id": _identifier,
        "name": _name,
        "kind": _entry.get("kind") or "struck",
        "build": _builder,
        "level": _level,
        "transpose": _entry.get("transpose", 0),
        "release": _entry.get("release", 180),
        "samples": _entry.get("samples") or [],
    })

BY_ID = dict((item["id"], item) for item in INSTRUMENTS)

# Every note the key map can reach: C4 up to E6, two octaves and a bit.
NOTE_NAMES = [
    "C4", "Cs4", "D4", "Ds4", "E4", "F4", "Fs4", "G4", "Gs4", "A4", "As4", "B4",
    "C5", "Cs5", "D5", "Ds5", "E5", "F5", "Fs5", "G5", "Gs5", "A5", "As5", "B5",
    "C6", "Cs6", "D6", "Ds6", "E6",
]


def note_frequency(note):
    """Equal-tempered frequency for a note name such as C4 or Ds5."""
    name = note[0].upper()
    rest = note[1:]
    sharp = rest.startswith("s") or rest.startswith("#")
    if sharp:
        rest = rest[1:]
    midi = 12 * (int(rest) + 1) + _NOTE_OFFSETS[name] + (1 if sharp else 0)
    return 440.0 * (2.0 ** ((midi - 69) / 12.0))


def _finish(samples, loopStart, releaseMs, level=1.0, scale=None,
            crossfadeMs=None):
    """Close the loop seam, match the loudness, and pack the note to 16 bit.

    A held note goes round its loop for as long as the key is down, so the last
    sample of the loop has to lead back into the first one. That is done by
    blending the end of the loop into the sound that came just before the loop
    started: the note arrives back at its own beginning on the same part of the
    wave, and the join cannot be heard. A loop shorter than the crossfade is
    blended over as much of itself as there is.
    """
    if loopStart is not None:
        end = len(samples)
        milliseconds = XFADE * 1000.0 if crossfadeMs is None else float(crossfadeMs)
        fade = int(milliseconds * RATE / 1000.0)
        fade = min(fade, max(0, (end - loopStart) // 2), max(0, loopStart))
        if fade >= 64:
            for j in range(fade):
                weight = j / float(fade)
                samples[end - fade + j] = (
                    samples[end - fade + j] * (1.0 - weight)
                    + samples[loopStart - fade + j] * weight
                )

    total = len(samples)
    if scale is None:
        # How loud the note sounds sits between its attack and the sound it
        # settles into, so the first 400 ms is what every instrument is matched
        # on. Using only the attack would leave a held note far louder than a
        # plucked one.
        window = int(0.40 * RATE)
        if window > total:
            window = total
        energy = 0.0
        peak = 0.0
        for i in range(window):
            value = samples[i]
            energy += value * value
        for value in samples:
            if value > peak:
                peak = value
            elif -value > peak:
                peak = -value
        loudest = math.sqrt(energy / window) if window else 0.0
        scale = level
        if loudest > 1e-9:
            scale = level * TARGET_LOUDNESS / loudest
        if peak > 1e-9 and peak * scale > PEAK_CAP:
            scale = PEAK_CAP / peak

    if scale != 1.0:
        samples = [value * scale for value in samples]

    if loopStart is None:
        # a decaying note ends by itself; ease the very end down so it cannot click
        fade = int(0.10 * RATE)
        if fade < total:
            for j in range(fade):
                samples[total - fade + j] *= (fade - j) / float(fade)

    pcm = array.array("h", bytes(2 * total))
    for i in range(total):
        value = int(samples[i] * 32767.0)
        if value > 32767:
            value = 32767
        elif value < -32767:
            value = -32767
        pcm[i] = value
    return pcm, loopStart, releaseMs, scale


def render_note(instrument, note):
    """Render one note, in full.

    This is the only way a note is ever made. There is no short version and no
    reduced version: whether the background thread works the note out ahead of
    time or a key press has to have it at once, it is the same whole note.

    A recorded note is used whenever the instrument has one. The synthesis
    behind it is only reached if a sample cannot be read.
    """
    if instrument.get("samples"):
        try:
            entry = _renderSampled(instrument, note)
        except Exception:
            entry = None
        if entry is not None:
            return entry
    frequency = note_frequency(note) * (2.0 ** (instrument.get("transpose", 0) / 12.0))
    samples, loopStart, releaseMs = instrument["build"](frequency)
    return _finish(samples, loopStart, releaseMs, instrument.get("level", 1.0))
def _warm_order():
    """Middle notes first, so the notes most likely to be played come first."""
    def distance(note):
        return abs(note_frequency(note) - 523.25)
    return sorted(NOTE_NAMES, key=distance)


WARM_ORDER = _warm_order()

#: Called to ask whether a note is sounding right now, so that reading the
#: recordings in the background never competes with the audio.
sounding_hook = None

# Windows thread priorities, so reading a recording can never push the audio
# aside. It is the one job that runs for a while, so it sits at the lowest
# priority Windows offers.
_BELOW_NORMAL = -1
_LOWEST = -2


def _setLowPriority():
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentThread.restype = ctypes.c_void_p
        kernel32.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
        kernel32.SetThreadPriority.restype = ctypes.c_int
        kernel32.SetThreadPriority(kernel32.GetCurrentThread(), _LOWEST)
    except Exception:
        pass


def _setSwitchInterval(seconds):
    """How long one Python thread may hold the interpreter before handing over."""
    try:
        previous = sys.getswitchinterval()
        sys.setswitchinterval(seconds)
        return previous
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Reading the recordings
# ---------------------------------------------------------------------------
# A note is played straight out of its recording: the mixer reads the file at
# the rate the note needs, so nothing has to be worked out before a key can
# sound. All that is left to do ahead of time is read the files, which takes
# about a hundredth of a second for an instrument and happens in the
# background as soon as the add-on loads.

#: A real pause between one instrument and the next, so the audio always has
#: the processor when it wants it.
IDLE_PAUSE = 0.12
#: After the device has run dry, wait this long before reading anything else.
UNDERRUN_PAUSE = 1.0

_decodeLock = threading.Lock()
#: Instrument ids whose recordings are all in memory.
_decoded = set()
_prewarmThread = None


def _decodeInstrument(instrumentId):
    """Read every recording of one instrument into memory."""
    instrument = BY_ID.get(instrumentId)
    if instrument is None:
        return False
    samples = instrument.get("samples") or []
    ok = True
    for item in samples:
        if _sampleFrames(item["file"]) is None:
            ok = False
    with _decodeLock:
        _decoded.add(instrumentId)
    if not ok and samples:
        _problem(
            "some recordings for %s could not be read, so those notes are "
            "played by the built-in voice" % (instrument.get("name", instrumentId),)
        )
    return ok


def isDecoded(instrumentId):
    with _decodeLock:
        return instrumentId in _decoded


def _prewarmWork(order):
    """Read every instrument's recordings, one at a time, while nothing plays."""
    _setLowPriority()
    previous = _setSwitchInterval(0.001)
    try:
        for instrumentId in order:
            hook = sounding_hook
            if hook is not None:
                try:
                    while hook():
                        time.sleep(IDLE_PAUSE)
                except Exception:
                    pass
            try:
                _decodeInstrument(instrumentId)
            except Exception as error:
                _problem(
                    "the recordings for %s could not be read (%s: %s)"
                    % (instrumentId, type(error).__name__, error)
                )
            time.sleep(IDLE_PAUSE)
    finally:
        if previous is not None:
            _setSwitchInterval(previous)


def prewarm(order=None):
    """Read every instrument's recordings in the background, while NVDA is idle.

    Nothing about the keyboard waits for this. It is what makes opening the
    instrument list instant: by the time the list is open the recordings are
    already in memory, so a note can start the moment a key goes down.
    """
    global _prewarmThread
    with _decodeLock:
        if _prewarmThread is not None and _prewarmThread.is_alive():
            return _prewarmThread
        todo = [item["id"] for item in INSTRUMENTS if item["id"] not in _decoded]
        if order:
            first = [i for i in order if i in BY_ID]
            todo = first + [i for i in todo if i not in first]
        if not todo:
            return None
        thread = threading.Thread(
            target=_prewarmWork, args=(todo,), name="musicalKeyboard prepare"
        )
        thread.daemon = True
        _prewarmThread = thread
    thread.start()
    return thread


def nearest_zone(instrument, midi):
    """The recording that plays this note best, and how far it has to be moved."""
    samples = instrument.get("samples") or []
    best = None
    for item in samples:
        distance = abs(item["root"] - midi)
        if best is None or distance < best[0]:
            best = (distance, item)
    return best[1] if best else None


# ---------------------------------------------------------------------------
# The engine
# ---------------------------------------------------------------------------


class Engine(object):
    """Plays every note out of its recording, and keeps the recordings ready.

    There is nothing to work out before a note can sound: the mixer reads the
    recording at the rate the note needs, so a key press is heard at once
    whatever instrument is chosen and whatever else is going on.
    """

    def __init__(self, output=None, maxCached=None, maxBytes=None):
        self.output = output
        self.lastError = ""
        #: Counted so a test can prove what the key press path did.
        self.fullRenders = 0
        self.onTheSpotRenders = 0
        self.idleWaits = 0
        self.warmCallback = None

    def set_output(self, output):
        self.output = output
        global sounding_hook
        sounding_hook = self._busy

    # ------------------------------------------------------------ readiness

    def isWarm(self, instrumentId):
        return isDecoded(instrumentId)

    def allWarm(self):
        return all(isDecoded(item["id"]) for item in INSTRUMENTS)

    def readyCount(self):
        with _decodeLock:
            return len(_decoded), len(INSTRUMENTS)

    def prepare(self, instrumentId):
        """Have this instrument's recordings in memory, and say whether it is ready.

        Reading them takes about a hundredth of a second, and they are usually
        already there because they were read in the background at load. Either
        way nothing is worked out per note, so a key press never waits.
        """
        if instrumentId not in BY_ID:
            return True
        if isDecoded(instrumentId):
            return True
        try:
            _decodeInstrument(instrumentId)
        except Exception as error:
            self.lastError = "could not read the recordings: %s" % (error,)
        return True

    def warm(self, instrumentId):
        self.prepare(instrumentId)

    def warm_all(self, priority=None):
        prewarm([priority] if priority else None)

    def bytesReady(self):
        with _sampleLock:
            return sum(len(item) * 2 for item in _sampleFiles.values() if item)

    # -------------------------------------------------------------- playing

    def _busy(self):
        """True while a note is sounding, so the audio has the processor."""
        mixer = getattr(self.output, "mixer", None)
        if mixer is None:
            return False
        try:
            sounding = getattr(mixer, "sounding", None)
            if sounding is not None:
                return bool(sounding())
            return bool(mixer.active())
        except Exception:
            return False

    def _underruns(self):
        getter = getattr(self.output, "stats", None)
        if getter is None:
            return 0
        try:
            return int(getter().get("underruns", 0))
        except Exception:
            return 0

    def note(self, instrumentId, note):
        """The built-in voice for one note, used only if a recording is missing."""
        instrument = BY_ID.get(instrumentId)
        if instrument is None:
            return None
        try:
            entry = render_note(instrument, note)
            self.fullRenders += 1
            return entry
        except MemoryError:
            self.lastError = "not enough memory to make this note"
        except Exception as error:
            self.lastError = "render failed: %s" % (error,)
        return None

    def play_tone(self, note, gain=1.0):
        """One note through NVDA's own tone generator.

        This is how the first version of the keyboard played: NVDA makes the
        tone, so there is nothing to mix and no recording to read. The
        generator sounds one tone and stops, so a note lasts its own length
        whatever the key does, and the newest tone replaces the one before it.
        """
        try:
            import tones
        except Exception:
            self.lastError = "this NVDA has no tone generator"
            return None
        hz = note_frequency(note)
        if hz <= 0:
            return None
        level = int(max(0, min(100, round(100.0 * float(gain)))))
        try:
            tones.beep(int(round(hz)), TONE_LENGTH, level, level, True)
        except TypeError:
            # an older NVDA takes fewer arguments
            try:
                tones.beep(int(round(hz)), TONE_LENGTH)
            except Exception as error:
                self.lastError = "the tone generator refused the note: %s" % (error,)
        except Exception as error:
            self.lastError = "the tone generator refused the note: %s" % (error,)
        return None

    def play_note(self, instrumentId, note, gain=1.0):
        """Start a note and return the voice, so it can be released later.

        `gain` is the balance of a layered instrument: the layer is the same
        recording, played a little quieter under the main one.
        """
        if self.output is None:
            return None
        instrument = BY_ID.get(instrumentId)
        if instrument is None:
            return None
        if instrument.get("kind") == "tone":
            return self.play_tone(note, gain)
        midi = note_number(note) + int(instrument.get("transpose", 0))
        zone = nearest_zone(instrument, midi)
        if zone is not None:
            data = _sampleFrames(zone["file"])
            if data:
                ratio = 2.0 ** ((midi - zone["root"]) / 12.0)
                # the recordings are kept at 32 kHz, so a file is stepped
                # through more slowly than the mixer runs
                fileRate = _sampleRate(zone["file"])
                if fileRate and fileRate != RATE:
                    ratio *= float(fileRate) / float(RATE)
                detune = zone.get("detune") or 0
                if detune:
                    ratio *= 2.0 ** (-float(detune) / 1200.0)
                gain = float(zone.get("gain", 1.0)) * float(
                    instrument.get("level", 1.0)
                ) * float(gain)
                loopStart = zone.get("loopStart") or None
                loopEnd = zone.get("loopEnd") or None
                if not loopStart or not loopEnd or loopEnd <= loopStart:
                    loopStart = None
                    loopEnd = None
                try:
                    return self.output.play_zone(
                        data,
                        ratio,
                        gain,
                        loopStart,
                        loopEnd,
                        instrument.get("release", 180),
                        key=(instrumentId, note),
                        loopDecay=float(zone.get("loopDecay", 1.0)),
                    )
                except Exception as error:
                    self.lastError = "the note could not be played: %s" % (error,)
                    return None
        # no recording could be read: the built-in voice still makes a sound
        entry = self.note(instrumentId, note)
        self.onTheSpotRenders += 1
        if entry is None:
            return None
        pcm, loopStart, releaseMs = entry[0], entry[1], entry[2]
        return self.output.play(
            pcm, gain=1.0, loopStart=loopStart, releaseMs=releaseMs,
            key=(instrumentId, note),
        )

    def release(self, voice):
        """Let go of a note: its own damper, then silence."""
        if voice is None or self.output is None:
            return False
        try:
            return self.output.release(voice)
        except Exception:
            return False

    def stop(self):
        if self.output is not None:
            try:
                self.output.stop_all()
            except Exception:
                pass


