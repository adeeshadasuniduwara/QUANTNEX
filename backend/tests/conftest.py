"""Give the test run its own throwaway SQLite database so persistent local data
(backend/quantnex.db) cannot make tests fail on a second run."""
import os
import tempfile

if "DATABASE_URL" not in os.environ:
    _fd, _path = tempfile.mkstemp(prefix="quantnex-test-", suffix=".db")
    os.close(_fd)
    os.environ["DATABASE_URL"] = f"sqlite:///{_path}"
