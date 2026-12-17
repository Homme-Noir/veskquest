"""veskquest: make the Discord desktop app detect a game as running, for Discord Quests (Linux and Windows).

Package layout (dependencies point downwards only):

* ``ui`` and ``cli``  - terminal presentation, prompts and the command line.
* ``services``        - use cases: finding games, launching, the queue, history.
* ``infra``           - the outside world: /proc, files, Discord's API, clients.
* ``domain``          - pure data and rules, no I/O.
"""

__version__ = "2.0.0"
