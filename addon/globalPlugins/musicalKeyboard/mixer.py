# -*- coding: utf-8 -*-
"""Musical Keyboard: polyphonic output.

Two ways to play, tried in order:

1. One NVDA audio stream (nvwave.WavePlayer) fed by a small Python mixer. This
   is the same class NVDA's own tone generator uses, so it is the path that is
   known to work inside a packaged add-on, and it keeps every note overlapping
   so chords sound properly.
2. If that stream cannot be opened, the Windows multimedia player (winmm)
   playing a WAV rendered in memory and written to a temporary file. It plays
   one sound at a time, but it is a second, independent way to make sound.

The audio stream is fed by two threads, and neither of them is the thread that
makes notes:

* the mixing thread turns the sounding notes into blocks of audio and keeps a
  comfortable lead of them queued;
* the audio thread takes the oldest block and hands it to the device. It never
  mixes, never waits for a note to be prepared, and never sleeps on a timer, so
  nothing that happens elsewhere can leave the device without audio.

A device that runs dry does not go quiet: it repeats or drops samples, which is
heard as a buzz on every note. Keeping a lead in front of it, and counting the
times it ever runs dry, is the whole point of the split.

The audio thread is also what sets the delay. Windows hands the player a buffer
of several hundred milliseconds and accepts audio into it until it is half
full, so handing over blocks as fast as they are made would put a fifth of a
second of sound in front of every note. Instead the audio thread counts the
audio it has given the device and how long ago it started, and hands over the
next block only when the device is down to a few milliseconds of sound. The
lead then sits in the queue, where it is known, and not in the device, where it
is not.

A voice can loop inside its own note, which is how a held note keeps sounding,
and it can be let go, which fades it out over the time its instrument needs.

Nothing is bundled: no WAV files ship with the add-on.

Author: Pawan Kumar.
"""

import array
import collections
import math
import os
import struct
import tempfile
import threading
import time

RATE = 44100
# A block of audio. 256 samples is 5.8 ms: short enough that a note starts
# almost at once, long enough that the work for one block is a fraction of the
# time the block lasts.
BLOCK = 256
BLOCK_SECONDS = BLOCK / float(RATE)
# How much audio is kept queued in front of the audio thread. This is the
# margin that absorbs a slow moment: a note being worked out, the screen reader
# speaking, a busy processor. Seven blocks is 41 ms, which is as much delay as
# a player can feel and still enough margin to ride out a slow moment.
LEAD_MS = 41.0
LEAD_BLOCKS = max(3, int(round(LEAD_MS / 1000.0 / BLOCK_SECONDS)))
# How much audio the device itself is allowed to hold. Three blocks is 17 ms.
# It is raised for a while after the device runs dry and lowered again once it
# has played without a gap, so a slow machine settles where it needs to be.
PADDING_MS = 24.0
PADDING_MAX_MS = 40.0
PADDING_STEP = 1
MAX_VOICES = 24

# Reverb tail kept running after the last note ends, so a chord does not stop
# dead in the middle of its own room. A third of a second.
TAIL_BLOCKS = max(1, int(round(0.35 / BLOCK_SECONDS)))

# A block of silence, handed to the device in the rare case that the mixing
# thread has not kept up. Silence is always better than a repeated sample.
SILENCE = b"\x00" * (BLOCK * 2)

# How long the audio thread waits for the next block before deciding the device
# has run dry. Long enough that a block is normally handed over at once, short
# enough that the device is never left waiting.
STARVE_WAIT = 0.02


#: Where the limiter starts to bend, and how far it has to go before it is at
#: the ceiling. Set high enough that one note at full level passes untouched;
#: a chord runs into it, which is what it is there for.
LIMIT_AT = 27850.0
LIMIT_KNEE = 32767.0 - LIMIT_AT


def _limit(value):
    """Keep a mixed sample inside 16 bit range without a hard clipping edge.

    Below the threshold nothing is touched; above it the signal is bent
    smoothly towards the ceiling, and the bend starts where the untouched
    signal ends so there is no step in the waveform.
    """
    if -LIMIT_AT < value < LIMIT_AT:
        return value
    if value > 0.0:
        return LIMIT_AT + LIMIT_KNEE * math.tanh((value - LIMIT_AT) / LIMIT_KNEE)
    return -LIMIT_AT - LIMIT_KNEE * math.tanh((-value - LIMIT_AT) / LIMIT_KNEE)


