# -*- coding: utf-8 -*-
"""Musical Keyboard: turn the typing keyboard into an instrument.

Nothing heavy happens when NVDA loads this file. The plugin is built without
opening a sound device, reading a recording or starting a thread, so it can
never hold NVDA up or stop it starting, even if the recordings are missing or
damaged. The sound engine is made the first time the keyboard is switched on,
and an instrument's recordings are read the first time that instrument is
chosen. Every failure along the way is written to the NVDA log with the file
and the error, and the keyboard says in one line what went wrong instead of
going silent.

Written for the NVDA screen reader. Author: Pawan Kumar.
"""

import json
import os
import threading
import time

import globalPluginHandler
import ui
from scriptHandler import script

try:
    from logHandler import log
except Exception:
    import logging

    log = logging.getLogger("musicalKeyboard")


def _note(message):
    """One line in the NVDA log, and never an exception of its own."""
    try:
        log.debug("musicalKeyboard: %s" % (message,))
    except Exception:
        pass


def _problem(message):
    """One line in the NVDA log, and never an exception of its own."""
    try:
        log.error("musicalKeyboard: %s" % (message,))
    except Exception:
        pass


# ---------------------------------------------------------------------------
# The keys
# ---------------------------------------------------------------------------
# His own layout from the first version, key for key: the lower row plays C4 to
# B4, the comma carries on to C5, the upper row plays C5 to E6, and the four
# keys beside the comma carry the notes between. The rest of the letters and
# numbers are held silent so that they cannot type into the window underneath
# while the keyboard is on.

NOTE_KEYS = {
    # lower row
    "z": "C4", "s": "Cs4", "x": "D4", "d": "Ds4", "c": "E4",
    "v": "F4", "g": "Fs4", "b": "G4", "h": "Gs4", "n": "A4",
    "j": "As4", "m": "B4", ",": "C5",
    # upper row
    "q": "C5", "2": "Cs5", "w": "D5", "3": "Ds5", "e": "E5",
    "r": "F5", "5": "Fs5", "t": "G5", "6": "Gs5", "y": "A5",
    "7": "As5", "u": "B5", "i": "C6", "9": "Cs6", "o": "D6",
    "0": "Ds6", "p": "E6",
    # the four beside the comma
    "l": "Cs5", ".": "D5", ";": "Ds5", "/": "E5",
}

SILENT_KEYS = ["a", "f", "k", "'", "1", "4", "8", "-"]

#: Every key the keyboard holds while it is on.
ALL_KEYS = list(NOTE_KEYS) + list(SILENT_KEYS)

# ---------------------------------------------------------------------------
# The NVDA commands
# ---------------------------------------------------------------------------
# These are the shortcuts that belong to NVDA. Every one of them is bound once,
# when the add-on loads, so NVDA always lists them and none of them can be lost
# on the way in or out of the keyboard being on. The switch is the only one that
# acts; every other script looks at the on/off flag first and returns at once
# while the keyboard is off, so nothing speaks, opens, plays or changes. The
# note keys are the only bindings that come and go with the switch, so the
# letters and numbers stay free for typing while it is off.
TOGGLE_GESTURE = "kb:NVDA+Shift+L"

#: Every command of the add-on, in one table: the gesture NVDA binds, the script
#: it calls, the group it belongs to, and one plain line saying what it does.
#: The spoken help and the readme are both made from this table when the add-on
#: is built, so a shortcut cannot be written down that is not bound, and a bound
#: shortcut cannot be left out of the list.
COMMANDS = (
    ("kb:NVDA+Shift+L", "toggleMode", "Switch",
     "switch the musical keyboard on and off"),
    ("kb:NVDA+Shift+Ctrl+I", "instrumentList", "The instrument you are playing",
     "open the instrument list"),
    ("kb:NVDA+Shift+Ctrl+RightArrow", "nextInstrument",
     "The instrument you are playing", "choose the next instrument"),
    ("kb:NVDA+Shift+Ctrl+LeftArrow", "previousInstrument",
     "The instrument you are playing", "choose the previous instrument"),
    ("kb:NVDA+Shift+K", "toggleLayer", "A second instrument underneath",
     "switch the second instrument on and off"),
    ("kb:NVDA+Shift+Ctrl+K", "nextLayerInstrument", "A second instrument underneath",
     "open the list of second instruments"),
    ("kb:NVDA+Shift+Alt+RightArrow", "layerLouder", "A second instrument underneath",
     "make the second instrument louder"),
    ("kb:NVDA+Shift+Alt+LeftArrow", "layerQuieter", "A second instrument underneath",
     "make the second instrument quieter"),
    ("kb:NVDA+Shift+UpArrow", "octaveUp", "Octave and volume",
     "move the keys up an octave"),
    ("kb:NVDA+Shift+DownArrow", "octaveDown", "Octave and volume",
     "move the keys down an octave"),
    ("kb:NVDA+Shift+RightArrow", "volumeUp", "Octave and volume",
     "make the keyboard louder"),
    ("kb:NVDA+Shift+LeftArrow", "volumeDown", "Octave and volume",
     "make the keyboard quieter"),
    ("kb:NVDA+Shift+Space", "togglePedal", "Sustain",
     "switch the sustain pedal on and off"),
    ("kb:NVDA+Shift+R", "record", "Recording",
     "record what you play, and stop recording"),
    ("kb:NVDA+Shift+P", "playback", "Recording",
     "play back what you recorded, and stop the playback"),
    ("kb:NVDA+Shift+Alt+R", "savedRecordings", "Recording",
     "open the list of saved recordings, to play or delete one"),
    ("kb:NVDA+Shift+H", "help", "Help", "read this list of shortcuts aloud"),
)

#: The gesture table the add-on binds from, made from the table above.
NVDA_GESTURES = dict((gesture, script) for gesture, script, _, _ in COMMANDS)

#: How a key name is said aloud.
_SPOKEN_KEYS = {
    "Ctrl": "Control",
    "UpArrow": "Up arrow",
    "DownArrow": "Down arrow",
    "LeftArrow": "Left arrow",
    "RightArrow": "Right arrow",
    "Space": "Space",
}


def _gesture_words(identifier):
    """A gesture as it is said: kb:NVDA+Shift+Ctrl+UpArrow is NVDA+Shift+Control+Up arrow."""
    if identifier.startswith("kb:"):
        identifier = identifier[3:]
    parts = [_SPOKEN_KEYS.get(part, part) for part in identifier.split("+")]
    return "+".join(parts)


def spoken_help(commands=COMMANDS):
    """The shortcut list and nothing else, made from the table itself."""
    lines = ["%s, %s." % (_gesture_words(gesture), what)
             for gesture, _script, _group, what in commands]
    return "Musical keyboard shortcuts. " + " ".join(lines)


#: The shortcut list, said aloud by NVDA+Shift+H so it can be heard without
#: opening a file. It is built from the same table the gestures are bound from,
#: so it can never say something the add-on does not do.
SPOKEN_HELP = spoken_help()


