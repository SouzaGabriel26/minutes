"""Pure domain types: no disk, Markdown or JSON knowledge lives here.

Every type is a frozen dataclass, so values can be shared and used as dict keys
without anyone mutating them behind your back. File formats are handled in
`minutes.formats`.
"""
