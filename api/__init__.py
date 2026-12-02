"""HTTP layer for the Cobalt Creek agent.

``cobalt/`` holds the graded work -- the tools, the bounded agent loop and the
confirmation gate. This package only moves that work over HTTP so a React
front end can drive it. Nothing in here makes a product decision; if behaviour
differs between this API and ``app.py``, the API is wrong.
"""
