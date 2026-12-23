"""
test_ai_gate_retries.py - the checks of test_ai_gate.py for the case that the code of the AI fails first, so a second text goes out that
quotes the error.

Run from the "AST 2.0" folder:   python -m tests.api.test_ai_gate_retries
"""

if __name__ == "__main__":
    from tests.api import test_ai_gate
    test_ai_gate.main(rounds=(True,), policy=False)
