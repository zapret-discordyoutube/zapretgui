"""Commands of the program: the only door between the core and everybody who wants something from it.

    core (features, runtime, settings)  <-  cli (this package)  <-  the window (ui/ folders)
                                                                <-  zapret-cli, agents, tests

The window does nothing itself: a button gives a command (``bus.CommandBus``) and shows the answer. ``zapret-cli`` gives the
same command from outside to the program that is already running. So what an agent checks by a command is what the button
does. The core knows neither of them; this package knows nothing about widgets. ``app.architecture_checks`` holds the
direction (check_layers, check_window_gives_commands, check_core_reads).

Channel: ``server`` listens on ``platforms.base.CommandChannel``, ``dispatcher`` finds the command in ``catalog``. The clients
only carry words: ``exe\\zapret-cli.exe`` on Windows (tools/zapret_cli/zapret_cli.c), ``client`` on Linux.
"""
