"""Where Masoud keeps his things on this PC: his settings, the words you taught him, what he
heard, his voice cache, the log, and his temp files.

    MASOUD_HOME          if set (e.g. D:\\masoud\\home when the system drive is full)
    %LOCALAPPDATA%\\masoud otherwise

His temp files (edge-tts, ffmpeg, the ear's recordings) go to its "tmp" folder, not the
system temp, so a full C: drive does not silence him.
"""
import os
import tempfile
from pathlib import Path

HOME = Path(os.environ.get("MASOUD_HOME") or Path(os.environ.get("LOCALAPPDATA", tempfile.gettempdir())) / "masoud")
TMP = HOME / "tmp"

try:
    TMP.mkdir(parents=True, exist_ok=True)
    tempfile.tempdir = str(TMP)                 # this process
    os.environ["TMP"] = os.environ["TEMP"] = str(TMP)   # and the programs it starts (ffmpeg, Whisper)
except OSError:
    pass                                        # read-only or missing drive: the system temp
