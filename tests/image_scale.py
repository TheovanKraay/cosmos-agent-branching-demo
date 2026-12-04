"""Disposable SDK scale trial. No coding agent sessions or production data."""
import base64
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from time import monotonic

from azure.cosmos import CosmosClient, PartitionKey
from client import Session
from probe import KEY


SEED = 1000
WRITES = 200


def connect(url):
    return CosmosClient(url, credential=base64.b64encode(KEY).decode(),
                        enable_endpoint_discovery=False, retry_write=0)


def run(width):
    start = monotonic()
    with Session() as session:
        base = session.base
        with connect(session.call("start", base)) as sdk:
            orders = sdk.create_database("scale").create_container(
                "orders", partition_key=PartitionKey(path="/id"))
            for i in range(SEED):
                orders.create_item({"id": str(i), "value": "base"})
        session.call("stop", base)
        session.call("seal", base)
        branches = [session.call("fork", base) for _ in range(width)]
        urls = [session.call("start", b) for b in branches]
        if len(set(urls)) != width:
            raise RuntimeError("Branch endpoints are not distinct")
        ready = monotonic()
        barrier = Barrier(width, timeout=90)

        def worker(n):
            with connect(urls[n]) as sdk:
                orders = sdk.get_database_client("scale").get_container_client("orders")

                def verify(i, expected):
                    if orders.read_item(str(i), partition_key=str(i))["value"] != expected:
                        raise RuntimeError("Wrong value on isolated branch")

                verify(SEED-1, "base")
                barrier.wait()
                begin = monotonic()
                for i in range(WRITES):
                    verify(i, "base")
                    orders.replace_item(str(i), {"id": str(i), "value": n})
                    verify(i, n)
                end = monotonic()
                barrier.wait()
                for i in range(WRITES):
                    verify(i, n)
                return begin, end

        with ThreadPoolExecutor(width) as pool:
            windows = list(pool.map(worker, range(width)))
        first, last = zip(*windows)
        if max(first) >= min(last):
            raise RuntimeError("No common overlap across workers")
        for b in branches:
            session.call("stop", b)
    elapsed = max(last) - min(first)
    print(f"SDK scale: {width} workers; {SEED} seeded orders; {width*WRITES} verified "
          f"replacements; setup {ready-start:.1f}s; mixed SDK ops/s "
          f"{3*width*WRITES/elapsed:.1f}; total including cleanup {monotonic()-start:.1f}s")


if __name__ == "__main__":
    for workers in (2, 4):
        run(workers)
