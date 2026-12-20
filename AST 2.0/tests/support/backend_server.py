"""
backend_server.py - the real backend on port 8100 for browser-level tests: python -m tests.support.backend_server

Being in the tests package keeps it away from real data and from .env (tests/__init__.py). Everything it needs comes from
the environment the test gives it.
"""
import api
import uvicorn

PORT = 8100

if __name__ == "__main__":
    api.start_warmup = lambda: None         # documents are not part of these tests
    uvicorn.run(api.app, host="127.0.0.1", port=PORT, log_level="warning")
