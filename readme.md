# Musical Keyboard

Musical Keyboard turns the keys of your computer keyboard into an instrument.
It plays 35 instruments through NVDA's own sound output, so it needs no other program.

## Switching it on and off

Press **NVDA+Shift+L**. NVDA says "Musical keyboard on" and the name of the instrument. Press it again to switch it off.

While the keyboard is on, the keys play notes and do not type into the window underneath. While it is off, your keyboard types normally, and no shortcut in this document does anything except **NVDA+Shift+L**.

## The keys

The lower row: Z is C, S is C sharp, X is D, D is D sharp, C is E, V is F, G is F sharp, B is G, H is G sharp, N is A, J is A sharp, M is B.

The upper row: Q is C, 2 is C sharp, W is D, 3 is D sharp, E is E, R is F, 5 is F sharp, T is G, 6 is G sharp, Y is A, 7 is A sharp, U is B, I is the C above, 9 is C sharp, O is D, 0 is D sharp, P is E.

The keys beside the comma: the comma is C, L is C sharp, the full stop is D, the semicolon is D sharp, the slash is E.

A note rings while its key is held. The keys 1, 4 and 8, the minus key, the apostrophe and the F, A and K keys make no sound; they are held back so they cannot type into the window underneath while the keyboard is on.

## Shortcuts

These work only while the musical keyboard is on, except the switch.

### Switch

- NVDA+Shift+L switch the musical keyboard on and off.

### The instrument you are playing

- NVDA+Shift+Control+I open the instrument list.
- NVDA+Shift+Control+Right arrow choose the next instrument.
- NVDA+Shift+Control+Left arrow choose the previous instrument.

### A second instrument underneath

- NVDA+Shift+K switch the second instrument on and off.
- NVDA+Shift+Control+K open the list of second instruments.
- NVDA+Shift+Alt+Right arrow make the second instrument louder.
- NVDA+Shift+Alt+Left arrow make the second instrument quieter.

### Octave and volume

- NVDA+Shift+Up arrow move the keys up an octave.
- NVDA+Shift+Down arrow move the keys down an octave.
- NVDA+Shift+Right arrow make the keyboard louder.
- NVDA+Shift+Left arrow make the keyboard quieter.

### Sustain

- NVDA+Shift+Space switch the sustain pedal on and off.

### Recording

- NVDA+Shift+R record what you play, and stop recording.
- NVDA+Shift+P play back what you recorded, and stop the playback.
- NVDA+Shift+Alt+R open the list of saved recordings, to play or delete one.

### Help

- NVDA+Shift+H read this list of shortcuts aloud.

## The instruments

Beep, Piano, Electric piano, Organ, Church organ, Harpsichord, Harmonium, Accordion, Harmonica, Distortion guitar, Acoustic guitar, Ukulele, Electric guitar, Bass guitar, Harp, Sitar, Santoor, Dan tranh, Violin, Cello, String ensemble, Flute, Saxophone, Trumpet, Clarinet, Choir, Choir aah, Marimba, Xylophone, Glockenspiel, Vibraphone, Steel pan, Balafon, Banjo and Synth pad.

Beep sounds for about a third of a second and then stops, whether you hold the key or tap it. Every other instrument rings while its key is held. A note that was not recorded on its own is made from the nearest recorded note, and every key is in tune. The instrument, the second instrument, the volume and the sustain setting are remembered for next time.

## Recording

Press **NVDA+Shift+R** to start recording, and again to stop. When you stop, a window asks for a name: press Save to keep the recording, or Don't save to throw it away.

**NVDA+Shift+P** plays back the recording you have just made. **NVDA+Shift+Alt+R** lists the recordings you have saved: choose one and press Enter to play it, or press Delete to remove it, which asks first.

Saved recordings are kept in NVDA's own settings folder, so they are still there after NVDA or this add-on is updated.

## If something does not work

No sound at all: check that NVDA has sound, by trying another NVDA sound. A shortcut does nothing, or a key types instead of playing: the musical keyboard is off. A note is late the first time you choose an instrument: its recordings are still being read, and choosing it again is instant.

Every problem is also written to the NVDA log, with the name of the file and the error.

## Where the sounds come from

Every instrument is played from recordings of the real instrument, from free sample libraries whose licences allow them to be used inside software. The libraries and their licences are listed in `license.txt` in the add-on folder.

## Contact

Pawan Kumar  
Email: [pawanpianoartist@gmail.com](mailto:pawanpianoartist@gmail.com)  
Telegram: [@pawan_ks](https://t.me/pawan_ks)
