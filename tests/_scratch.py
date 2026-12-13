"""Scratch directories that work inside the workspace sandbox.

Every test suite needs a throwaway directory. The obvious spelling,
``tempfile.mkdtemp()``, is wrong here for two independent reasons, and the
suites that were written later hit both:

1. **Wrong location.** The OS temp dir (``C:\\Users\\...\\AppData\\Local\\Temp``,
   ``/tmp``, ``$TMPDIR``) lives outside the workspace, so the sandbox denies it.
2. **Wrong permissions.** ``mkdtemp`` deliberately creates mode 0700. On Windows
   that is expressed through an ACL that omits the inherited entries, and the
   workspace ACL then refuses to descend into it -- so the directory *exists*
   and *stat*s as 0777 while ``open()`` inside it raises ``PermissionError``.
   Setting ``TMPDIR`` does not help: the problem is the mode, not the path.

``tests/test_kernel.py`` and ``tests/test_serve.py`` each solved this privately
by building names by hand under ``.lens-test-tmp/``. That worked, but every new
suite re-learned the lesson; the six suites added afterwards still called
``tempfile.mkdtemp`` and therefore failed 51 cases on a clean checkout. This
module is that solution in one place, so the next suite gets it for free:

    from tests._scratch import mkdtemp, TemporaryDirectory

    d = mkdtemp(prefix="studio-")          # lives under .lens-test-tmp/
    with TemporaryDirectory() as tmp:      # same, cleaned up on exit
        ...

``.lens-test-tmp/`` is gitignored. Nothing here is collected by unittest.
"""

from __future__ import annotations

import atexit
import os
import shutil
import uuid

#: Repository root -- ``tests/`` is one level down. Resolved from this file so
#: the helpers work regardless of the process's current directory.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

#: Where scratch directories live. Same name the kernel and serve suites
#: already use, and the same one ``.gitignore`` covers.
SCRATCH_ROOT = os.path.join(ROOT, ".lens-test-tmp")

_created: list[str] = []


def _root() -> str:
    os.makedirs(SCRATCH_ROOT, exist_ok=True)
    return SCRATCH_ROOT


def mkdtemp(prefix: str = "tmp-", suffix: str = "") -> str:
    """Create a fresh directory under the workspace and return its path.

    Mirrors ``tempfile.mkdtemp``'s signature for the two arguments callers
    actually pass, but creates with ``os.makedirs`` so the directory inherits
    the workspace ACL instead of getting mkdtemp's 0700.
    """
    path = os.path.join(_root(), f"{prefix}{uuid.uuid4().hex[:10]}{suffix}")
    os.makedirs(path, exist_ok=True)
    _created.append(path)
    return path


class TemporaryDirectory:
    """Context manager counterpart of :func:`mkdtemp`.

    Accepts and ignores ``prefix``/``suffix``/``dir`` so a call site can keep
    its original keyword arguments; the location is always the workspace.
    """

    def __init__(self, suffix: str = "", prefix: str = "tmp-", dir: str | None = None):
        self.name = mkdtemp(prefix=prefix, suffix=suffix)

    def __enter__(self) -> str:
        return self.name

    def __exit__(self, *exc) -> None:
        self.cleanup()

    def cleanup(self) -> None:
        shutil.rmtree(self.name, ignore_errors=True)
        if self.name in _created:
            _created.remove(self.name)


def _cleanup_all() -> None:
    """Remove anything a test forgot, so runs do not accumulate directories."""
    for path in list(_created):
        shutil.rmtree(path, ignore_errors=True)
    _created.clear()


atexit.register(_cleanup_all)
