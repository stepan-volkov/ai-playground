"""Streaming contract tests for the V3c ragdoll backend.

Verifies the 90 Hz loop + SSE subscriber pipeline in-process: flight frames
arrive monotonic in sim_time, carry per-node velocity vectors, carry fresh
telemetry, and idle states produce zero duplicate frames. /state remains the
snapshot fallback.
"""

import queue
import time

import pytest

from simulations.ragdoll.backend import simulation as sim
from simulations.ragdoll.backend.models import DEFAULT_PRESET


@pytest.fixture(scope='module')
def loop():
    """Start the shared 90 Hz loop once for the module."""
    from server.routes.ragdoll import init_simulation

    init_simulation()
    for _ in range(100):
        if sim._latest_snapshot is not None:
            return
        time.sleep(0.1)
    pytest.fail('simulation loop did not publish a snapshot')


def _collect_frames(timeout_s=15.0, max_frames=600, stop_on_settled=True):
    q = sim.subscribe_stream(queue.Queue(maxsize=64))
    try:
        frames = []
        deadline = time.time() + timeout_s
        while time.time() < deadline and len(frames) < max_frames:
            try:
                frame = q.get(timeout=0.5)
            except queue.Empty:
                if frames and frames[-1].get('settled'):
                    break
                if frames and frames[-1].get('launched'):
                    continue  # keep waiting for the landing
                break
            frames.append(frame)
            if stop_on_settled and frame.get('settled'):
                break
        return frames
    finally:
        sim.unsubscribe_stream(q)


class TestStreamingPipeline:
    def test_idle_state_publishes_no_frames(self, loop):
        sim.reset_state()
        time.sleep(0.6)
        frames = _collect_frames(timeout_s=1.2, stop_on_settled=False)
        assert frames == [], \
            f'idle stream must stay silent (no duplicate/stalled ticks), got {len(frames)}'

    def test_flight_frames_are_monotonic_with_velocity_vectors(self, loop):
        sim.reset_state()
        time.sleep(0.4)
        sim.ragdoll_sim.set_preset(dict(DEFAULT_PRESET))
        result = sim.ragdoll_sim.launch()
        assert result.get('launched') is True

        frames = _collect_frames(timeout_s=18.0)
        assert len(frames) >= 10, f'expected a flight of frames, got {len(frames)}'

        # Monotonic sim_time — no duplicates, no backwards jumps.
        sim_times = [f['sim_time'] for f in frames]
        for i in range(1, len(sim_times)):
            assert sim_times[i] > sim_times[i - 1], \
                f'sim_time must strictly increase (frame {i}: {sim_times[i]} <= {sim_times[i - 1]})'

        # Strictly monotonic, so the set is unique — no duplicate ticks.
        assert len(set(sim_times)) == len(sim_times)

        # Every frame carries per-node velocity vectors.
        for frame in frames:
            assert frame.get('nodes'), 'frame missing node list'
            for node in frame['nodes']:
                assert isinstance(node.get('vx'), float)
                assert isinstance(node.get('vy'), float)
                assert isinstance(node.get('vz'), float)

        # At least one frame shows mid-flight motion.
        mid = frames[len(frames) // 2]
        speed = (mid.get('telemetry') or {}).get('speed')
        assert speed is not None and speed > 0.0, \
            'mid-flight frame should report a live speed'

        # SSE stays alive through settling.
        assert frames[-1].get('settled') is True or frames[-1].get('launched') is True

        sim.reset_state()

    def test_snapshot_fallback_is_fresh_after_launch(self, loop):
        sim.reset_state()
        time.sleep(0.4)
        sim.ragdoll_sim.set_preset(dict(DEFAULT_PRESET))
        result = sim.ragdoll_sim.launch()
        assert result.get('launched') is True
        time.sleep(0.5)
        snap = sim.get_snapshot()
        assert snap is not None
        assert snap['launched'] is True
        assert snap['nodes'], 'snapshot must carry nodes'
        sim.reset_state()
