"""Compare SDK-visible results on a plain persistent volume and on a native fork."""
import base64
from contextlib import contextmanager
import http.client
import json
import re
import subprocess
import time
import uuid

from appliance_verify import IMAGE
from azure.core import MatchConditions
from azure.cosmos import CosmosClient, PartitionKey
from azure.cosmos.exceptions import CosmosHttpResponseError
from client import Session
from probe import KEY


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, timeout=180).strip()


@contextmanager
def plain(volume):
    cid = docker("create", "--mount", f"type=volume,source={volume},target=/data",
                 "--cpus", str(min(3, int(docker("info", "--format", "{{.NCPU}}")))),
                 "--memory", "6g", "--memory-swap", "6g", "--dns", "127.0.0.1",
                 "--security-opt", "no-new-privileges", "-e", "ENABLE_PACKAGE_UPDATE=false",
                 "-p", "127.0.0.1::8080", "-p", "127.0.0.1::8081", IMAGE,
                 "--data-path", "/data", "--protocol", "http", "--enable-explorer", "false",
                 "--enable-telemetry", "false")
    try:
        docker("start", cid)
        ready = docker("port", cid, "8080/tcp")
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            conn = http.client.HTTPConnection(ready, timeout=2)
            try:
                conn.request("GET", "/ready")
                if conn.getresponse().status == 200:
                    break
            except (OSError, http.client.HTTPException):
                pass
            finally:
                conn.close()
            time.sleep(.25)
        else:
            raise RuntimeError("Plain emulator not ready after 90 seconds")
        yield "http://" + docker("port", cid, "8081/tcp")
        docker("stop", "--timeout", "45", cid)
    finally:
        docker("rm", "-fv", cid)


def connect(url):
    return CosmosClient(url, credential=base64.b64encode(KEY).decode(),
                        enable_endpoint_discovery=False, retry_write=0)


def item(key, state, site="east"):
    return {"id": key, "site": site, "state": state}


def seed(url):
    with connect(url) as sdk:
        c = sdk.create_database("diff").create_container("stock", PartitionKey("/site"))
        for key in "abcdef":
            c.create_item(item(key, "open"))
        c.create_item(item("a", "control", "west"))
        return c.read_item("a", partition_key="east")["_etag"]


def exercise(url, seed_etag):
    with connect(url) as sdk:
        c = sdk.get_database_client("diff").get_container_client("stock")

        def conditional(state):
            try:
                c.replace_item("a", item("a", state), etag=seed_etag,
                               match_condition=MatchConditions.IfNotModified)
            except CosmosHttpResponseError as exc:
                if exc.status_code != 412:
                    raise
                return "412"
            return "accepted"

        def query(state):
            rows = c.query_items("SELECT VALUE c.id FROM c WHERE c.state=@s ORDER BY c.id",
                                 parameters=[{"name": "@s", "value": state}],
                                 partition_key="east", max_item_count=2)
            pages = [list(page) for page in rows.by_page()]
            return [key for page in pages for key in page], sum(bool(page) for page in pages)

        fresh = conditional("closed")
        stale = conditional("stale")
        c.delete_item("b", partition_key="east")
        deleted = query("open")[0]
        c.create_item(item("b", "restocked"))
        opened, pages = query("open")
        return {"seed_etag": fresh, "reused_etag": stale,
                "after_delete": deleted, "open": opened,
                "closed": query("closed")[0], "restocked": query("restocked")[0],
                "point_reads": [c.read_item(k, partition_key=p)["state"] for k, p in
                                [("a", "east"), ("b", "east"), ("a", "west")]]}, pages


def run():
    if not re.fullmatch(r"mcr\.microsoft\.com/cosmosdb/linux/azure-cosmos-emulator@sha256:[0-9a-f]{64}", IMAGE):
        raise ValueError(f"Unexpected emulator pin: {IMAGE}")
    print("Both arms use", IMAGE, flush=True)
    docker("pull", IMAGE)
    volume = docker("volume", "create", "diff-" + uuid.uuid4().hex)
    try:
        with plain(volume) as url:
            tag = seed(url)
        with plain(volume) as url:
            control, plain_pages = exercise(url, tag)
    finally:
        docker("volume", "rm", volume)
    print("Plain:", json.dumps(control), flush=True)
    with Session() as session:
        tag = seed(session.call("start", session.base))
        session.call("stop", session.base)
        session.call("seal", session.base)
        child = session.call("fork", session.base)
        branch, fork_pages = exercise(session.call("start", child), tag)
        session.call("stop", child)
    print("Fork: ", json.dumps(branch), flush=True)
    print(f"Nonempty query pages: plain={plain_pages}, fork={fork_pages}.")
    if min(plain_pages, fork_pages) < 2:
        print("Multi-page continuation not demonstrated in both arms.")
    if control != branch:
        raise AssertionError(f"Fork differs from plain emulator: {[k for k in control if control[k] != branch[k]]}")
    expected = {"seed_etag": "accepted", "reused_etag": "412", "after_delete": list("cdef"),
                "open": list("cdef"), "closed": ["a"], "restocked": ["b"],
                "point_reads": ["closed", "restocked", "control"]}
    if control != expected:
        raise AssertionError("Both arms agree but differ from the fixture expectation; not a branching difference")
    print("Plain and forked emulator outcomes match.")


if __name__ == "__main__":
    run()
