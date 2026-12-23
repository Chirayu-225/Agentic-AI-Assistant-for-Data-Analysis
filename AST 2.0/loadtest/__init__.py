"""
loadtest - many people at once, on this computer, with a stand-in for the AI. No quota is used and nothing leaves the computer.

    python -m loadtest.site      starts the app on port 8200 with a throwaway database, a temporary data folder and the stand-in
    python -m loadtest.run       starts it again and again, with 1 to 40 people of people.py, and checks what must hold (checks.py)
"""
