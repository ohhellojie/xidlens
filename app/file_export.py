"""Save exported text without changing line endings or truncating old files."""
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def export_target(path):
    """Replace the destination only after the whole export has been verified."""
    target = Path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='wb', dir=target.parent, prefix='.xidlens-',
                                         suffix='.pending', delete=False) as stream:
            temporary = Path(stream.name)
            yield stream
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def save_export(path, text):
    with export_target(path) as stream:
        stream.write(text.encode('utf-8-sig'))