# Windows thread priorities. The mixing and audio threads are lifted above
# normal and the note rendering thread is dropped below it, so a note being
# worked out in the background can never push the audio aside.
_ABOVE_NORMAL = 1
_BELOW_NORMAL = -1
_LOWEST = -2


def _setPriority(level):
    """Ask Windows to favour this thread. Harmless where it is not possible."""
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentThread.restype = ctypes.c_void_p
        kernel32.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
        kernel32.SetThreadPriority.restype = ctypes.c_int
        kernel32.SetThreadPriority(kernel32.GetCurrentThread(), int(level))
    except Exception:
        pass


#: How many outputs are using the fine timer. Windows keeps the raised
#: resolution until the last of them has handed it back.
_timerUsers = 0
_timerLock = threading.Lock()


def _raiseTimerResolution():
    """Ask Windows for a 1 ms timer while the keyboard is open.

    Windows rounds every wait up to its timer tick, which is 15.6 ms unless
    something asks for better. On a lead of a few milliseconds that rounding is
    the difference between a note and a gap, so the resolution is raised when
    the output opens and handed back when it closes.
    """
    global _timerUsers
    with _timerLock:
        _timerUsers += 1
        if _timerUsers > 1:
            return True
        try:
            import ctypes

            return ctypes.windll.winmm.timeBeginPeriod(1) == 0
        except Exception:
            return False


def _restoreTimerResolution():
    """Hand back the timer resolution raised by `_raiseTimerResolution`."""
    global _timerUsers
    with _timerLock:
        if _timerUsers <= 0:
            return
        _timerUsers -= 1
        if _timerUsers:
            return
        try:
            import ctypes

            ctypes.windll.winmm.timeEndPeriod(1)
        except Exception:
            pass


class _Pacer(object):
    """Wait an exact number of seconds.

    A Windows waitable timer counts in units of 100 nanoseconds and does not
    round a wait up to the system tick, so the audio thread can hand over a
    block every 5.8 ms without drifting. Where there is no such timer, or it
    cannot be made, an ordinary sleep is used with the timer resolution raised.
    """

    def __init__(self):
        self._handle = None
        self._kernel32 = None
        try:
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.windll.kernel32
            kernel32.CreateWaitableTimerW.restype = wintypes.HANDLE
            kernel32.CreateWaitableTimerW.argtypes = [
                ctypes.c_void_p,
                wintypes.BOOL,
                wintypes.LPCWSTR,
            ]
            handle = kernel32.CreateWaitableTimerW(None, False, None)
            if not handle:
                raise OSError("no waitable timer")
            kernel32.SetWaitableTimer.argtypes = [
                wintypes.HANDLE,
                ctypes.POINTER(ctypes.c_longlong),
                ctypes.c_long,
                ctypes.c_void_p,
                ctypes.c_void_p,
                wintypes.BOOL,
            ]
            kernel32.SetWaitableTimer.restype = wintypes.BOOL
            kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            kernel32.WaitForSingleObject.restype = wintypes.DWORD
            kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            self._handle = handle
            self._kernel32 = kernel32
        except Exception:
            self._handle = None

    @property
    def available(self):
        return self._handle is not None

    def wait(self, seconds):
        """Sleep for `seconds`, as exactly as the system allows."""
        if seconds is None or seconds <= 0:
            return
        if self._handle is None:
            time.sleep(seconds)
            return
        try:
            import ctypes

            # negative: a relative wait, in units of 100 nanoseconds
            due = ctypes.c_longlong(-int(seconds * 10000000.0))
            if not self._kernel32.SetWaitableTimer(
                self._handle, ctypes.byref(due), 0, None, None, False
            ):
                time.sleep(seconds)
                return
            self._kernel32.WaitForSingleObject(self._handle, 0xFFFFFFFF)
        except Exception:
            time.sleep(seconds)

    def close(self):
        if self._handle is None:
            return
        try:
            self._kernel32.CloseHandle(self._handle)
        except Exception:
            pass
        self._handle = None


