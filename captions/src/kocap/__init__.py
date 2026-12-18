"""kocap: real-time Korean captions for Madden NFL 27 commentary by matching game audio against a clip catalog.

Modules
  features  shared feature contract (32-band log spectrum, 16 kHz, 10 ms hop) + streaming extractor
  catalog   loads the per-bank catalog shards (clips_<bank>.tsv + feats_<bank>.npz) and the Korean table
  index     anchor-embedding IVF index + clip relations (duplicate groups, confusable siblings, unique points)
  matcher   streaming matcher: retrieval -> alignment tracking -> commit rules -> caption events
  capture   WASAPI loopback capture (pyaudiowpatch) -> 16 kHz mono blocks
  overlay   PySide6 caption window (frameless, click-through, topmost, bottom-center)
  gamewatch Madden27.exe process detection
"""
