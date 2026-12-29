"""Asynchronous persistence for failed and long-running parse tasks."""
import atexit
import json
import os
import queue
import threading
import time
import multiprocessing


class ExceptionRecorder:
    def __init__(self, path=None):
        self.path = path or os.getenv("PARSE_EXCEPTION_LOG", "logs/parse_exceptions.jsonl")
        # Fork keeps the recorder child from importing the application and
        # creating another recorder process during service startup.
        context = multiprocessing.get_context("fork")
        self._queue = context.Queue()
        self._process = context.Process(target=self._run, daemon=True)
        self._process.start()
        atexit.register(self.close)

    def record(self, kind, payload=None, error=None, **extra):
        item = {"timestamp": time.time(), "kind": kind, "payload": payload or {},
                "error": str(error) if error else None, **extra}
        try:
            self._queue.put_nowait(item)
        except (queue.Full, OSError):
            pass

    def _run(self):
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as output:
            while True:
                item = self._queue.get()
                if item is None:
                    break
                output.write(json.dumps(item, ensure_ascii=False) + "\n")
                output.flush()

    def close(self):
        if self._process.is_alive():
            try:
                self._queue.put_nowait(None)
                self._process.join(timeout=2)
            except (OSError, ValueError):
                pass


exception_recorder = ExceptionRecorder()