class Room(object):
    """A short room: three damped combs feeding two allpasses."""

    def __init__(self, rate=RATE):
        self.combs = []
        for milliseconds, feedback in ((29.7, 0.76), (37.1, 0.74), (41.1, 0.72)):
            size = max(1, int(rate * milliseconds / 1000.0))
            self.combs.append([size, [0.0] * size, 0, feedback])
        self.allpasses = []
        for milliseconds, gain in ((5.0, 0.5), (1.7, 0.5)):
            size = max(1, int(rate * milliseconds / 1000.0))
            self.allpasses.append([size, [0.0] * size, 0, gain])
        self.wet = 0.22
        self.low = 0.0
        self.lowCoefficient = 0.35

    def process(self, block):
        count = len(block)
        if count == 0:
            return []
        c1Size, c1, c1Pos, c1Feedback = self.combs[0]
        c2Size, c2, c2Pos, c2Feedback = self.combs[1]
        c3Size, c3, c3Pos, c3Feedback = self.combs[2]
        a1Size, a1, a1Pos, a1Gain = self.allpasses[0]
        a2Size, a2, a2Pos, a2Gain = self.allpasses[1]
        out = [0.0] * count
        low = self.low
        coefficient = self.lowCoefficient
        wet = self.wet
        for i in range(count):
            value = block[i] * wet
            low += coefficient * (value - low)
            value = low
            y1 = c1[c1Pos]
            c1[c1Pos] = value + y1 * c1Feedback
            c1Pos += 1
            if c1Pos >= c1Size:
                c1Pos = 0
            y2 = c2[c2Pos]
            c2[c2Pos] = value + y2 * c2Feedback
            c2Pos += 1
            if c2Pos >= c2Size:
                c2Pos = 0
            y3 = c3[c3Pos]
            c3[c3Pos] = value + y3 * c3Feedback
            c3Pos += 1
            if c3Pos >= c3Size:
                c3Pos = 0
            mixed = (y1 + y2 + y3) * 0.33
            d1 = a1[a1Pos]
            v1 = mixed + a1Gain * d1
            a1[a1Pos] = v1
            a1Pos += 1
            if a1Pos >= a1Size:
                a1Pos = 0
            y4 = d1 - a1Gain * v1
            d2 = a2[a2Pos]
            v2 = y4 + a2Gain * d2
            a2[a2Pos] = v2
            a2Pos += 1
            if a2Pos >= a2Size:
                a2Pos = 0
            out[i] = d2 - a2Gain * v2
        self.combs[0][2] = c1Pos
        self.combs[1][2] = c2Pos
        self.combs[2][2] = c3Pos
        self.allpasses[0][2] = a1Pos
        self.allpasses[1][2] = a2Pos
        self.low = low
        return out


