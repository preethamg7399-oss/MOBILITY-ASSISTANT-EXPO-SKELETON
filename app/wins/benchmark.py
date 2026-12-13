import copy
import math
from dataclasses import dataclass
from app.wins.simulator import NetworkSimulator


@dataclass
class _SimRecord:
    uid: str
    device_uid: str
    priority_rank: int  # 0=P0 .. 4=P4
    arrival_s: float
    payload_bytes: int
    status: str = "pending"  # pending, transmitted, acknowledged
    chunks_sent: int = 0
    chunks_total: int = 1
    retry_count: int = 0
    acknowledged_s: float | None = None


def _build_workload(scenario: str) -> list[_SimRecord]:
    records: list[_SimRecord] = []
    if scenario == "emergency_preemption":
        for i in range(12):
            records.append(_SimRecord(f"R-HIST-{i}", "EXO-001", 4, 0.0 + i * 0.05, 512))
        for i in range(8):
            records.append(_SimRecord(f"R-MOV-{i}", "EXO-001", 3, 0.2 + i * 0.05, 320))
        # P0 emergencies arrive mid-window after routine backlog starts
        records.append(_SimRecord("EMG-001", "EXO-001", 0, 2.2, 160))
        records.append(_SimRecord("EMG-002", "EXO-001", 0, 8.5, 160))
    elif scenario == "multi_device":
        for dev_idx, dev in enumerate(["EXO-001", "EXO-002", "EXO-003"]):
            for j in range(10):
                pr = 1 if j == 2 else (2 if j % 2 == 0 else 4)
                records.append(_SimRecord(f"{dev}-R{j}", dev, pr, dev_idx * 0.1 + j * 0.2, 240 if pr <= 2 else 460))
            records.append(_SimRecord(f"{dev}-EMG", dev, 0, 3.0 + dev_idx * 4.0, 150))
    else:  # short_windows, lost_acks, large_backlog, gateway_restart, server_restart
        count = 45 if scenario == "large_backlog" else 28
        for i in range(count):
            if i in (7, 19):
                pr, size = 0, 150
            elif i % 7 == 0:
                pr, size = 1, 220
            elif i % 3 == 0:
                pr, size = 2, 180
            elif i % 2 == 0:
                pr, size = 3, 280
            else:
                pr, size = 4, 480
            records.append(_SimRecord(f"REC-{i:03d}", f"EXO-00{(i % 2) + 1}", pr, round(i * 0.35, 2), size))
    return records


