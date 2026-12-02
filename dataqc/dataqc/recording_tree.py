"""Discover complete recording directories and keep their relative identities."""
import os
from pathlib import Path


def recordings(root):
    root = Path(root).expanduser().resolve()
    if not root.is_dir():
        return []
    found = []
    for current, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(name for name in dirs if not name.startswith('.')
                         and not name.endswith('.partial')
                         and not (Path(current) / name).is_symlink())
        if 'episode.hdf5' in files or 'episode.h5' in files:
            folder = Path(current)
            if not folder.name.endswith('.partial'):
                found.append(folder)
            dirs[:] = []
    return sorted(found)


def relative_id(root, episode):
    root, episode = Path(root).resolve(), Path(episode).resolve()
    relative = episode.relative_to(root)
    return relative.as_posix() if relative.parts else episode.name


def report_home(episode):
    from . import config
    base = config.REAL_SOURCE_ROOT.resolve()
    root = Path(episode).expanduser().resolve()
    if root == base or root.is_relative_to(base):
        return base / '.qc_reports'
    return None