class Voice(object):
    """One note being played, read out of a recording at its own pitch.

    A voice knows the recording, where in it the note has reached, and how much
    of the recording to step through for every sample it gives out. A note that
    was not recorded is made by reading the nearest recording a little faster
    or slower, which is how a sampler tunes a note; the loop points then carry
    it for as long as the key is held.
    """

    __slots__ = ("data", "pos", "gain", "rate", "loopStart", "loopEnd",
                 "releaseFrames", "fadeLeft", "fadeTotal", "decay", "loopDecay",
                 "done", "ident")

    def __init__(self, data, gain, loopStart, releaseFrames, ident,
                 rate=1.0, loopEnd=None, decay=1.0, loopDecay=1.0):
        self.data = data
        self.pos = 0.0
        self.gain = gain
        self.rate = rate
        self.loopStart = loopStart
        self.loopEnd = loopEnd if loopEnd is not None else len(data)
        self.releaseFrames = max(1, int(releaseFrames))
        self.fadeLeft = 0
        self.fadeTotal = 0
        self.decay = decay
        #: What is left of the level after one more time round the loop. A
        #: struck note that rings needs this: the loop carries the sound on
        #: after the recording has died away, so it has to die away too.
        self.loopDecay = loopDecay
        self.done = False
        self.ident = ident

    @property
    def held(self):
        """True while the note is still ringing without a fade."""
        return not self.done and self.fadeTotal == 0

    def pull(self, count, mix):
        """Add the next `count` samples of this note into `mix`.

        The recording is read between its samples when the note is not at the
        recording's own pitch, so a note is in tune rather than a semitone
        away. A note with loop points carries on from the loop start when it
        reaches the loop end, which is seamless because the loop points were
        chosen where the recording meets itself in phase.
        """
        data = self.data
        end = len(data) - 1
        pos = self.pos
        rate = self.rate
        loopStart = self.loopStart
        loopEnd = self.loopEnd
        gain = self.gain
        loopDecay = self.loopDecay
        fade = self.fadeLeft
        total = self.fadeTotal
        decay = self.decay
        limit = end if loopStart is None else min(end, loopEnd - 1)
        made = 0
        while made < count:
            if pos >= limit:
                if loopStart is None:
                    self.done = True
                    break
                pos -= (loopEnd - loopStart)
                if pos < 0:
                    pos = 0.0
                if loopDecay != 1.0:
                    gain *= loopDecay
            base = int(pos)
            frac = pos - base
            if rate == 1.0:
                value = data[base]
            else:
                first = data[base]
                value = first + (data[base + 1] - first) * frac
            if total:
                value *= fade / total
                fade -= 1.0
                if fade < 0.0:
                    fade = 0.0
            if decay != 1.0:
                value *= gain
                gain *= decay
            elif gain != 1.0:
                value *= gain
            mix[made] += value
            made += 1
            pos += rate
        self.pos = pos
        self.fadeLeft = fade
        self.gain = gain
        return made


class Mixer(object):
    """Mixes the sounding notes and puts them in a room. No audio device here."""

    def __init__(self, rate=RATE, maxVoices=MAX_VOICES):
        self.rate = rate
        self.maxVoices = maxVoices
        self.room = Room(rate)
        # The recordings are levelled so that one note sits comfortably loud;
        # the master is the last few decibels on top of that.
        self.master = 0.90
        self._lock = threading.Lock()
        self._voices = []
        self._ident = 0
        self._tail = 0
        self._closed = False

    # ------------------------------------------------------------- voices

    def add(self, pcm, gain=1.0, loopStart=None, releaseMs=120.0):
        """A whole sound already worked out, played at its own pitch."""
        return self.add_zone(pcm, 1.0, gain, loopStart, None, releaseMs)

    def add_zone(self, data, rate=1.0, gain=1.0, loopStart=None, loopEnd=None,
                 releaseMs=120.0, decay=1.0, loopDecay=1.0):
        """A recording, read at `rate` samples of the file per sample out."""
        with self._lock:
            self._ident += 1
            voice = Voice(data, float(gain), loopStart,
                          self.rate * float(releaseMs) / 1000.0, self._ident,
                          rate=float(rate), loopEnd=loopEnd, decay=float(decay),
                          loopDecay=float(loopDecay))
            if len(self._voices) >= self.maxVoices:
                self._voices.pop(0)
            self._voices.append(voice)
            self._tail = TAIL_BLOCKS
            return voice

    def release(self, voice):
        """Let a note go: it fades over the time its instrument asks for."""
        if voice is None:
            return False
        with self._lock:
            if voice.done or voice.fadeTotal:
                return bool(voice.fadeTotal)
            voice.fadeTotal = voice.releaseFrames
            voice.fadeLeft = voice.fadeTotal
            return True

    def active(self):
        with self._lock:
            return bool(self._voices) or self._tail > 0

    def stop(self):
        with self._lock:
            self._voices = []
            self._tail = 0

    def close(self):
        with self._lock:
            self._closed = True
            self._voices = []
            self._tail = 0

    def sounding(self):
        with self._lock:
            return len(self._voices)

    # -------------------------------------------------------------- mixing

    def mix(self, count=BLOCK):
        """One block of audio as 16 bit little endian bytes.

        Only the summing of the voices holds the lock; the room and the limiter
        run outside it, so a key press adding a voice never waits for them.
        """
        with self._lock:
            voices = list(self._voices)
            mixed = [0.0] * count
            for voice in voices:
                if voice.fadeTotal and voice.fadeLeft <= 0:
                    voice.done = True
                    continue
                voice.pull(count, mixed)
            self._voices = [voice for voice in self._voices if not voice.done]
            if self._voices:
                self._tail = TAIL_BLOCKS
            elif self._tail > 0:
                self._tail -= 1

        room = self.room.process(mixed)
        master = self.master
        pcm = array.array("h", bytes(2 * count))
        for i in range(count):
            value = (mixed[i] + room[i]) * master
            value = _limit(value)
            if value > 32767.0:
                value = 32767.0
            elif value < -32767.0:
                value = -32767.0
            pcm[i] = int(value)
        return pcm.tobytes()


