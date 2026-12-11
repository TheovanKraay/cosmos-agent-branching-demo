# Cosmos emulator branching: cold CI comparison

These workflows test the [Cosmos Agent Branching development fork](https://github.com/TheovanKraay/cosmos-agent-branching).
Its upstream is [AzureCosmosDB/cosmos-agent-branching](https://github.com/AzureCosmosDB/cosmos-agent-branching).

## Data correctness on native branches

[Native branch data correctness](https://github.com/TheovanKraay/cosmos-agent-branching-demo/actions/workflows/image-correctness.yml)
runs three independent tests on disposable Linux runners. It pulls the pinned
public appliance anonymously and uses only synthetic inventory:

- **Transaction rollback:** a duplicate create must roll back an earlier replacement
  in the same partition batch. A valid batch must commit both changes on that
  branch without changing its sibling.
- **Partition-scoped deletion:** delete one of two items with the same ID in
  different partitions. A follow-up must inherit the deletion, be able to
  recreate the item, and retain it across restart. The other partition and
  the sibling branch must keep their original values.
- **Emulator versus itself:** run the same Python SDK operations on an ordinary
  Docker volume after a clean stop/start and on a fork of identically seeded
  data. Both arms use the emulator digest bundled in the pinned appliance.
  Compare conditional writes using the pre-stop ETag, point reads, and ordered
  index query results after update, deletion and recreation. Compare the rows,
  not page boundaries; the log says whether both arms actually used multiple
  pages. Report a fork-only
  discrepancy separately from a shared unexpected result. No Azure account is used.

The workflow runs when its tests change, or manually with
`gh workflow run image-correctness.yml -R TheovanKraay/cosmos-agent-branching-demo`.

## Published image scale (no source build)

Dispatch `image-scale.yml` on `main` for two then four concurrent SDK workers.
Each trial seeds 1,000 synthetic orders, then each worker replaces the same 200
order IDs on its own branch. The trial verifies isolation again after all writes
finish and reports setup, mixed read/write throughput, and time through cleanup.
This tests the emulator, not coding-agent productivity. The Actions token needs
read access to the pinned GHCR package; a denied pull stops the run before scale
testing. No library checkout or build fallback is used.

## One-command rename check (GitHub-hosted)

From any directory with the GitHub CLI signed in, run:

```sh
gh workflow run rename-smoke.yml -R TheovanKraay/cosmos-agent-branching-demo
```

This tests the pinned Cargo package and its Rust import on GitHub's Ubuntu
runner. It uses the existing `LIBRARY_READ_TOKEN`; no Docker, emulator,
self-hosted runner, or local build is needed. See the
[smoke test runs](https://github.com/TheovanKraay/cosmos-agent-branching-demo/actions/workflows/rename-smoke.yml)
for the result.

## Separate emulator benchmark

For the **three vs four parallel SDK workers** comparison, open
[Run workflow](https://github.com/TheovanKraay/cosmos-agent-branching-demo/actions/workflows/compare.yml),
choose `main`, `100000` starting orders and the `scale` layout; leave the other
diagnostics unchecked. This compares independently seeded emulators with
automatically selected branches on hosted XFS. The summary shows the actual
backend, workers, time to verified tasks, mixed SDK throughput and sampled
disk growth. Use `scale-ext4` with `10000` for a separate four-worker fallback
check, not a speed comparison. Four is the largest supported worker count.

Use **Actions → Compare three isolated emulators → Run workflow** on `main`.
Run the separate rename smoke test above first if you want to verify
private checkout and compilation without starting any emulators.
Start with **10,000 orders per worker** (the default), then select 100,000 if
both approaches pass. Each fresh emulator loads its own copy (three times
the selected record count); native branches seed once
and fork three siblings. Both use three concurrent workers and the same 600
SDK operations. The job runs fresh/overlay/overlay/fresh on one machine and
publishes a side-by-side average of the two runs per approach in the Actions
summary and log. Use **All three tasks verified** for pipeline latency and
**SDK operations/sec once ready** for throughput. Expand the individual runs
to inspect variation and runner headroom. Baseline reuse is not measured.

For throughput diagnosis select **profile**. This adds a plain-volume control
that restarts each seeded emulator before serving traffic. After the original
600-operation burst, each arm runs two 12,000-operation windows against the
same keys and reports client-side mean read and write latency separately.

```sh
gh workflow run compare.yml -R TheovanKraay/cosmos-agent-branching-demo -f records=10000
# After the 10k job passes:
gh workflow run compare.yml -R TheovanKraay/cosmos-agent-branching-demo -f records=100000
```

Both workflows are manual, run on GitHub-hosted `ubuntu-24.04`, and require
no local emulator or runner registration. The benchmark pulls the pinned
emulator image and runs all four arms sequentially on the same VM. Minimum
available RAM and free disk are sampled once per second during each arm;
these are host-level readings, not per-emulator allocation measurements.
An unsupported OverlayFS mount or resource failure fails the job rather
than changing the test or falling back to a full copy.

The demo can be public while the library remains private. Keep
`LIBRARY_READ_TOKEN` in Actions secrets, limited to read-only Contents on
`TheovanKraay/cosmos-agent-branching`. Both workflows check out a pinned
revision without persisting credentials; neither publishes library source,
raw emulator logs, or build artifacts. Only trusted maintainers should be
able to change the workflows. No Azure account is needed.