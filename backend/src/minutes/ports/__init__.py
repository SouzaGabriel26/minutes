"""Interfaces (`typing.Protocol`) the core depends on, such as a meeting repository,
a transcriber or an LLM client. The core imports only these, never the adapters.

- `repository`: `MeetingRepository`, where meetings are read from and outputs saved.
- `echo_canceller`: `EchoCanceller`, removes the speakers' echo from the mic.
"""
