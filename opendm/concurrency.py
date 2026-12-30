from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from vmem import virtual_memory
import os
import sys
try:
    import Queue as queue
except:
    import queue
import threading
import time
from opendm import log

def get_max_memory(minimum = 5, use_at_most = 0.5):
    """
    :param minimum minimum value to return (return value will never be lower than this)
    :param use_at_most use at most this fraction of the available memory. 0.5 = use at most 50% of available memory
    :return percentage value of memory to use (75 = 75%).
    """
    return max(minimum, (100 - virtual_memory().percent) * use_at_most)

def get_max_memory_mb(minimum = 100, use_at_most = 0.5):
    """
    :param minimum minimum value to return (return value will never be lower than this)
    :param use_at_most use at most this fraction of the available memory. 0.5 = use at most 50% of available memory
    :return value of memory to use in megabytes.
    """
    return max(minimum, (virtual_memory().available / 1024 / 1024) * use_at_most)

def has_memory_for(point_cloud, tasks):
    """
    Is there enough free memory to run tasks that load a compressed point cloud (.laz) side by side?
    This is a cautious estimate, points take up to about 20 times more space in memory.
    """
    size = os.path.getsize(point_cloud) if os.path.isfile(point_cloud) else 0
    return virtual_memory().available > tasks * (size * 20 + 2 * 1024 ** 3)

def get_total_memory():
    return virtual_memory().total

def parallel_map(func, items, max_workers=1, single_thread_fallback=True):
    """
    Our own implementation for parallel processing
    which handles gracefully CTRL+C and reverts to 
    single thread processing in case of errors
    :param items list of objects
    :param func function to execute on each object
    """
    global error
    error = None

    def process_one(q):
        func(q)

    def worker():
        global error

        while True:
            (num, q) = pq.get()
            if q is None or error is not None:
                pq.task_done()
                break

            try:
                process_one(q)
            except Exception as e:
                error = e
            finally:
                pq.task_done()

    if max_workers > 1:
        use_single_thread = False
        pq = queue.PriorityQueue()
        threads = []
        for i in range(max_workers):
            t = threading.Thread(target=worker)
            t.start()
            threads.append(t)

        i = 1
        for t in items:
            pq.put((i, t))
            i += 1

        def stop_workers():
            for i in range(len(threads)):
                pq.put((-1, None))
            for t in threads:
                t.join()

        # block until all tasks are done
        try:
            while pq.unfinished_tasks > 0:
                time.sleep(0.5)
        except KeyboardInterrupt:
            print("CTRL+C terminating...")
            stop_workers()
            sys.exit(1)

        stop_workers()

        if error is not None and single_thread_fallback:
            # Try to reprocess using a single thread
            # in case this was a memory error
            log.ODM_WARNING("Failed to run process in parallel, retrying with a single thread...")
            use_single_thread = True
    else:
        use_single_thread = True

    if use_single_thread:
        # Boring, single thread processing
        for q in items:
            process_one(q)


@contextmanager
def run_in_background(task):
    """
    Run a task (mostly waiting on an external program) while the body of the
    with statement runs, then wait for it. If it fails it is run again on its
    own, in case it ran out of memory because of the body.
    """
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(task)
        yield

    if future.exception() is not None:
        log.ODM_WARNING("A background task failed (%s), will retry it on its own" % future.exception())
        task()


class BackgroundTask:
    """
    A task (mostly waiting on an external program) that keeps running while the
    following stages are processed, until something needs its result.
    """
    def __init__(self, name, task):
        self.name = name
        self.task = task
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.future = self.pool.submit(task)

    def wait(self):
        """
        Wait for the task to finish. If it failed it is run again on its own,
        in case it ran out of memory because of what was running next to it.
        """
        self.pool.shutdown(wait=True)
        if self.future.exception() is not None:
            log.ODM_WARNING("%s failed in the background (%s), will retry it on its own" % (self.name, self.future.exception()))
            self.task()


def start_background_task(outputs, name, task):
    """
    Start a task that can go on after the current stage. Call wait_for_background_task
    before using what it makes, or changing what it reads.
    All tasks are waited for at the end of the last stage.
    """
    wait_for_background_task(outputs, name)
    outputs.setdefault('background_tasks', {})[name] = BackgroundTask(name, task)


def wait_for_background_task(outputs, name=None):
    """
    Wait for a task by name, or for all of them. Does nothing if it is not running.
    """
    tasks = outputs.get('background_tasks', {})
    for n in ([name] if name is not None else list(tasks)):
        task = tasks.pop(n, None)
        if task is not None:
            task.wait()


def run_side_by_side(tasks):
    """
    Run independent tasks (mostly waiting on external programs) at the same time.
    A task that fails is run again on its own, in case it ran out of memory
    because of the others.
    """
    if len(tasks) < 2:
        for task in tasks:
            task()
        return

    failed = []
    with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
        futures = [(pool.submit(task), task) for task in tasks]
        for future, task in futures:
            if future.exception() is not None:
                log.ODM_WARNING("A parallel task failed (%s), will retry it on its own" % future.exception())
                failed.append(task)

    for task in failed:
        task()
