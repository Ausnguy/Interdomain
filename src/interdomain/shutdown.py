import signal


def stop_on_sigterm() -> None:
    """Make `docker stop` behave like Ctrl+C, so the loops clean up. Without a
    handler, Python as a container's first process ignores the signal."""

    def stop(_signal, _frame):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
