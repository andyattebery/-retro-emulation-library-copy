"""Library layouts: where each platform keeps a system's ROMs, BIOS and artwork.

`documents` reads and checks the JSON under `discovered/library_layouts/`; `library_layout`'s
`LibraryLayout`, exported here, answers per System from one of them.
"""

from library.library_layouts.library_layout import LibraryLayout

__all__ = ["LibraryLayout"]
