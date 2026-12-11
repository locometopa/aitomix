"""Loads songs onto decks off the GUI thread (no Qt in here, so it can be tested alone).

DeckLoader.start(chan, path) decodes in a worker thread and reports through
deliver(kind, chan, seq, payload), which is called FROM THAT THREAD (the window turns it into a
queued signal):
    "partial"  the first seconds are ready, the song can already be shown and played
               (only for songs already in the analysis index); payload = dict as Deck.analyse()
    "done"     everything is decoded; payload = the final dict (for a "partial" load the same audio,
               now complete, in a buffer of the exact length)
    "failed"   payload = error text
Starting another load for the same deck cancels the previous one: nothing more is delivered for it.
"""
import threading

from audio_engine import LoadCancelled, analyse_progressive


class DeckLoader:
    def __init__(self, deliver):
        self.deliver = deliver
        self._seq: dict[int, int] = {}
        self._lock = threading.Lock()

    def is_current(self, chan: int, seq: int) -> bool:
        with self._lock:
            return self._seq.get(chan) == seq

    def cancel(self, chan: int):
        with self._lock:
            self._seq[chan] = self._seq.get(chan, 0) + 1

    def start(self, chan: int, path: str) -> int:
        with self._lock:
            seq = self._seq.get(chan, 0) + 1
            self._seq[chan] = seq
        threading.Thread(target=self._run, args=(chan, seq, path), name=f"load-{chan}", daemon=True).start()
        return seq

    def _emit(self, kind: str, chan: int, seq: int, payload):
        if self.is_current(chan, seq):
            self.deliver(kind, chan, seq, payload)

    def _run(self, chan: int, seq: int, path: str):
        try:
            a = analyse_progressive(path, lambda p: self._emit("partial", chan, seq, p),
                                    cancelled=lambda: not self.is_current(chan, seq))
            self._emit("done", chan, seq, a)
        except LoadCancelled:
            pass
        except Exception as e:
            self._emit("failed", chan, seq, str(e))
