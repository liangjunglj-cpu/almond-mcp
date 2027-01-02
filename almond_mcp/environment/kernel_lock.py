"""One parallel numba kernel at a time, for the whole process.

numba's macOS wheels bring only its "workqueue" threads, which end the whole process (the MCP server and every
job in it) when two background studies call in at once. Each call uses every core anyway, so taking turns costs
next to nothing. Every ``parallel=True`` kernel is called under this lock, for one short call at a time.
"""
import threading

KERNEL_LOCK = threading.Lock()