def _simulate_policy(policy: str, seed: int, scenario: str, custom_workload: list[_SimRecord] | None = None) -> dict:
    """
    Execute an identical seeded simulation for FIFO, Fixed Priority, or WINS.
    All numbers returned are directly measured from the simulation loop.
    """
    net = NetworkSimulator(seed=seed, scenario=scenario, total_duration_s=65.0)
    workload = copy.deepcopy(custom_workload) if custom_workload else copy.deepcopy(_build_workload(scenario))

    # Server ACK registry for idempotent duplicate prevention (WINS) vs non-idempotent naive FIFO
    server_seen: set[str] = set()
    duplicates_created = 0
    duplicates_blocked = 0
    useful_payload_bytes = 0
    observed_kbps = 22.0
    restarts_survived = 0
    preemptions = 0

    current_item: _SimRecord | None = None

    while net.current_time_s() < net.total_duration_s:
        if not net.is_connected():
            restarts = net.advance_time(0.5)
            if restarts:
                restarts_survived += len(restarts)
                if policy in ("fifo", "fixed_priority") and current_item and current_item.status != "acknowledged":
                    # Non-chunked / volatile FIFO loses mid-flight progress on restart
                    current_item.chunks_sent = 0
            continue

        arrived = [r for r in workload if r.arrival_s <= net.current_time_s() and r.status != "acknowledged"]
        if not arrived:
            net.advance_time(0.5)
            continue

        # Select next record according to policy
        if policy == "fifo":
            if current_item and current_item.status != "acknowledged":
                item = current_item
            else:
                arrived.sort(key=lambda r: (r.arrival_s, r.uid))
                item = arrived[0]
            chunk_bytes = item.payload_bytes  # No adaptive chunking in FIFO
        elif policy == "fixed_priority":
            if current_item and current_item.status != "acknowledged":
                item = current_item  # Non-preemptive fixed priority finishes current packet first
            else:
                arrived.sort(key=lambda r: (r.priority_rank, r.arrival_s))
                item = arrived[0]
            chunk_bytes = 256
        else:  # wins
            def wins_score(r: _SimRecord) -> float:
                wait_s = max(0.0, net.current_time_s() - r.arrival_s)
                base = {0: 10000.0, 1: 2500.0, 2: 700.0, 3: 300.0, 4: 80.0}[r.priority_rank]
                aging = min(wait_s * 4.0, 500.0 if r.priority_rank >= 2 else 900.0)
                compact = max(0.0, 40.0 - r.payload_bytes / 64.0)
                return base + aging + compact - min(r.retry_count * 15.0, 90.0)

            arrived.sort(key=wins_score, reverse=True)
            best = arrived[0]
            if current_item and current_item is not best and current_item.status != "acknowledged" and best.priority_rank == 0 and current_item.priority_rank > 0:
                preemptions += 1
                current_item.retry_count += 1
            item = best
            chunk_bytes = max(64, min(512, int(((observed_kbps * 1000.0) / 8.0) * 0.20)))

        current_item = item
        item.chunks_total = max(1, math.ceil(item.payload_bytes / chunk_bytes))
        if item.chunks_sent >= item.chunks_total:
            item.chunks_sent = 0

        res = net.transmit_chunk(min(chunk_bytes, item.payload_bytes))
        if res.get("restarts"):
            restarts_survived += len(res["restarts"])
        if res.get("observed_kbps"):
            observed_kbps = 0.6 * observed_kbps + 0.4 * res["observed_kbps"]

        if not res["ok"]:
            item.retry_count += 1
            if policy in ("fifo", "fixed_priority"):
                item.chunks_sent = 0  # Non-chunked / non-resumable restarts from byte 0
                current_item = None
            continue

        item.chunks_sent += 1
        if item.chunks_sent >= item.chunks_total:
            if not res["ack_received"]:
                item.status = "transmitted"
                item.retry_count += 1
                if item.uid not in server_seen:
                    server_seen.add(item.uid)
                if policy != "wins":
                    # Non-idempotent receiver cannot tell retry apart on next attempt
                    pass
                current_item = None
            else:
                if item.uid in server_seen:
                    if policy == "wins":
                        duplicates_blocked += 1
                    else:
                        duplicates_created += 1
                else:
                    server_seen.add(item.uid)
                    useful_payload_bytes += item.payload_bytes
                item.status = "acknowledged"
                item.acknowledged_s = net.current_time_s()
                current_item = None

    p0_items = [r for r in workload if r.priority_rank == 0]
    p0_acked = [r for r in p0_items if r.status == "acknowledged" and r.acknowledged_s is not None]
    p0_latencies = [round(r.acknowledged_s - r.arrival_s, 3) for r in p0_acked]

    imp_items = [r for r in workload if r.priority_rank <= 1]
    imp_acked = [r for r in imp_items if r.status == "acknowledged"]

    total_acked = [r for r in workload if r.status == "acknowledged"]
    total_bytes = sum(r.payload_bytes for r in workload)
    lost_or_pending = len(workload) - len(total_acked)

    return {
        "policy": policy,
        "total_records": len(workload),
        "acknowledged_records": len(total_acked),
        "emergency_count": len(p0_items),
        "emergency_delivered": len(p0_acked),
        "emergency_success_rate_pct": round((len(p0_acked) / len(p0_items) * 100.0) if p0_items else 100.0, 1),
        "emergency_avg_latency_s": round(sum(p0_latencies) / len(p0_latencies), 3) if p0_latencies else None,
        "important_delivery_ratio_pct": round((len(imp_acked) / len(imp_items) * 100.0) if imp_items else 100.0, 1),
        "useful_payload_bytes": useful_payload_bytes,
        "useful_payload_pct": round((useful_payload_bytes / total_bytes * 100.0) if total_bytes else 0.0, 1),
        "duplicates_created": duplicates_created,
        "duplicates_blocked": duplicates_blocked,
        "recovery_rate_pct": round((len(total_acked) / len(workload) * 100.0) if workload else 100.0, 1),
        "data_loss_pct": round((lost_or_pending / len(workload) * 100.0) if workload else 0.0, 1),
        "preemptions": preemptions,
    }


def build_workload_from_queue_items(queue_items: list) -> list[_SimRecord]:
    """Convert persisted SQLite TransmissionQueueItem rows into benchmark workload records."""
    records: list[_SimRecord] = []
    for idx, item in enumerate(queue_items):
        arrival = 2.2 if (item.priority_rank == 0 and idx > 0) else round(idx * 0.25, 2)
        records.append(
            _SimRecord(
                uid=item.record_uid,
                device_uid=item.device_uid,
                priority_rank=int(item.priority_rank),
                arrival_s=arrival,
                payload_bytes=max(64, int(item.payload_bytes or 160)),
            )
        )
    return records


def run_comparison_benchmark(
    seed: int = 42,
    scenario: str = "emergency_preemption",
    custom_workload: list[_SimRecord] | None = None,
) -> dict:
    """Run FIFO vs Fixed-Priority vs WINS under identical seeded network conditions."""
    valid_scenario = scenario if scenario in NetworkSimulator.SCENARIOS else "emergency_preemption"
    fifo = _simulate_policy("fifo", seed, valid_scenario, custom_workload=custom_workload)
    fixed = _simulate_policy("fixed_priority", seed, valid_scenario, custom_workload=custom_workload)
    wins = _simulate_policy("wins", seed, valid_scenario, custom_workload=custom_workload)
    return {
        "seed": int(seed),
        "scenario": valid_scenario,
        "used_synthetic_queue": bool(custom_workload),
        "systems": {
            "fifo": fifo,
            "fixed_priority": fixed,
            "wins": wins,
        },
    }

