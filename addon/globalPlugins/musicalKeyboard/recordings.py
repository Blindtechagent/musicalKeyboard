"""Recordings kept on disk, so a recording outlives NVDA.

One JSON file holds them all, keyed by the name he gave. It lives in NVDA's
user configuration folder rather than in the add-on folder, so updating or
reinstalling the add-on leaves the recordings where they are.

Format:

    {"version": 1,
     "recordings": {
        "Evening raga": {
            "created": "2026-12-17T09:12:00",
            "notes": 42,
            "seconds": 31.5,
            "events": [[0.0, "on", "sitar", "C4", false],
                       [0.35, "off", "sitar", "C4", false], ...]}}}

An event is: seconds from the start of the recording, "on" or "off", the
instrument it was played with, the note, and whether it was the layer.
"""
import json
import os
import tempfile

FILE_NAME = "recordings.json"
FOLDER_NAME = "musicalKeyboard"
VERSION = 1


def folder(configPath):
    """The folder recordings are kept in."""
    return os.path.join(configPath, FOLDER_NAME)


def path(configPath):
    """The file recordings are kept in."""
    return os.path.join(folder(configPath), FILE_NAME)


def empty():
    return {"version": VERSION, "recordings": {}}


def _cleanEvent(event):
    """One event, checked and put in its stored shape, or None."""
    try:
        when, kind, instrumentId, note = event[0], event[1], event[2], event[3]
        layer = bool(event[4]) if len(event) > 4 else False
    except Exception:
        return None
    if kind not in ("on", "off"):
        return None
    try:
        when = round(float(when), 4)
    except (TypeError, ValueError):
        return None
    if not isinstance(note, str) or not note:
        return None
    if not isinstance(instrumentId, str) or not instrumentId:
        return None
    return [when, kind, instrumentId, note, layer]


def make(name, events, created=None):
    """A recording in its stored shape, or None if there is nothing to keep."""
    cleaned = []
    for event in events or []:
        item = _cleanEvent(event)
        if item is not None:
            cleaned.append(item)
    if not cleaned:
        return None
    cleaned.sort(key=lambda item: item[0])
    notes = len([item for item in cleaned if item[1] == "on" and not item[4]])
    seconds = round(cleaned[-1][0], 3)
    return {
        "created": created or "",
        "notes": notes,
        "seconds": seconds,
        "events": cleaned,
    }


def load(filePath):
    """Every saved recording. A file that cannot be read gives an empty set."""
    data = empty()
    try:
        with open(filePath, "r") as handle:
            raw = json.load(handle)
    except Exception:
        return data
    if not isinstance(raw, dict):
        return data
    recordings = raw.get("recordings")
    if not isinstance(recordings, dict):
        return data
    for name, recording in recordings.items():
        if not isinstance(name, str) or not name:
            continue
        if not isinstance(recording, dict):
            continue
        events = recording.get("events")
        if not isinstance(events, list):
            continue
        cleaned = make(name, events, recording.get("created") or "")
        if cleaned is not None:
            data["recordings"][name] = cleaned
    return data


def save(filePath, data):
    """Write the whole file at once, so a crash cannot leave it half written."""
    directory = os.path.dirname(filePath)
    if directory and not os.path.isdir(directory):
        os.makedirs(directory)
    text = json.dumps(data, indent=1, sort_keys=True)
    handle = tempfile.NamedTemporaryFile(
        mode="w", dir=directory or ".", prefix="recordings-", suffix=".tmp",
        delete=False,
    )
    try:
        handle.write(text)
        handle.close()
        os.replace(handle.name, filePath)
    except Exception:
        try:
            handle.close()
        except Exception:
            pass
        try:
            os.unlink(handle.name)
        except Exception:
            pass
        raise


def names(data):
    """The saved names, in the order he should hear them."""
    return sorted(data.get("recordings", {}), key=lambda name: name.lower())


def describe(recording):
    """A short spoken description: notes and length."""
    notes = recording.get("notes", 0)
    seconds = recording.get("seconds", 0)
    length = "%.0f seconds" % (seconds,) if seconds >= 1 else "under a second"
    return "%d notes, %s" % (notes, length)
