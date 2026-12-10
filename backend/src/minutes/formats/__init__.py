"""Codecs between today's meeting files and domain types.

Every function is pure (`str` in, domain objects out, or the reverse): no file
IO, so adapters decide when and how to touch the disk. Decoders raise
`ValueError` on malformed input. Pydantic's `ValidationError` is a `ValueError`
subclass, so callers can catch `ValueError` for every codec.
"""
