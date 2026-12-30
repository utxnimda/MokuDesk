"""Read-only placement hints for new albums. No user-supplied root paths."""
from pathlib import Path
import os

from . import album_layout, service
from .yande_catalog import check_directory, text


def preview(title, folder_name=None):
    title = text(title, "title")
    formatted = album_layout.display_title(title)
    leaf = album_layout.display_title(text(folder_name, "folder_name", 150)) if folder_name is not None else formatted
    # Check the leaf even in an empty workspace.
    album_layout.validate_leaf(title, leaf)
    rows = service.list_albums({})["albums"]
    roots, owners = set(), {}
    for row in rows:
        home = Path(row.get("directory") or ".")
        root = album_layout.library_root(home)
        if root and any(Path(v["path"]).is_relative_to(home) for v in row["variants"]):
            roots.add(root)
            owners[home] = row["id"]
    items = []
    for root in sorted(roots)[:20]:
        path = album_layout.archive_path(root, title, leaf)
        occupied = next((p for p in (path, path.parent, root / leaf) if p in owners), None)
        entry = {"directory": str(path), "album_id": owners.get(occupied)}
        if occupied is not None:
            entry["registered_directory"] = str(occupied)
        try:
            check_directory(path)
            entry["status"] = ("registered" if occupied == path else
                               "occupied" if occupied or os.path.lexists(path) else "available")
        except (ValueError, OSError) as exc:
            entry.update(status="unavailable", reason=str(exc))
        items.append(entry)
    return {"title": formatted, "originalTitle": title, "bucket": album_layout.bucket(title),
            "items": items, "total": len(roots)}
