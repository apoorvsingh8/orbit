"""Retain a metadata reader across service ticks and retire it on reconfiguration."""

from workstreams.OS05.thread_activity import StdioActivityReader

from .model import require


class ActivitySession:
    def __init__(self):
        self.options = None
        self.reader = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def close(self):
        if self.reader is not None:
            self.reader.close()
            self.reader = None
        self.options = None

    def observe(self, root, thread_ids, *, executable, timeout):
        options = (root, executable, timeout)
        if self.options != options:
            self.close()
            self.reader = StdioActivityReader(executable, timeout=timeout)
            self.options = options
        result = self.reader.collect(root, thread_ids)
        require(result.get("source") == "codex_app_server_stdio", "Unexpected activity source")
        known = set(thread_ids)
        return [sample for sample in result["samples"] if sample["thread_id"] in known]


def observe(root, thread_ids, *, executable, timeout):
    with ActivitySession() as session:
        return session.observe(root, thread_ids, executable=executable, timeout=timeout)
