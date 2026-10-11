"""Library layouts: where each platform keeps a system's ROMs, BIOS and artwork.

What `copy-library` and the provisioner (retro-emulation-scripts) read: `documents` (the JSON under
`discovered/library_layouts/`) and `library_layout` (`LibraryLayout`, asked per System), whose
classes are exported here. The command that wrote the JSON, `discover-library-layout`, stayed in
retro-emulation-scripts.

`docs/library-layouts.md` is the guide.
"""

from library.library_layouts.library_layout import (
    AndroidLibraryLayout,
    EsDeLibraryLayout,
    LibraryLayout,
    content_dir_for,
)

__all__ = ["AndroidLibraryLayout", "EsDeLibraryLayout", "LibraryLayout", "content_dir_for"]
