import base64
import sys
from contextlib import contextmanager

from azure.cosmos import CosmosClient, PartitionKey
from azure.cosmos.exceptions import CosmosBatchOperationError, CosmosResourceNotFoundError
from client import Session
from probe import KEY


@contextmanager
def inventory(url, *, seed=False):
    with CosmosClient(url, credential=base64.b64encode(KEY).decode(),
                      enable_endpoint_discovery=False, retry_write=0) as sdk:
        if seed:
            items = sdk.create_database("demo").create_container("stock", PartitionKey("/site"))
            for site, key, qty in [("east", "bike", 10), ("west", "bike", 20), ("east", "cart", 3)]:
                items.create_item({"id": key, "site": site, "qty": qty})
        else:
            items = sdk.get_database_client("demo").get_container_client("stock")
        yield items


def qty(items, site, key):
    return items.read_item(key, partition_key=site)["qty"]


def absent(items, site, key):
    try:
        items.read_item(key, partition_key=site)
    except CosmosResourceNotFoundError:
        return
    raise AssertionError(f"{site}/{key} should be absent")


def batch_rollback(s, edited, control):
    def row(key, value):
        return {"id": key, "site": "east", "qty": value}

    with inventory(s.call("start", edited)) as items:
        replace = ("replace", ("bike", row("bike", 9)))
        try:
            items.execute_item_batch([replace, ("create", (row("cart", 4),))], partition_key="east")
        except CosmosBatchOperationError as exc:
            assert exc.error_index == 1 and exc.operation_responses[1]["statusCode"] == 409
        else:
            raise AssertionError("Batch with a duplicate create should conflict")
        assert (qty(items, "east", "bike"), qty(items, "east", "cart")) == (10, 3)
        items.execute_item_batch([replace, ("replace", ("cart", row("cart", 4)))], partition_key="east")
        assert (qty(items, "east", "bike"), qty(items, "east", "cart")) == (9, 4)
    with inventory(s.call("start", control)) as items:
        assert (qty(items, "east", "bike"), qty(items, "east", "cart")) == (10, 3)
    s.call("stop", control)
    s.call("stop", edited)


def partition_delete(s, edited, control):
    with inventory(s.call("start", edited)) as items:
        items.delete_item("bike", partition_key="east")
        absent(items, "east", "bike")
        assert qty(items, "west", "bike") == 20
    s.call("stop", edited)
    s.call("seal", edited)
    child = s.call("fork", edited)
    with inventory(s.call("start", child)) as items:
        absent(items, "east", "bike")
        items.create_item({"id": "bike", "site": "east", "qty": 42})
    s.call("stop", child)
    with inventory(s.call("start", child)) as items:
        assert (qty(items, "east", "bike"), qty(items, "west", "bike")) == (42, 20)
    with inventory(s.call("start", control)) as items:
        assert (qty(items, "east", "bike"), qty(items, "west", "bike")) == (10, 20)
    s.call("stop", control)
    s.call("stop", child)


if __name__ == "__main__":
    scenario = {"batch_rollback": batch_rollback, "partition_delete": partition_delete}[sys.argv[1]]
    with Session() as session:
        with inventory(session.call("start", session.base), seed=True) as stock:
            assert qty(stock, "east", "bike") == 10
        session.call("stop", session.base)
        session.call("seal", session.base)
        scenario(session, session.call("fork", session.base), session.call("fork", session.base))
    print(f"{scenario.__name__}: verified, session closed")
