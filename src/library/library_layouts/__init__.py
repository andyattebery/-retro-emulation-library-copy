"""Library layouts: where each platform keeps a system's ROMs, BIOS and artwork.

`documents` reads and checks the JSON under `discovered/library_layouts/`; `library_layout`'s
`LibraryLayout` answers per System from one of them, and `open_layout` builds one by name.
"""

from library.library_layouts.library_layout import LibraryLayout, layout_names, open_layout

__all__ = ["LibraryLayout", "layout_names", "open_layout"]
