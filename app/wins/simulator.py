import random
from dataclasses import dataclass


@dataclass(frozen=True)
class _ConnectionWindow:
    """Private ground-truth window known ONLY to the simulator, never exposed to WINS."""
    start_s: float
    end_s: float
    throughput_kbps: float
    packet_loss_prob: float
    ack_loss_prob: float


class NetworkSimulator:
    """
    Reproducible Python network simulator modeling unpredictable short windows,
    variable throughput, packet loss, lost acknowledgements, and restarts.

    IMPORTANT BOUNDARY:
    WINS may only observe `is_connected()`, `current_time_s()`, and the actual
    result of `transmit_chunk()`. WINS never sees `_windows` or future durations.
    """

    SCENARIOS = (
        "short_windows",
        "emergency_preemption",
        "lost_acks",
        "large_backlog",
        "gateway_restart",
        "server_restart",
        "multi_device",
    )

    def __init__(self, seed: int = 42, scenario: str = "short_windows", total_duration_s: float = 90.0):
        self.seed = int(seed)
        self.scenario = scenario if scenario in self.SCENARIOS else "short_windows"
        self.total_duration_s = float(total_duration_s)
        self._rng = random.Random(self.seed)
        self._time_s = 0.0
        self._manual_override: bool | None = None
        self._restart_events_s: list[tuple[float, str]] = []
        self._windows: list[_ConnectionWindow] = self._generate_schedule()

    def _generate_schedule(self) -> list[_ConnectionWindow]:
        windows: list[_ConnectionWindow] = []
        t = self._rng.uniform(0.5, 2.0)

        while t < self.total_duration_s:
            if self.scenario == "short_windows":
                dur = self._rng.uniform(1.4, 3.8)
                gap = self._rng.uniform(4.0, 9.0)
                kbps = self._rng.uniform(12.0, 42.0)
                pkt_loss = 0.06
                ack_loss = 0.08
            elif self.scenario == "emergency_preemption":
                dur = self._rng.uniform(3.0, 6.0)
                gap = self._rng.uniform(3.5, 7.0)
                kbps = self._rng.uniform(10.0, 22.0)
                pkt_loss = 0.03
                ack_loss = 0.05
            elif self.scenario == "lost_acks":
                dur = self._rng.uniform(2.5, 5.5)
                gap = self._rng.uniform(3.0, 6.5)
                kbps = self._rng.uniform(18.0, 40.0)
                pkt_loss = 0.05
                ack_loss = 0.35
            elif self.scenario in ("gateway_restart", "server_restart"):
                dur = self._rng.uniform(2.5, 5.0)
                gap = self._rng.uniform(4.5, 8.0)
                kbps = self._rng.uniform(16.0, 36.0)
                pkt_loss = 0.05
                ack_loss = 0.12
            else:  # large_backlog / multi_device
                dur = self._rng.uniform(2.0, 4.5)
                gap = self._rng.uniform(3.5, 7.5)
                kbps = self._rng.uniform(14.0, 38.0)
                pkt_loss = 0.05
                ack_loss = 0.10

            windows.append(
                _ConnectionWindow(
                    start_s=round(t, 3),
                    end_s=round(min(t + dur, self.total_duration_s), 3),
                    throughput_kbps=round(kbps, 2),
                    packet_loss_prob=pkt_loss,
                    ack_loss_prob=ack_loss,
                )
            )
            t += dur + gap

        if self.scenario == "gateway_restart":
            self._restart_events_s.append((round(self.total_duration_s * 0.35, 2), "gateway_restart"))
        elif self.scenario == "server_restart":
            self._restart_events_s.append((round(self.total_duration_s * 0.40, 2), "server_restart"))

        return windows

    def _current_window(self) -> _ConnectionWindow | None:
        if self._manual_override is False:
            return None
        if self._manual_override is True:
            return _ConnectionWindow(
                start_s=self._time_s,
                end_s=self._time_s + 10.0,
                throughput_kbps=28.0,
                packet_loss_prob=0.04,
                ack_loss_prob=0.05,
            )
        for w in self._windows:
            if w.start_s <= self._time_s < w.end_s:
                return w
        return None

    # ---- Public API observable by WINS (strictly current state only) ----

    def is_connected(self) -> bool:
        return self._current_window() is not None

    def current_time_s(self) -> float:
        return round(self._time_s, 3)

    def advance_time(self, dt_s: float) -> list[str]:
        prev = self._time_s
        self._time_s += max(0.0, float(dt_s))
        fired = []
        for evt_t, evt_name in self._restart_events_s:
            if prev < evt_t <= self._time_s:
                fired.append(evt_name)
        return fired

    def set_manual_connection(self, connected: bool | None) -> None:
        """Used by interactive dashboard controls to force online/offline or return to schedule."""
        self._manual_override = connected

    def transmit_chunk(self, chunk_bytes: int) -> dict:
        """
        Attempt to transmit one chunk over the currently observed connection.
        Does NOT reveal when the current window will close.
        """
        win = self._current_window()
        if win is None:
            return {
                "ok": False,
                "ack_received": False,
                "duration_s": 0.0,
                "observed_kbps": 0.0,
                "error": "network_disconnected",
            }

        # Realistic slight throughput jitter around current window rate
        effective_kbps = max(4.0, win.throughput_kbps * self._rng.uniform(0.85, 1.15))
        tx_time_s = (chunk_bytes * 8.0) / (effective_kbps * 1000.0) + 0.03
        restarts = self.advance_time(tx_time_s)

        # If window closed mid-chunk, transmission is interrupted cleanly
        if self._current_window() is None:
            return {
                "ok": False,
                "ack_received": False,
                "duration_s": round(tx_time_s, 4),
                "observed_kbps": round(effective_kbps, 2),
                "restarts": restarts,
                "error": "window_closed_mid_chunk",
            }

        if self._rng.random() < win.packet_loss_prob:
            return {
                "ok": False,
                "ack_received": False,
                "duration_s": round(tx_time_s, 4),
                "observed_kbps": round(effective_kbps, 2),
                "restarts": restarts,
                "error": "packet_loss",
            }

        ack_ok = self._rng.random() >= win.ack_loss_prob
        return {
            "ok": True,
            "ack_received": ack_ok,
            "duration_s": round(tx_time_s, 4),
            "observed_kbps": round(effective_kbps, 2),
            "restarts": restarts,
            "error": None if ack_ok else "ack_lost",
        }