class Output(object):
    """One NVDA audio stream, with the mixer in front of it.

    The device is never fed from the thread that mixes, and the mixing thread is
    never the thread that makes notes. Each does one job, so a slow note cannot
    become a gap in the sound.
    """

    name = "nvda"

    def __init__(self, rate=RATE, maxVoices=MAX_VOICES):
        self.rate = rate
        self.mixer = Mixer(rate, maxVoices)
        self.error = ""
        self._lock = threading.Lock()
        self._queue = collections.deque()
        self._ready = threading.Condition()
        self._mixThread = None
        self._feedThread = None
        self._closed = False
        self._player = None
        #: Counted so a report can say whether the device ever ran dry.
        self.blocksMixed = 0
        self.blocksFed = 0
        self.underruns = 0
        #: Wakes that came later than one block. Harmless while the device is
        #: still fed; counted so a slow machine can be seen in the log.
        self.lateFeeds = 0
        self.feedErrors = 0
        self.deepestQueue = 0
        self.worstMix = 0.0
        #: How much audio the device was holding, in milliseconds, the last
        #: time the audio thread looked. The lead is the queue plus this.
        self.paddingMs = 0.0
        self.paddingTarget = PADDING_MS
        self._lastUnderrun = 0.0
        self._pacer = _Pacer()
        self._timerRaised = _raiseTimerResolution()
        self._open()

    # ------------------------------------------------------------- opening

    def _open(self):
        try:
            import nvwave
        except Exception as error:
            self.error = "NVDA audio module unavailable (%s)" % (error,)
            return
        device = ""
        try:
            import config
            device = config.conf["audio"]["outputDevice"] or ""
        except Exception:
            device = ""
        purpose = getattr(getattr(nvwave, "AudioPurpose", None), "SOUNDS", None)
        attempts = []
        if purpose is not None:
            attempts.append(
                lambda: nvwave.WavePlayer(
                    channels=1,
                    samplesPerSec=self.rate,
                    bitsPerSample=16,
                    outputDevice=device,
                    wantDucking=False,
                    purpose=purpose,
                )
            )
        attempts.append(
            lambda: nvwave.WavePlayer(
                channels=1,
                samplesPerSec=self.rate,
                bitsPerSample=16,
                outputDevice=device,
                wantDucking=False,
            )
        )
        attempts.append(lambda: nvwave.WavePlayer(1, self.rate, 16))
        problem = ""
        for attempt in attempts:
            try:
                self._player = attempt()
            except Exception as error:
                problem = "%s: %s" % (type(error).__name__, error)
                self._player = None
                continue
            break
        if self._player is None:
            self.error = "audio device could not be opened (%s)" % (problem or "unknown error",)

    @property
    def available(self):
        return self._player is not None and not self._closed

    def stats(self):
        """What the audio path has done, so a problem can be named."""
        with self._ready:
            queued = len(self._queue)
        return {
            "blocksMixed": self.blocksMixed,
            "blocksFed": self.blocksFed,
            "underruns": self.underruns,
            "lateFeeds": self.lateFeeds,
            "feedErrors": self.feedErrors,
            "queued": queued,
            "leadMs": round(queued * BLOCK_SECONDS * 1000.0, 1),
            "paddingMs": round(self.paddingMs, 1),
            "paddingTargetMs": round(self.paddingTarget, 1),
            "totalMs": round(queued * BLOCK_SECONDS * 1000.0 + self.paddingMs, 1),
            "deepestQueue": self.deepestQueue,
            "worstMixMs": round(self.worstMix * 1000.0, 2),
            "blockMs": round(BLOCK_SECONDS * 1000.0, 2),
        }

    # ------------------------------------------------------------- playing

    def play(self, pcm, gain=1.0, loopStart=None, releaseMs=120.0, key=None):
        """Queue one sound. Returns the voice, or None if it could not play."""
        if not self.available or not pcm:
            return None
        voice = self.mixer.add(pcm, gain, loopStart, releaseMs)
        with self._lock:
            if self._closed:
                return None
            self._startLocked()
        # Wake the two threads at once. They rest while the keyboard is quiet,
        # and a note has to be heard the moment the key goes down, not when a
        # timeout happens to run out.
        with self._ready:
            self._ready.notify_all()
        return voice

    def play_zone(self, data, rate=1.0, gain=1.0, loopStart=None, loopEnd=None,
                  releaseMs=120.0, key=None, loopDecay=1.0):
        """Queue one recorded note. Returns the voice, or None."""
        if not self.available or not data:
            return None
        voice = self.mixer.add_zone(
            data, rate, gain, loopStart, loopEnd, releaseMs, loopDecay=loopDecay
        )
        with self._lock:
            if self._closed:
                return None
            self._startLocked()
        with self._ready:
            self._ready.notify_all()
        return voice

    def _startLocked(self):
        """Start both worker threads if they are not running. Lock held."""
        if self._closed or self._player is None:
            return
        if self._mixThread is None or not self._mixThread.is_alive():
            thread = threading.Thread(target=self._mixLoop, name="musicalKeyboard mixer")
            thread.daemon = True
            self._mixThread = thread
            thread.start()
        if self._feedThread is None or not self._feedThread.is_alive():
            thread = threading.Thread(target=self._feedLoop, name="musicalKeyboard audio")
            thread.daemon = True
            self._feedThread = thread
            thread.start()

    def release(self, voice):
        return self.mixer.release(voice)

    # -------------------------------------------------------------- threads

    def _mixLoop(self):
        """Turn the sounding notes into blocks and keep a lead of them queued.

        This thread does not touch the device at all. It works while there is
        less than the full lead queued and waits otherwise, so it costs nothing
        when the queue is healthy and the device always has sound waiting.
        """
        _setPriority(_ABOVE_NORMAL)
        while True:
            with self._ready:
                while not self._closed and len(self._queue) >= LEAD_BLOCKS:
                    self._ready.wait(0.25)
                if self._closed:
                    return
                if not self.mixer.active():
                    # Nothing is sounding and nothing is queued: rest until a
                    # key press starts a note.
                    self._ready.wait(0.25)
                    continue
            started = time.monotonic()
            try:
                block = self.mixer.mix(BLOCK)
            except Exception:
                block = SILENCE
            cost = time.monotonic() - started
            self.blocksMixed += 1
            if cost > self.worstMix:
                self.worstMix = cost
            with self._ready:
                if self._closed:
                    return
                self._queue.append(block)
                if len(self._queue) > self.deepestQueue:
                    self.deepestQueue = len(self._queue)
                self._ready.notify_all()

    def _feedLoop(self):
        """Hand the device one block at a time, at the rate the device plays.

        The device is never given more than a few milliseconds of audio. It is
        fed when it is nearly out, not when it has room: handing over blocks as
        fast as they are made fills its half-buffer, and that half-buffer is
        the delay between pressing a key and hearing the note.

        The pace comes from counting what has been handed over against how long
        it is since the first block: a block is due every 5.8 ms, and the wait
        for the next one is measured with a waitable timer rather than a sleep
        rounded up to the system tick. The queue in front of this thread holds
        the lead, so a block that is late to be made is still heard on time.
        """
        _setPriority(_ABOVE_NORMAL)
        start = None
        fed = 0.0
        padding = self.paddingTarget / 1000.0
        cleanRuns = 0
        while True:
            block = None
            starved = False
            with self._ready:
                while True:
                    if self._closed:
                        return
                    if start is not None:
                        ahead = fed - (time.monotonic() - start)
                        self.paddingMs = max(0.0, ahead) * 1000.0
                        if ahead < -BLOCK_SECONDS:
                            # The device has played more than it was given, so
                            # it has been playing silence: it ran dry. Count it
                            # once, give the device a little more room, and
                            # take the clock from what it is holding now, which
                            # is nothing.
                            now = time.monotonic()
                            if now - self._lastUnderrun > 0.05:
                                self._lastUnderrun = now
                                self.lateFeeds += 1
                            if self.paddingTarget < PADDING_MAX_MS:
                                self.paddingTarget = min(
                                    PADDING_MAX_MS, self.paddingTarget + PADDING_STEP
                                )
                                padding = self.paddingTarget / 1000.0
                            start = time.monotonic() - fed
                            ahead = 0.0
                            cleanRuns = 0
                        if ahead > padding:
                            # The device has enough for now. The wait ends
                            # early if a note arrives or the queue changes.
                            self._ready.wait(min(ahead - padding, 0.05))
                            continue
                    if self._queue:
                        block = self._queue.popleft()
                        # the mixing thread was waiting for room: let it fill
                        self._ready.notify_all()
                        break
                    if not self.mixer.active():
                        # The last note has finished playing: rest until the
                        # next key press starts a note.
                        self._ready.wait(0.25)
                        if not self._queue and not self.mixer.active():
                            start = None
                            fed = 0.0
                            self.paddingMs = 0.0
                        continue
                    # Audio should be playing but nothing is made yet. Give the
                    # mixing thread a moment; if it still has nothing, the
                    # device would go dry and that is counted.
                    if not self._ready.wait(STARVE_WAIT):
                        starved = True
                        break
            if block is None:
                if starved:
                    self.underruns += 1
                    # Give the device a little more room to play with, so the
                    # next slow moment is absorbed rather than heard.
                    if self.paddingTarget < PADDING_MAX_MS:
                        self.paddingTarget = min(
                            PADDING_MAX_MS, self.paddingTarget + PADDING_STEP
                        )
                        padding = self.paddingTarget / 1000.0
                    cleanRuns = 0
                block = SILENCE
            if start is None:
                start = time.monotonic()
                fed = 0.0
            fed += BLOCK_SECONDS
            try:
                self._player.feed(block)
                self.blocksFed += 1
            except Exception:
                self.feedErrors += 1
                start = None
                fed = 0.0
                time.sleep(0.01)
                continue
            cleanRuns += 1
            if cleanRuns >= 600 and self.paddingTarget > PADDING_MS:
                # A few seconds without a gap: take back a millisecond of the
                # extra room, so the delay settles as low as the machine allows.
                self.paddingTarget = max(PADDING_MS, self.paddingTarget - PADDING_STEP)
                padding = self.paddingTarget / 1000.0
                cleanRuns = 0

    # ------------------------------------------------------------ finishing

    def stop_all(self):
        self.mixer.stop()
        with self._ready:
            self._queue.clear()
            self._ready.notify_all()
        try:
            self._player.stop()
        except Exception:
            pass

    def close(self):
        with self._lock:
            self._closed = True
        self.mixer.close()
        with self._ready:
            self._queue.clear()
            self._ready.notify_all()
        for thread in (self._mixThread, self._feedThread):
            try:
                if thread is not None and thread.is_alive():
                    thread.join(timeout=0.5)
            except Exception:
                pass
        try:
            self._player.stop()
        except Exception:
            pass
        try:
            self._player.close()
        except Exception:
            pass
        try:
            self._pacer.close()
        except Exception:
            pass
        if self._timerRaised:
            self._timerRaised = False
            _restoreTimerResolution()
        try:
            import logHandler

            log = logHandler.log
        except Exception:
            import logging

            log = logging.getLogger("musicalKeyboard")
        try:
            log.debug(
                "musicalKeyboard: audio blocks mixed %d, fed %d, underruns %d, "
                "feed errors %d, late wakes %d, deepest queue %d blocks, worst mix %.1f ms, "
                "block %.1f ms, lead %.1f ms, device %.1f ms"
                % (self.blocksMixed, self.blocksFed, self.underruns,
                   self.feedErrors, self.lateFeeds, self.deepestQueue, self.worstMix * 1000.0,
                   BLOCK_SECONDS * 1000.0, LEAD_BLOCKS * BLOCK_SECONDS * 1000.0,
                   self.paddingMs)
            )
        except Exception:
            pass


