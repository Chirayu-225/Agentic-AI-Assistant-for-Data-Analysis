"""
job_worker.py - a real worker in a process of its own, for the tests: python -m tests.support.job_worker [--with-parent]

Being in the tests package keeps it away from real data and from .env. The embedding model is a stand-in. What the test wants of it
comes in the environment:
    AST_TEST_HOLD      a word: a text that has it stops at its embedding stage until the file AST_TEST_GO exists
    AST_TEST_LIBRARY   not empty: the library of the real model is loaded before the first text
    AST_TEST_LEASE     "lease,renew" in seconds, shorter than the app's
    AST_TEST_AI_LOG    the AI is a stand-in too, and each call is written to this file (fake_ai.py, also for AST_TEST_AI_HOLD)
It says the number of its process and each text it embeds, and otherwise what the worker says.
"""
import hashlib
import os
import sys
import time


def stand_in():
    import numpy as np
    from rag import rag_engine
    word, go = os.environ.get("AST_TEST_HOLD", ""), os.environ.get("AST_TEST_GO", "")

    class Model:
        def encode(self, batch, **k):
            if os.environ.get("AST_TEST_LIBRARY"):
                import sentence_transformers            # noqa: F401 - the real one. The model itself is not loaded
            print(f"EMBEDDING {batch[0].split()[0] if len(batch) else ''}", flush=True)
            while word and any(word in t for t in batch) and not os.path.exists(go):
                time.sleep(0.02)
            return np.array([[b / 255 for b in hashlib.sha256(t.encode()).digest()[:8]] for t in batch])
    rag_engine.get_embed_model = lambda: Model()


if __name__ == "__main__":
    stand_in()
    print(f"PROCESS {os.getpid()}", flush=True)
    from jobs import worker
    from storage import job_queue
    if os.environ.get("AST_TEST_AI_LOG"):
        from tests.support import fake_ai
        fake_ai.install()
    worker._start_small()
    if os.environ.get("AST_TEST_LEASE"):
        job_queue.LEASE_S, job_queue.RENEW_S = (int(float(x)) if i == 0 else float(x) for i, x in enumerate(os.environ["AST_TEST_LEASE"].split(",")))
    worker.start_warmup = lambda: None
    worker.LOOK_EVERY_S = 0.1
    sys.exit(worker.main(sys.argv[1:]))
