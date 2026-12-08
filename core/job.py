def terminate_process(proc):
    if proc.poll() is None:
        try:
            proc.terminate()
        except OSError:
            if proc.poll() is None:
                raise


class Job:
    """Cancellation state for one conversion or download batch."""

    def __init__(self):
        self.stop = False
        self.proc = None

    def cancel(self):
        self.stop = True
        proc = self.proc
        if proc is not None:
            terminate_process(proc)