class SoundFileOutput(object):
    """Fallback: the Windows multimedia player, one sound at a time."""

    name = "winmm"

    def __init__(self, rate=RATE):
        self.rate = rate
        self.error = ""
        self._lock = threading.Lock()
        self._cache = {}
        self._sequence = 0
        self._folder = ""
        self._winmm = None
        try:
            import ctypes

            if os.name != "nt":
                raise RuntimeError("not running on Windows")
            winmm = ctypes.windll.winmm
            # Without explicit signatures a 64-bit pointer to the file name is
            # truncated and the call silently plays nothing.
            winmm.PlaySoundW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_uint]
            winmm.PlaySoundW.restype = ctypes.c_bool
            self._ctypes = ctypes
            self._winmm = winmm
        except Exception as error:
            self.error = "multimedia player unavailable (%s)" % (error,)
            return
        try:
            self._folder = tempfile.mkdtemp(prefix="musicalKeyboard-")
        except Exception as error:
            self._winmm = None
            self.error = "no temporary folder (%s)" % (error,)

    @property
    def available(self):
        return self._winmm is not None

    def _path_for(self, pcm, key):
        if key is not None:
            with self._lock:
                path = self._cache.get(key)
            if path and os.path.isfile(path):
                return path
        self._sequence += 1
        path = os.path.join(self._folder, "s%d.wav" % (self._sequence,))
        payload = pcm.tobytes() if isinstance(pcm, array.array) else bytes(pcm)
        header = b"RIFF" + struct.pack("<I", 36 + len(payload)) + b"WAVEfmt "
        header += struct.pack("<IHHIIHH", 16, 1, 1, self.rate, self.rate * 2, 2, 16)
        header += b"data" + struct.pack("<I", len(payload))
        try:
            with open(path, "wb") as handle:
                handle.write(header)
                handle.write(payload)
        except Exception as error:
            self.error = "could not write audio (%s)" % (error,)
            return None
        if key is not None:
            with self._lock:
                self._cache[key] = path
        return path

    def play(self, pcm, gain=1.0, loopStart=None, releaseMs=120.0, key=None):
        if not self.available or not pcm:
            return None
        path = self._path_for(pcm, key)
        if not path:
            return None
        try:
            # SND_FILENAME | SND_ASYNC | SND_NODEFAULT
            self._winmm.PlaySoundW(self._ctypes.c_wchar_p(path), 0, 0x00020000 | 0x0001 | 0x0002)
        except Exception as error:
            self.error = "playback failed (%s)" % (error,)
            return None
        return True

    def release(self, voice):
        # This player cannot fade a note out; the note rings its own length.
        return False

    def stop_all(self):
        if not self.available:
            return
        try:
            self._winmm.PlaySoundW(None, 0, 0)
        except Exception:
            pass

    def close(self):
        self.stop_all()
        with self._lock:
            paths = list(self._cache.values())
            self._cache = {}
        for path in paths:
            try:
                os.remove(path)
            except Exception:
                pass
        if self._folder:
            try:
                os.rmdir(self._folder)
            except Exception:
                pass
        self._winmm = None


def create_output():
    """Return the best output available, with the reasons the others failed."""
    notes = []
    output = Output()
    if output.available:
        return output, notes
    notes.append("NVDA audio stream: %s" % (output.error or "unavailable",))
    try:
        output.close()
    except Exception:
        pass
    fallback = SoundFileOutput()
    if fallback.available:
        return fallback, notes
    notes.append("Windows multimedia player: %s" % (fallback.error or "unavailable",))
    return None, notes
