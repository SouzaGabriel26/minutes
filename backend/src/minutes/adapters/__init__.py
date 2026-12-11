"""Concrete implementations of `minutes.ports`: the filesystem, later whisper.cpp and `claude -p`.

- `local_folder`: `LocalFolderRepository`, today's one-folder-per-meeting layout.
- `speexdsp`: `SpeexDSP`, the echo canceller from Homebrew's libspeexdsp (ctypes).
"""
