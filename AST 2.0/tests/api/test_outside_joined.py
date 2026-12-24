"""
test_outside_joined.py - what is known about people goes on to every dataset that was made from a file, and to its other files, also after a deletion
in between; an AI program outside of the app then gets no figures of them. The other half of test_outside_together.py, with the same helpers.

Run from the "AST 2.0" folder:   python -m tests.api.test_outside_joined
"""
from tests.api import test_outside_together

if __name__ == "__main__":
    test_outside_together.main(joins=True)
