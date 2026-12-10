"""E1: what is loaded where. Rows, parts, disk and HNSW index size per replica; saves the environment."""
import argparse

import common as C

ap = argparse.ArgumentParser(); ap.add_argument("--stamp")
args = ap.parse_args()
out = C.run_dir("e1_inventory", args.stamp)
c = C.client()
inv = {"environment": C.environment(), "replicas": []}
for dom, (addr, shard, replica) in C.WORKERS.items():
    w = C.client(addr)
    for arm, meta in C.ARMS.items():
        r = w.query(
            "SELECT sum(rows), count(), sum(bytes_on_disk), sum(data_compressed_bytes) FROM system.parts "
            "WHERE active AND database={d:String} AND table='papers_local'", parameters={"d": meta["db"]}).result_rows[0]
        idx = w.query(
            "SELECT sum(data_compressed_bytes) FROM system.data_skipping_indices "
            "WHERE database={d:String} AND table='papers_local'", parameters={"d": meta["db"]}).result_rows[0][0]
        rep = w.query(
            "SELECT is_readonly, absolute_delay, queue_size FROM system.replicas "
            "WHERE database={d:String} AND table='papers_local'", parameters={"d": meta["db"]}).result_rows[0]
        inv["replicas"].append(dict(vm=dom, address=addr, shard=shard, replica=replica, arm=arm,
                                    rows=int(r[0]), parts=int(r[1]), bytes_on_disk=int(r[2]),
                                    hnsw_index_bytes=int(idx or 0), is_readonly=int(rep[0]),
                                    absolute_delay=int(rep[1]), queue_size=int(rep[2])))
inv["totals"] = {arm: c.query(f"SELECT count() FROM {m['db']}.papers").result_rows[0][0]
                 for arm, m in C.ARMS.items()}
C.save_json(out / "inventory.json", inv)
for x in inv["replicas"]:
    print(f"{x['vm']} {x['arm']:7s} rows={x['rows']:>7,} disk={x['bytes_on_disk']/2**20:8.0f} MiB "
          f"index={x['hnsw_index_bytes']/2**20:6.0f} MiB readonly={x['is_readonly']} delay={x['absolute_delay']}")
print("totals", inv["totals"], "->", out)