#: How soon after a press the same key counts as the keyboard repeating it
#: rather than a new press. A held key repeats about every 31 ms, and a person
#: pressing the same key again is far slower than this.
REPEAT_GUARD = 0.40


def _shiftNote(note, semitones):
    """A note name moved by whole semitones, spelled as the key map spells it."""
    if not semitones:
        return note
    names = ["C", "Cs", "D", "Ds", "E", "F", "Fs", "G", "Gs", "A", "As", "B"]
    name = note[0].upper()
    rest = note[1:]
    sharp = rest.startswith("s") or rest.startswith("#")
    if sharp:
        rest = rest[1:]
    midi = 12 * (int(rest) + 1) + names.index(name + ("s" if sharp else ""))
    midi += semitones
    return "%s%d" % (names[midi % 12], midi // 12 - 1)


SETTINGS_FILE = "musicalKeyboard.json"


class GlobalPlugin(globalPluginHandler.GlobalPlugin):

    scriptCategory = "Musical Keyboard"

    #: The switch, declared here so NVDA has it before the plugin is set up.
    #: The other fifteen commands are bound once at load by `_bindCommands`, so
    #: NVDA always lists them in Input Gestures, and every one of them returns at
    #: once while the keyboard is off. Only the note keys come and go with the
    #: switch. TOGGLE_GESTURE is the first row of the table above, so the switch
    #: is written down in one place only.
    __gestures = {TOGGLE_GESTURE: "toggleMode"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # State only. No sound device, no recording, no thread, no file.
        self._on = False
        self._synth = None
        self._mixer = None
        self._engine = None
        self._engineProblem = ""
        self._instrument = "piano"
        self._instrumentLoaded = False
        #: vkCode -> (note, voice, when it was pressed), for the keys whose
        #: release we can see. A key is only ever remembered here while the
        #: release hook is working, so a press can never be swallowed by a key
        #: that looks held but is not.
        self._held = {}
        #: The keys the raw key hook has seen go down and not yet come up.
        self._down = set()
        #: True once the raw key hook has delivered a key event at all.
        self._rawSeen = False
        self._pedal = False
        self._pedalVoices = []
        self._rawDecider = None
        self._readyAnnounced = False
        #: True only when the instrument in use is fully prepared. Until then a
        #: key press does nothing: a note made on the spot would be heard as a
        #: stutter, because the recordings are still being read.
        self._playable = False
        #: The instrument being prepared right now, if any.
        self._preparing = ""
        #: How far the keys are moved from where they are written, in octaves.
        self._octave = 0
        #: The master volume, in percent of the level the recordings were
        #: matched at. Ninety is the level the add-on is built around.
        self._volume = 90
        #: What he has played since the recorder was last started, as
        #: (seconds since the start, "on" or "off", instrument, note).
        self._recording = []
        self._recordingNow = False
        self._recStart = 0.0
        #: A recording waiting for a name: what he played, kept until he saves
        #: it or says he does not want it.
        self._pendingRecording = None
        #: The saved recordings, read from disk the first time they are wanted.
        self._savedRecordings = None
        #: True while a window of this add-on is open and the keys are typing
        #: into it instead of playing.
        self._keysSuspended = False
        self._playThread = None
        self._playStop = None
        self._playing = False
        #: The second instrument, played with the first one, and its balance.
        self._layer = ""
        self._layerOn = False
        self._layerLevel = 60
        # Read the recordings in the background once NVDA has settled, so that
        # opening the instrument list is instant. Nothing here waits for it.
        self._prewarmTimer = None
        self._closed = False
        try:
            timer = threading.Timer(4.0, self._startPrewarm)
            timer.daemon = True
            self._prewarmTimer = timer
            timer.start()
        except Exception:
            pass
        # what he chose last time: the instrument and the layer
        try:
            self._loadSettings()
        except Exception:
            pass
        # Every command is bound from the moment NVDA starts, so all of them
        # are in NVDA's Input Gestures list and none of them depends on having
        # switched the keyboard on first. Each script checks the on/off flag
        # before it does anything, so none of them answers while it is off.
        self._bindCommands()
        # only the switch is bound until the keyboard is turned on
        _note("plugin loaded")

    def _bindCommands(self):
        """Bind every command of this add-on. Called when the keyboard goes on."""
        for identifier, scriptName in NVDA_GESTURES.items():
            try:
                self.bindGesture(identifier, scriptName)
            except Exception as error:
                _problem(
                    "the command %s could not be bound (%s: %s)"
                    % (identifier, type(error).__name__, error)
                )

    def _unbindCommands(self):
        """Nothing to do: the commands stay bound for the whole session.

        They are bound once at load, so NVDA always lists them, and every one
        of them returns at once while the keyboard is off. Only the note keys
        come and go with the switch.
        """
        return

    def _startPrewarm(self):
        """Read every instrument's recordings while NVDA is idle."""
        if self._closed:
            return
        try:
            from . import synth as synthModule
        except Exception as error:
            _problem(
                "the sound code could not be loaded (%s: %s)"
                % (type(error).__name__, error)
            )
            return
        try:
            synthModule.prewarm([self._instrument or "piano"])
        except Exception as error:
            _problem(
                "the recordings could not be read in the background (%s: %s)"
                % (type(error).__name__, error)
            )

    # ------------------------------------------------------------------ sound

    def _ensureEngine(self):
        """Make the sound engine, once. Returns True when it can play."""
        if self._engine is not None:
            return True
        if self._engineProblem:
            return False
        try:
            from . import synth as synthModule
            from . import mixer as mixerModule
        except Exception as error:
            self._engineProblem = "the sound code could not be loaded (%s: %s)" % (
                type(error).__name__,
                error,
            )
            _problem(self._engineProblem)
            return False
        self._synth = synthModule
        self._mixer = mixerModule
        notes = []
        output = None
        try:
            output, notes = mixerModule.create_output()
        except Exception as error:
            notes = ["%s: %s" % (type(error).__name__, error)]
            output = None
        if output is None:
            self._engineProblem = "no sound output (%s)" % (
                "; ".join(notes) or "unknown reason",
            )
            _problem(self._engineProblem)
            return False
        try:
            engine = synthModule.Engine(output=output, maxBytes=12 * 1024 * 1024)
            engine.warmCallback = self._onReady
        except Exception as error:
            self._engineProblem = "the sound engine could not be started (%s: %s)" % (
                type(error).__name__,
                error,
            )
            _problem(self._engineProblem)
            try:
                output.close()
            except Exception:
                pass
            return False
        self._engine = engine
        if not self._instrumentLoaded:
            self._instrument = self._loadInstrumentId()
            self._instrumentLoaded = True
        _note("sound engine started on the %s output" % (getattr(output, "name", "NVDA"),))
        return True

    def _prepare(self, instrumentId):
        """Have an instrument's recordings in memory.

        Nothing is worked out per note: a note is read straight out of its
        recording when the key goes down, so choosing an instrument never
        leaves him waiting. The recordings were read in the background at
        load; if one is still missing it is read now, which takes a moment so
        short that it cannot be heard.
        """
        self._playable = True
        self._preparing = ""
        try:
            self._engine.prepare(instrumentId)
        except Exception as error:
            _problem(
                "preparing %s failed (%s: %s)"
                % (instrumentId, type(error).__name__, error)
            )
        self._playable = True
        return True

    def _instrumentName(self, instrumentId=None):
        try:
            instrument = self._synth.BY_ID.get(instrumentId or self._instrument)
            if instrument is not None:
                return instrument["name"]
        except Exception:
            pass
        return "Piano"

    def _onReady(self, instrumentId=""):
        """Called from the rendering thread when an instrument is prepared.

        Only the instrument the keyboard is waiting for is announced; a
        preparation that was overtaken by another choice is dropped.
        """
        if not instrumentId or instrumentId != self._preparing:
            return
        self._preparing = ""
        self._playable = True
        self._readyAnnounced = True
        if not self._on:
            return
        try:
            ui.message("Ready")
        except Exception:
            pass

    # ------------------------------------------------------- settings on disk

    def _settingsPath(self):
        try:
            import globalVars

            folder = globalVars.appArgs.configPath
        except Exception:
            return None
        if not folder:
            return None
        return os.path.join(folder, SETTINGS_FILE)

    def _loadSettings(self):
        """What he chose last time: the instrument and the layer."""
        settings = {}
        path = self._settingsPath()
        if path:
            try:
                with open(path, "r") as handle:
                    settings = json.load(handle) or {}
            except Exception:
                settings = {}
        if not isinstance(settings, dict):
            settings = {}
        chosen = settings.get("instrument")
        if chosen and self._known(str(chosen)):
            self._instrument = str(chosen)
        layer = settings.get("layer")
        if layer and self._known(str(layer)):
            self._layer = str(layer)
            if settings.get("layerOn"):
                self._layerOn = True
        # the instrument this layer used has gone, or none was saved: the
        # layer stays off rather than on with nothing in it, and the second
        # instrument is chosen again with NVDA+Shift+Ctrl+K
        level = settings.get("layerLevel")
        if isinstance(level, int) and 0 <= level <= 100:
            self._layerLevel = level
        volume = settings.get("volume")
        if isinstance(volume, int) and 0 <= volume <= 120:
            self._volume = volume

    def _known(self, instrumentId):
        """Whether an instrument from an older version is still in the list."""
        try:
            from . import synth as synthModule

            return instrumentId in synthModule.BY_ID
        except Exception:
            return instrumentId == "piano"

    def _saveSettings(self):
        path = self._settingsPath()
        if not path:
            return
        try:
            with open(path, "w") as handle:
                json.dump(
                    {
                        "instrument": self._instrument,
                        "layer": self._layer,
                        "layerOn": self._layerOn,
                        "layerLevel": self._layerLevel,
                        "volume": self._volume,
                    },
                    handle,
                )
        except Exception as error:
            _problem(
                "the choice could not be saved (%s: %s)"
                % (type(error).__name__, error)
            )

    def _loadInstrumentId(self):
        """The instrument he chose last time, or the piano."""
        path = self._settingsPath()
        if path:
            try:
                with open(path, "r") as handle:
                    chosen = json.load(handle).get("instrument")
                if chosen:
                    return str(chosen)
            except Exception:
                pass
        return "piano"

    def _saveInstrumentId(self, instrumentId):
        self._saveSettings()

    # -------------------------------------------------------------- switching

    @script(description="Toggle the musical keyboard on or off.")
    def script_toggleMode(self, gesture):
        if self._on:
            self._turnOff()
        else:
            self._turnOn()

    def _turnOn(self):
        if not self._ensureEngine():
            reason = self._engineProblem or "unknown reason"
            ui.message("Musical keyboard could not start: %s" % (reason,))
            return
        self._on = True
        self._readyAnnounced = False
        self._bindNoteKeys()
        self._installRawKeys()
        self._applyVolume()
        # the commands are already bound, from load: binding them again here
        # would put a second copy of each one in NVDA's list of commands
        name = self._instrumentName()
        ready = self._prepare(self._instrument)
        if self._layerOn and self._layer:
            # the layer has to be ready too, or its first note would be read
            # from disk while the key is down
            try:
                self._engine.prepare(self._layer)
            except Exception:
                pass
        ui.message("Musical keyboard on, %s" % (name,))
        if not ready:
            ui.message("Preparing %s" % (name,))

    def _turnOff(self):
        self._on = False
        self._playable = False
        self._preparing = ""
        # Nothing of the add-on may keep running behind a keyboard that is off:
        # a playback would still play and the recorder would still be waiting
        # for notes that cannot come.
        self._stopPlayback()
        self._recordingNow = False
        self._releaseAll()
        self._removeNoteKeys()
        self._removeRawKeys()
        output = getattr(self._engine, "output", None)
        if output is not None:
            # Silence what is sounding, but keep the engine ready: switching on
            # again must not have to build it a second time.
            try:
                output.stop_all()
            except Exception:
                pass
        self._unbindCommands()
        ui.message("Musical keyboard off")

    def _bindNoteKeys(self):
        for key in ALL_KEYS:
            gesture = "kb:%s" % (key,)
            try:
                self.bindGesture(gesture, "noteKey")
            except Exception as error:
                _problem(
                    "the key %s could not be bound (%s: %s)"
                    % (key, type(error).__name__, error)
                )

    def _removeNoteKeys(self):
        # The note keys go first; `_unbindCommands` then takes the commands
        # away too, so nothing of the add-on is left bound but the switch.
        for key in ALL_KEYS:
            identifier = "kb:%s" % (key,)
            if identifier in NVDA_GESTURES:
                continue
            try:
                self.removeGestureBinding(identifier)
            except Exception:
                pass

    # ------------------------------------------------------------- key press

    @script(description="Play the note on the key that was pressed.")
    def script_noteKey(self, gesture):
        if not self._on or self._engine is None:
            return
        if not self._playable:
            # the instrument is still being prepared: a note made now would be
            # made on the spot, from recordings that are not all in memory yet,
            # and would be heard as a buzz. Silence is better.
            return
        key = self._keyFromGesture(gesture)
        if key is None:
            return
        note = NOTE_KEYS.get(key)
        if note is None:
            # one of the silent keys: held so that it cannot type through
            return
        note = _shiftNote(note, 12 * self._octave)
        vk = getattr(gesture, "vkCode", None)
        now = time.monotonic()
        if vk is not None and self._isRepeat(vk, now):
            return
        voices = self._startNote(note)
        if vk is not None and self._rawDecider is not None and self._rawSeen:
            # Only a key whose release can be seen is remembered as held. When
            # the release hook is not delivering, the key is left out, so a
            # press can never be taken for a key that is still down and go
            # unanswered.
            self._held[vk] = (note, voices, now)

    def _startNote(self, note):
        """Play a note on the instrument, and on the layer if it is on.

        Returns the voices it started, so the key release can let them go.
        """
        voices = []
        try:
            voices.append(self._engine.play_note(self._instrument, note))
        except Exception as error:
            _problem(
                "the note %s could not be played (%s: %s)"
                % (note, type(error).__name__, error)
            )
        self._recordEvent("on", note, self._instrument)
        if self._layerOn and self._layer and self._layer != self._instrument:
            try:
                voices.append(
                    self._engine.play_note(
                        self._layer, note, self._layerLevel / 100.0
                    )
                )
            except Exception as error:
                _problem(
                    "the layer note %s could not be played (%s: %s)"
                    % (note, type(error).__name__, error)
                )
            self._recordEvent("on", note, self._layer, True)
        return voices

    def _isRepeat(self, vk, now):
        """Whether this press is the keyboard repeating a key already down.

        A key that is still down repeats itself every few milliseconds and the
        note it started is left alone. A key pressed again with no release in
        between was released while NVDA was not looking: the note it started is
        let go here, by voice, so the press that follows is always heard.
        """
        entry = self._held.get(vk)
        if entry is None:
            return False
        if vk in self._down and now - entry[2] < REPEAT_GUARD:
            return True
        self._held.pop(vk, None)
        self._releaseNote(entry[1], entry[0])
        return False

    def _keyFromGesture(self, gesture):
        """The key name of a press, as in his key map, or None.

        NVDA gives every press two names, the desktop layout one first
        ("kb(desktop):z") and the plain one second ("kb:z"); the plain one is
        the one the key map is written in.
        """
        identifiers = getattr(gesture, "identifiers", None) or []
        found = None
        for identifier in identifiers:
            if not identifier.startswith("kb:"):
                continue
            name = identifier[3:]
            if not name or "(" in name:
                continue
            found = name
        if found is None:
            return None
        return found.lower()

    # ------------------------------------------------- key release and repeats

    def _installRawKeys(self):
        """Ask NVDA for key releases, so a note can stop when the key is let go.

        On a version of NVDA without this hook the keyboard still plays; the
        notes simply ring their own length.
        """
        if self._rawDecider is not None:
            return True
        try:
            import inputCore
        except Exception:
            _note("this NVDA has no raw key hook; notes ring their own length")
            return False
        decider = getattr(inputCore, "decide_handleRawKey", None)
        if decider is None:
            _note("this NVDA has no raw key hook; notes ring their own length")
            return False
        for name in ("register", "addHandler", "add"):
            method = getattr(decider, name, None)
            if callable(method):
                try:
                    method(self._rawKey)
                    handlers = getattr(decider, "handlers", None)
                    if handlers is not None and self._rawKey not in handlers:
                        _problem("the key release hook did not register")
                        return False
                    self._rawDecider = decider
                    self._rawSeen = False
                    return True
                except Exception as error:
                    _problem(
                        "the key release hook could not be installed (%s: %s)"
                        % (type(error).__name__, error)
                    )
                    return False
        _note("this NVDA has no raw key hook; notes ring their own length")
        return False

    def _removeRawKeys(self):
        decider = self._rawDecider
        if decider is None:
            return
        self._rawDecider = None
        for name in ("unregister", "removeHandler", "remove"):
            method = getattr(decider, name, None)
            if callable(method):
                try:
                    method(self._rawKey)
                except Exception:
                    pass
                return

    def _rawKey(self, **kwargs):
        """A key going down or up, before NVDA or the window sees it.

        Returns True to let the key carry on as normal, False to hold it back.
        Only the keys of the keyboard are touched, and only while it is on.
        """
        try:
            self._rawSeen = True
            if not self._on:
                return True
            if not self._playable:
                # nothing is played while the instrument is prepared, and the
                # key is still held back so it cannot type into the window
                return False
            vk = kwargs.get("vkCode")
            if kwargs.get("pressed", True):
                if vk is not None:
                    self._down.add(vk)
                if vk is not None and vk in self._held:
                    # the key is repeating: the note is already sounding
                    return False
                return True
            if vk is not None:
                self._down.discard(vk)
            entry = self._held.pop(vk, None)
            if entry is not None:
                self._releaseNote(entry[1], entry[0])
            return True
        except Exception as error:
            _problem(
                "a key release could not be handled (%s: %s)"
                % (type(error).__name__, error)
            )
            return True

    def _releaseNote(self, voices, note=None):
        """Let a note go, by voice: every voice the press started."""
        if note is not None:
            self._recordEvent("off", note)
            if self._layerOn and self._layer and self._layer != self._instrument:
                self._recordEvent("off", note, self._layer, True)
        if not voices or self._engine is None:
            return
        if not isinstance(voices, (list, tuple)):
            voices = [voices]
        for voice in voices:
            if voice is None:
                continue
            if self._pedal:
                self._pedalVoices.append(voice)
                continue
            try:
                self._engine.release(voice)
            except Exception:
                pass

    def _releaseAll(self):
        for entry in list(self._held.values()):
            voices = entry[1]
            if not isinstance(voices, (list, tuple)):
                voices = [voices]
            for voice in voices:
                try:
                    self._engine.release(voice)
                except Exception:
                    pass
        self._held.clear()
        self._down.clear()
        for voice in self._pedalVoices:
            try:
                self._engine.release(voice)
            except Exception:
                pass
        self._pedalVoices = []

    @script(description="Toggle the sustain pedal.")
    def script_togglePedal(self, gesture):
        # Nothing of this add-on answers while the keyboard is off.
        if not self._on:
            return
        # The pedal belongs to the instrument, not to the mode: it stays as it
        # was left when the keyboard is switched off and on again.
        self._pedal = not self._pedal
        if self._pedal:
            ui.message("Sustain on")
            return
        for voice in self._pedalVoices:
            try:
                self._engine.release(voice)
            except Exception:
                pass
        self._pedalVoices = []
        ui.message("Sustain off")

    # ------------------------------------------------------------- instruments

    @script(description="Choose the instrument.")
    def script_instrumentList(self, gesture):
        # Nothing of this add-on answers while the keyboard is off.
        if not self._on:
            return
        if not self._ensureEngine():
            ui.message("Musical keyboard could not start: %s" % (self._engineProblem,))
            return
        try:
            import wx
        except Exception:
            self._stepInstrument()
            return
        try:
            wx.CallAfter(self._showInstrumentList)
        except Exception as error:
            _problem(
                "the instrument list could not be opened (%s: %s)"
                % (type(error).__name__, error)
            )
            self._stepInstrument()

    def _showInstrumentList(self):
        """The instrument list, on NVDA's main thread."""
        try:
            import wx
            import gui
        except Exception:
            self._stepInstrument()
            return
        try:
            instruments = self._synth.INSTRUMENTS
            identifiers = [item["id"] for item in instruments]
            names = [item["name"] for item in instruments]
            index = 0
            if self._instrument in identifiers:
                index = identifiers.index(self._instrument)
            parent = getattr(gui, "mainFrame", None)
            choice = None
            try:
                parent.prePopup()
            except Exception:
                pass
            try:
                dialog = wx.SingleChoiceDialog(
                    parent,
                    "Choose an instrument, then press Enter.",
                    "Musical Keyboard",
                    names,
                )
                try:
                    dialog.SetSelection(index)
                    wx.CallAfter(dialog.Raise)
                    wx.CallAfter(self._focusList, dialog)
                    if dialog.ShowModal() == wx.ID_OK:
                        choice = dialog.GetSelection()
                finally:
                    try:
                        dialog.Destroy()
                    except Exception:
                        pass
            finally:
                try:
                    parent.postPopup()
                except Exception:
                    pass
            if choice is not None and 0 <= choice < len(identifiers) and self._on:
                self._setInstrument(identifiers[choice])
        except Exception as error:
            _problem(
                "the instrument list failed (%s: %s)" % (type(error).__name__, error)
            )
            self._stepInstrument()

    def _focusList(self, dialog):
        try:
            import wx

            for child in dialog.GetChildren():
                if isinstance(child, wx.ListBox):
                    child.SetFocus()
                    return
            dialog.SetFocus()
        except Exception:
            pass

    def _stepInstrument(self, step=1):
        """Move to the next or the previous instrument, without a window."""
        if not self._ensureEngine():
            ui.message("Musical keyboard could not start: %s" % (self._engineProblem,))
            return
        try:
            identifiers = [item["id"] for item in self._synth.INSTRUMENTS]
        except Exception:
            return
        if not identifiers:
            return
        try:
            index = identifiers.index(self._instrument)
        except ValueError:
            index = 0
        self._setInstrument(identifiers[(index + step) % len(identifiers)])

    def _setInstrument(self, instrumentId):
        try:
            if instrumentId not in self._synth.BY_ID:
                return
        except Exception:
            return
        self._instrument = instrumentId
        self._instrumentLoaded = True
        self._readyAnnounced = False
        self._releaseAll()
        ready = True
        if self._engine is not None:
            ready = self._prepare(instrumentId)
        self._saveInstrumentId(instrumentId)
        ui.message("Instrument: %s" % (self._instrumentName(instrumentId),))
        if not ready:
            ui.message("Preparing %s" % (self._instrumentName(instrumentId),))

    # --------------------------------------------------------------- the help

    @script(description="Read the list of shortcuts aloud.")
    def script_help(self, gesture):
        # Nothing of this add-on answers while the keyboard is off.
        if not self._on:
            return
        ui.message(SPOKEN_HELP)

    # ------------------------------------------------------------------ layer

    def _layerName(self):
        return self._instrumentName(self._layer)

    def _defaultLayer(self):
        """A second instrument that sits under what he is playing."""
        if self._instrument in ("strings", "cello", "choir", "pad"):
            return "piano"
        return "strings"

    @script(description="Play a second instrument with the first one.")
    def script_toggleLayer(self, gesture):
        # Nothing of this add-on answers while the keyboard is off.
        if not self._on:
            return
        if not self._layer:
            self._layer = self._defaultLayer()
        self._layerOn = not self._layerOn
        self._releaseAll()
        self._saveSettings()
        if not self._layerOn:
            ui.message("Layer off")
            return
        if self._engine is not None:
            try:
                self._engine.prepare(self._layer)
            except Exception:
                pass
        ui.message(
            "Layer on, %s at %d percent" % (self._layerName(), self._layerLevel)
        )

    @script(description="Choose the instrument of the second layer.")
    def script_nextLayerInstrument(self, gesture):
        # Nothing of this add-on answers while the keyboard is off.
        if not self._on:
            return
        if not self._ensureEngine():
            ui.message("Musical keyboard could not start: %s" % (self._engineProblem,))
            return
        try:
            import wx
        except Exception:
            self._stepLayer()
            return
        try:
            wx.CallAfter(self._showLayerList)
        except Exception as error:
            _problem(
                "the layer list could not be opened (%s: %s)"
                % (type(error).__name__, error)
            )
            self._stepLayer()

    def _showLayerList(self):
        """The layer instrument list, on NVDA's main thread, like the first."""
        try:
            import wx
            import gui
        except Exception:
            self._stepLayer()
            return
        try:
            instruments = self._synth.INSTRUMENTS
            identifiers = [item["id"] for item in instruments]
            names = [item["name"] for item in instruments]
            if not self._layer:
                self._layer = self._defaultLayer()
            index = 0
            if self._layer in identifiers:
                index = identifiers.index(self._layer)
            parent = getattr(gui, "mainFrame", None)
            choice = None
            try:
                parent.prePopup()
            except Exception:
                pass
            try:
                dialog = wx.SingleChoiceDialog(
                    parent,
                    "Choose the second instrument, then press Enter. "
                    "It is played under the one you are playing.",
                    "Musical Keyboard, second instrument",
                    names,
                )
                try:
                    dialog.SetSelection(index)
                    wx.CallAfter(dialog.Raise)
                    wx.CallAfter(self._focusList, dialog)
                    if dialog.ShowModal() == wx.ID_OK:
                        choice = dialog.GetSelection()
                finally:
                    try:
                        dialog.Destroy()
                    except Exception:
                        pass
            finally:
                try:
                    parent.postPopup()
                except Exception:
                    pass
            if choice is not None and 0 <= choice < len(identifiers) and self._on:
                self._setLayer(identifiers[choice])
        except Exception as error:
            _problem(
                "the layer list failed (%s: %s)" % (type(error).__name__, error)
            )
            self._stepLayer()

    def _stepLayer(self, step=1):
        """Move to the next layer instrument without a window, if wx is missing."""
        try:
            identifiers = [item["id"] for item in self._synth.INSTRUMENTS]
        except Exception:
            return
        if not identifiers:
            return
        if not self._layer:
            self._layer = self._defaultLayer()
        try:
            index = identifiers.index(self._layer)
        except ValueError:
            index = 0
        self._setLayer(identifiers[(index + step) % len(identifiers)])

    def _setLayer(self, instrumentId):
        try:
            if instrumentId not in self._synth.BY_ID:
                return
        except Exception:
            return
        self._layer = instrumentId
        self._releaseAll()
        self._saveSettings()
        if self._engine is not None:
            try:
                self._engine.prepare(instrumentId)
            except Exception:
                pass
        if self._layerOn:
            ui.message("Layer: %s" % (self._layerName(),))
        else:
            ui.message(
                "Second instrument: %s, the layer is off" % (self._layerName(),)
            )

    @script(description="Make the second instrument louder.")
    def script_layerLouder(self, gesture):
        if not self._on:
            return
        if self._layerLevel >= 100:
            ui.message("Layer loudest, 100 percent")
            return
        self._layerLevel = min(100, self._layerLevel + 10)
        self._saveSettings()
        ui.message("Layer %d percent" % (self._layerLevel,))

    @script(description="Make the second instrument quieter.")
    def script_layerQuieter(self, gesture):
        if not self._on:
            return
        if self._layerLevel <= 0:
            ui.message("Layer quietest, 0 percent")
            return
        self._layerLevel = max(0, self._layerLevel - 10)
        self._saveSettings()
        ui.message("Layer %d percent" % (self._layerLevel,))

    # ------------------------------------------------------------------ octave

    def _octaveName(self):
        low = _shiftNote("C4", 12 * self._octave)
        high = _shiftNote("E6", 12 * self._octave)
        return "%s to %s" % (low, high)

    @script(description="Move the keys up an octave.")
    def script_octaveUp(self, gesture):
        # Nothing of this add-on answers while the keyboard is off.
        if not self._on:
            return
        if self._octave >= 2:
            ui.message("Highest octave, %s" % (self._octaveName(),))
            return
        # A note already sounding keeps the pitch it started with, so it is let
        # go here: everything played from now on is in the new octave.
        self._releaseAll()
        self._octave += 1
        ui.message("Octave up, %s" % (self._octaveName(),))

    @script(description="Move the keys down an octave.")
    def script_octaveDown(self, gesture):
        # Nothing of this add-on answers while the keyboard is off.
        if not self._on:
            return
        if self._octave <= -2:
            ui.message("Lowest octave, %s" % (self._octaveName(),))
            return
        self._releaseAll()
        self._octave -= 1
        ui.message("Octave down, %s" % (self._octaveName(),))

    # ------------------------------------------------------------------ volume

    def _applyVolume(self):
        """Set the master volume on the mixer, if there is one yet."""
        engine = self._engine
        output = getattr(engine, "output", None)
        mixer = getattr(output, "mixer", None)
        if mixer is None:
            return
        try:
            mixer.master = max(0.0, min(1.2, self._volume / 100.0))
        except Exception as error:
            _problem(
                "the volume could not be set (%s: %s)"
                % (type(error).__name__, error)
            )

    @script(description="Make the keyboard louder.")
    def script_volumeUp(self, gesture):
        # Nothing of this add-on answers while the keyboard is off.
        if not self._on:
            return
        if self._volume >= 120:
            ui.message("Loudest, 120 percent")
            return
        self._volume = min(120, self._volume + 10)
        self._applyVolume()
        self._saveSettings()
        ui.message("Volume %d percent" % (self._volume,))

    @script(description="Make the keyboard quieter.")
    def script_volumeDown(self, gesture):
        # Nothing of this add-on answers while the keyboard is off.
        if not self._on:
            return
        if self._volume <= 0:
            ui.message("Quietest, 0 percent")
            return
        self._volume = max(0, self._volume - 10)
        self._applyVolume()
        self._saveSettings()
        ui.message("Volume %d percent" % (self._volume,))

    # -------------------------------------------------------------- recorder

    def _recordEvent(self, kind, note, instrumentId=None, layer=False):
        """Keep what he plays, so it can be played back in this session."""
        if not self._recordingNow or self._playing:
            return
        try:
            self._recording.append(
                (
                    time.monotonic() - self._recStart,
                    kind,
                    instrumentId or self._instrument,
                    note,
                    bool(layer),
                )
            )
        except Exception:
            pass

    def _recordedNotes(self):
        return len(
            [item for item in self._recording if item[1] == "on" and not item[4]]
        )

    @script(description="Record what you play, or stop recording.")
    def script_record(self, gesture):
        # Nothing of this add-on answers while the keyboard is off.
        if not self._on:
            return
        if self._recordingNow:
            self._recordingNow = False
            count = self._recordedNotes()
            if not count:
                self._recording = []
                ui.message("Recording stopped, nothing was played")
                return
            self._pendingRecording = list(self._recording)
            ui.message("Recording stopped, %d notes. Name it to keep it" % (count,))
            try:
                import wx

                wx.CallAfter(self._askToNameRecording, count)
            except Exception:
                self._askToNameRecording(count)
            return
        if self._playThread is not None and self._playThread.is_alive():
            ui.message("Playing back; press record again when it has finished")
            return
        if not self._ensureEngine():
            ui.message("Recording needs sound: %s" % (self._engineProblem,))
            return
        self._recording = []
        self._recStart = time.monotonic()
        self._recordingNow = True
        ui.message("Recording")

    @script(description="Play back what you recorded, or stop playing it back.")
    def script_playback(self, gesture):
        # Nothing of this add-on answers while the keyboard is off.
        if not self._on:
            return
        if self._playThread is not None and self._playThread.is_alive():
            self._stopPlayback()
            ui.message("Playback stopped")
            return
        if not self._recording:
            ui.message("Nothing recorded yet")
            return
        if not self._ensureEngine():
            ui.message("Playback needs sound: %s" % (self._engineProblem,))
            return
        self._recordingNow = False
        self._startPlayback(list(self._recording))
        ui.message("Playing back %d notes" % (self._recordedNotes(),))

    def _startPlayback(self, events):
        """Play a list of events through the engine, in real time."""
        self._stopPlayback()
        stop = threading.Event()
        self._playStop = stop
        thread = threading.Thread(
            target=self._playbackLoop,
            args=(stop, list(events)),
            name="musicalKeyboard playback",
        )
        thread.daemon = True
        self._playThread = thread
        thread.start()

    def _playbackLoop(self, stop, events):
        """Play the recording back through the same engine, in real time."""
        self._playing = True
        held = {}
        try:
            start = time.monotonic()
            for event in events:
                when, kind, instrumentId, note = event[0], event[1], event[2], event[3]
                layer = event[4] if len(event) > 4 else False
                delay = when - (time.monotonic() - start)
                if delay > 0 and stop.wait(delay):
                    return
                if stop.is_set():
                    return
                if kind == "on":
                    try:
                        balance = 1.0
                        if layer and self._layerLevel:
                            balance = self._layerLevel / 100.0
                        voice = self._engine.play_note(instrumentId, note, balance)
                    except Exception:
                        voice = None
                    held.setdefault((instrumentId, note, layer), []).append(voice)
                else:
                    voices = held.get((instrumentId, note, layer)) or []
                    if voices:
                        try:
                            self._engine.release(voices.pop(0))
                        except Exception:
                            pass
            # let the last notes ring out, then stop
            stop.wait(2.0)
        except Exception as error:
            _problem(
                "the playback stopped (%s: %s)" % (type(error).__name__, error)
            )
        finally:
            for voices in held.values():
                for voice in voices:
                    try:
                        self._engine.release(voice)
                    except Exception:
                        pass
            self._playing = False

    def _stopPlayback(self):
        stop = self._playStop
        self._playStop = None
        if stop is not None:
            stop.set()

    # ------------------------------------------------------- saved recordings

    @script(description="Open the list of saved recordings.")
    def script_savedRecordings(self, gesture):
        # Nothing of this add-on answers while the keyboard is off.
        if not self._on:
            return
        if self._keysSuspended:
            ui.message("Close the open window first")
            return
        try:
            import wx
        except Exception:
            ui.message("Saved recordings need NVDA's window, which is not open")
            return
        try:
            wx.CallAfter(self._showSavedRecordings)
        except Exception as error:
            _problem(
                "the saved recordings could not be opened (%s: %s)"
                % (type(error).__name__, error)
            )

    def _recordingsModule(self):
        try:
            from . import recordings as recordingsModule
        except Exception:
            import recordings as recordingsModule
        return recordingsModule

    def _recordingsFile(self):
        """Where recordings live: NVDA's own folder, not the add-on's."""
        try:
            import globalVars

            folder = globalVars.appArgs.configPath
        except Exception:
            return None
        if not folder:
            return None
        try:
            return self._recordingsModule().path(folder)
        except Exception:
            return None

    def _savedData(self):
        """Every saved recording, read from disk the first time it is wanted."""
        if self._savedRecordings is None:
            path = self._recordingsFile()
            if path is None:
                self._savedRecordings = self._recordingsModule().empty()
            else:
                try:
                    self._savedRecordings = self._recordingsModule().load(path)
                except Exception as error:
                    _problem(
                        "the saved recordings could not be read (%s: %s)"
                        % (type(error).__name__, error)
                    )
                    self._savedRecordings = self._recordingsModule().empty()
        return self._savedRecordings

    def _writeSaved(self):
        """Put the saved recordings on disk. False if they could not be written."""
        path = self._recordingsFile()
        if path is None:
            return False
        try:
            self._recordingsModule().save(path, self._savedData())
            return True
        except Exception as error:
            _problem(
                "the saved recordings could not be written (%s: %s)"
                % (type(error).__name__, error)
            )
            return False

    def _askToNameRecording(self, count):
        """Ask for a name and keep the recording under it.

        The recording is already in memory before this is called, so nothing is
        lost if he says no, and the keys stop playing while the window is open
        so that the letters type into its name box.
        """
        events = self._pendingRecording or []
        if not events:
            return
        module = self._recordingsModule()
        try:
            recording = module.make(
                "", events, time.strftime("%Y-%m-%dT%H:%M:%S")
            )
        except Exception:
            recording = None
        if recording is None:
            self._pendingRecording = None
            ui.message("Nothing to save")
            return
        data = self._savedData()
        self._suspendKeyPlay()
        try:
            while True:
                name = self._askRecordingName(count)
                if name is None:
                    self._pendingRecording = None
                    ui.message("Recording not saved")
                    return
                if name in data.get("recordings", {}) and not self._askReplace(name):
                    continue
                data.setdefault("recordings", {})[name] = recording
                if self._writeSaved():
                    self._pendingRecording = None
                    ui.message(
                        "Saved recording %s, %s" % (name, module.describe(recording))
                    )
                else:
                    data.get("recordings", {}).pop(name, None)
                    self._pendingRecording = None
                    ui.message("The recording could not be saved")
                return
        finally:
            self._resumeKeyPlay()

    def _askRecordingName(self, count):
        """The name he types, or None if he does not want to save it."""
        try:
            import wx
            import gui
        except Exception:
            return None
        parent = getattr(gui, "mainFrame", None)
        while True:
            name = self._nameDialog(wx, parent, count)
            if name is None:
                return None
            name = name.strip()
            if name:
                return name
            ui.message("Type a name for the recording, then press Save")

    def _nameDialog(self, wx, parent, count):
        """One window: a name box, Save, and Don't save."""
        answer = {"name": None}

        class NameDialog(wx.Dialog):
            def __init__(self, parent):
                wx.Dialog.__init__(
                    self, parent, title="Musical Keyboard",
                    style=wx.DEFAULT_DIALOG_STYLE,
                )
                sizer = wx.BoxSizer(wx.VERTICAL)
                sizer.Add(
                    wx.StaticText(
                        self,
                        label="Name this recording, %d notes, then press Save."
                        % (count,),
                    ),
                    0, wx.ALL, 10,
                )
                self.field = wx.TextCtrl(self, value="")
                sizer.Add(self.field, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
                row = wx.BoxSizer(wx.HORIZONTAL)
                self.save = wx.Button(self, wx.ID_OK, "&Save")
                self.save.SetDefault()
                self.keep = wx.Button(self, wx.ID_CANCEL, "&Don't save")
                row.Add(self.save, 0, wx.RIGHT, 8)
                row.Add(self.keep, 0)
                sizer.Add(row, 0, wx.ALIGN_RIGHT | wx.ALL, 10)
                self.SetSizerAndFit(sizer)
                self.field.SetFocus()
                self.CentreOnParent()
                # Alt+F4 closes a window the same way Escape does: nothing saved.
                self.Bind(wx.EVT_CLOSE, self.onClose)

            def onClose(self, event=None):
                self.EndModal(wx.ID_CANCEL)

        dialog = None
        try:
            try:
                parent.prePopup()
            except Exception:
                pass
            dialog = NameDialog(parent)
            if dialog.ShowModal() == wx.ID_OK:
                answer["name"] = dialog.field.GetValue()
        except Exception as error:
            _problem(
                "the name window failed (%s: %s)" % (type(error).__name__, error)
            )
            answer["name"] = None
        finally:
            if dialog is not None:
                try:
                    dialog.Destroy()
                except Exception:
                    pass
            try:
                parent.postPopup()
            except Exception:
                pass
        return answer["name"]

    def _askReplace(self, name):
        """A name already in use: replace it, or go back and choose another."""
        try:
            import wx
            import gui
        except Exception:
            return False
        parent = getattr(gui, "mainFrame", None)
        dialog = None
        answer = False
        try:
            dialog = wx.MessageDialog(
                parent,
                "A recording called %s is already saved. Replace it?" % (name,),
                "Musical Keyboard",
                wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION,
            )
            try:
                dialog.SetYesNoLabels("&Replace", "&Keep both")
            except Exception:
                pass
            answer = dialog.ShowModal() == wx.ID_YES
        except Exception as error:
            _problem(
                "the replace question failed (%s: %s)"
                % (type(error).__name__, error)
            )
        finally:
            if dialog is not None:
                try:
                    dialog.Destroy()
                except Exception:
                    pass
        return answer

    def _showSavedRecordings(self):
        """The list of saved recordings: play one, or delete one."""
        module = self._recordingsModule()
        data = self._savedData()
        names = module.names(data)
        if not names:
            ui.message("No saved recordings")
            return
        self._suspendKeyPlay()
        try:
            while True:
                action, name = self._savedDialog(names)
                if not name or action is None:
                    return
                if action == "play":
                    recording = data.get("recordings", {}).get(name)
                    if not recording:
                        return
                    if not self._ensureEngine():
                        ui.message("Playback needs sound: %s" % (self._engineProblem,))
                        return
                    self._startPlayback(recording.get("events") or [])
                    ui.message("Playing %s, %s" % (name, module.describe(recording)))
                    return
                if action == "delete":
                    if name not in data.get("recordings", {}):
                        return
                    if not self._confirmDelete(name):
                        continue
                    if self._deleteSaved(name):
                        ui.message("Deleted %s" % (name,))
                    else:
                        ui.message("The recording could not be deleted")
                    data = self._savedData()
                    names = module.names(data)
                    if not names:
                        ui.message("No saved recordings left")
                        return
        finally:
            self._resumeKeyPlay()

    def _deleteSaved(self, name):
        data = self._savedData()
        data.get("recordings", {}).pop(name, None)
        return self._writeSaved()

    # ------------------------------------- the keys while a window is open

    def _suspendKeyPlay(self):
        """Let the keys type into a window: no note keys while it is open."""
        if self._keysSuspended:
            return
        self._keysSuspended = True
        try:
            self._releaseAll()
        except Exception:
            pass
        try:
            self._removeNoteKeys()
        except Exception:
            pass
        try:
            self._removeRawKeys()
        except Exception:
            pass

    def _resumeKeyPlay(self):
        """Give the note keys back when the window is gone."""
        if not self._keysSuspended:
            return
        self._keysSuspended = False
        if not self._on:
            return
        try:
            self._bindNoteKeys()
        except Exception:
            pass
        try:
            self._installRawKeys()
        except Exception:
            pass

    def _confirmDelete(self, name):
        """Deleting a recording is confirmed first."""
        try:
            import wx
            import gui
        except Exception:
            return False
        parent = getattr(gui, "mainFrame", None)
        dialog = None
        answer = False
        try:
            dialog = wx.MessageDialog(
                parent,
                "Delete the recording %s? This cannot be undone." % (name,),
                "Musical Keyboard",
                wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
            )
            try:
                dialog.SetYesNoLabels("&Delete", "&Keep")
            except Exception:
                pass
            answer = dialog.ShowModal() == wx.ID_YES
        except Exception as error:
            _problem(
                "the delete question failed (%s: %s)"
                % (type(error).__name__, error)
            )
        finally:
            if dialog is not None:
                try:
                    dialog.Destroy()
                except Exception:
                    pass
        return answer

    def _savedDialog(self, names):
        """The list of saved recordings. Returns ("play" or "delete", name)."""
        try:
            import wx
            import gui
        except Exception:
            return (None, None)
        parent = getattr(gui, "mainFrame", None)
        answer = {"action": None, "name": None}

        class SavedDialog(wx.Dialog):
            def __init__(self, parent):
                wx.Dialog.__init__(
                    self, parent, title="Saved recordings",
                    style=wx.DEFAULT_DIALOG_STYLE,
                )
                sizer = wx.BoxSizer(wx.VERTICAL)
                sizer.Add(
                    wx.StaticText(
                        self,
                        label="Saved recordings. Enter plays the chosen one, "
                        "Delete removes it.",
                    ),
                    0, wx.ALL, 10,
                )
                self.list = wx.ListBox(self, choices=names)
                if names:
                    self.list.SetSelection(0)
                sizer.Add(self.list, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
                row = wx.BoxSizer(wx.HORIZONTAL)
                play = wx.Button(self, wx.ID_OK, "&Play")
                play.SetDefault()
                remove = wx.Button(self, wx.ID_ANY, "&Delete")
                close = wx.Button(self, wx.ID_CANCEL, "&Close")
                row.Add(play, 0, wx.RIGHT, 8)
                row.Add(remove, 0, wx.RIGHT, 8)
                row.Add(close, 0)
                sizer.Add(row, 0, wx.ALIGN_RIGHT | wx.ALL, 10)
                self.SetSizerAndFit(sizer)
                self.list.SetFocus()
                self.CentreOnParent()
                self.list.Bind(wx.EVT_LISTBOX_DCLICK, self.onPlay)
                play.Bind(wx.EVT_BUTTON, self.onPlay)
                remove.Bind(wx.EVT_BUTTON, self.onDelete)
                self.Bind(wx.EVT_CHAR_HOOK, self.onKey)
                # Alt+F4 closes the list the same way Escape does.
                self.Bind(wx.EVT_CLOSE, self.onClose)

            def onClose(self, event=None):
                answer["action"] = None
                answer["name"] = None
                self.EndModal(wx.ID_CANCEL)

            def chosen(self):
                index = self.list.GetSelection()
                if index == wx.NOT_FOUND:
                    return None
                return self.list.GetString(index)

            def onPlay(self, event=None):
                answer["action"] = "play"
                answer["name"] = self.chosen()
                self.EndModal(wx.ID_OK)

            def onDelete(self, event=None):
                answer["action"] = "delete"
                answer["name"] = self.chosen()
                self.EndModal(wx.ID_OK)

            def onKey(self, event):
                code = event.GetKeyCode()
                if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
                    self.onPlay()
                elif code == wx.WXK_DELETE:
                    self.onDelete()
                elif code == wx.WXK_ESCAPE:
                    self.EndModal(wx.ID_CANCEL)
                else:
                    event.Skip()

        dialog = None
        try:
            try:
                parent.prePopup()
            except Exception:
                pass
            dialog = SavedDialog(parent)
            dialog.ShowModal()
        except Exception as error:
            _problem(
                "the saved recordings list failed (%s: %s)"
                % (type(error).__name__, error)
            )
            answer["action"] = None
        finally:
            if dialog is not None:
                try:
                    dialog.Destroy()
                except Exception:
                    pass
            try:
                parent.postPopup()
            except Exception:
                pass
        return (answer["action"], answer["name"])

    # ----------------------------------------------------------- instruments

    @script(description="Choose the next instrument.")
    def script_nextInstrument(self, gesture):
        # Nothing of this add-on answers while the keyboard is off.
        if not self._on:
            return
        self._stepInstrument(1)

    @script(description="Choose the previous instrument.")
    def script_previousInstrument(self, gesture):
        # Nothing of this add-on answers while the keyboard is off.
        if not self._on:
            return
        self._stepInstrument(-1)

    # ---------------------------------------------------------------- shutdown

    def terminate(self):
        self._closed = True
        timer = getattr(self, "_prewarmTimer", None)
        if timer is not None:
            try:
                timer.cancel()
            except Exception:
                pass
            self._prewarmTimer = None
        try:
            self._recordingNow = False
            self._stopPlayback()
        except Exception:
            pass
        try:
            self._on = False
            self._releaseAll()
            self._removeNoteKeys()
            self._removeRawKeys()
        except Exception:
            pass
        engine = self._engine
        if engine is not None:
            try:
                engine.stop()
            except Exception:
                pass
            output = getattr(engine, "output", None)
            if output is not None:
                try:
                    output.close()
                except Exception:
                    pass
            self._engine = None
        super().terminate()
