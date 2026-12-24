"""Protocol tests for the compact /ragdoll/stream + /ragdoll/ping surface.

In-process tests of the server-side framing contract: seq monotonicity,
compact-payload rounding, static-metadata omission, static signature
staleness, stream throttle parameters, and the drain-to-newest frame policy
that keeps slow mobile clients from replaying stale frames.
"""

import json
import queue
import time

import pytest

from server.app import app
from server.routes.ragdoll import (
    _stream_hz_from_query,
    stream,
)
from simulations.ragdoll.backend import simulation as sim


def _sample_snapshot():
    """A real snapshot (read-only; never launches physics)."""
    return sim.get_snapshot()


class TestPingPayload:
    def test_ping_payload_shape(self):
        snap = _sample_snapshot()
        assert snap is not None
        # serialize_state must always carry the time-sync fields the client
        # uses to size playout delay and classify network quality.
        assert isinstance(snap['seq'], int)
        assert snap['tick_rate'] == 90.0
        assert isinstance(snap['server_time'], float)
        assert snap['server_time'] > 0.0
        assert isinstance(snap['sim_time'], float)
        assert isinstance(snap['time_scale'], float)
        assert snap['time_scale'] > 0.0
        assert snap['time_scale'] <= snap['speed'] * 1.5 + 1e-6
        assert snap['gravity'] == 9.81

    def test_seq_is_monotonic_across_snapshots(self):
        seqs = [sim.get_snapshot()['seq'] for _ in range(5)]
        assert all(b > a for a, b in zip(seqs, seqs[1:])), \
            f'seq must strictly increase, got {seqs}'

    def test_server_time_never_goes_backwards(self):
        times = [sim.get_snapshot()['server_time'] for _ in range(3)]
        assert all(b >= a for a, b in zip(times, times[1:]))


class TestCompactSnapshot:
    def test_compact_omits_static_keys(self):
        snap = _sample_snapshot()
        compact = sim.compact_snapshot(snap, full=False)
        for key in ('arena', 'preset', 'launcher', 'ground_y', 'spawn_point',
                    'bonds', 'segments', 'trajectory'):
            assert key not in compact, f'compact frame must omit {key}'
        # ...but keeps the dynamic payload the client needs.
        assert 'nodes' in compact
        assert 'sim_time' in compact
        assert 'seq' in compact

    def test_compact_rounds_floats_keeps_ints(self):
        snap = _sample_snapshot()
        compact = sim.compact_snapshot(snap, full=False)
        json.dumps(compact, allow_nan=False)  # must be JSON-safe
        assert compact['nodes'], 'nodes must survive rounding'
        node = compact['nodes'][0]
        original = snap['nodes'][0]
        for key in ('x', 'y', 'z', 'vx', 'vy', 'vz', 'r', 'qx', 'qy', 'qz', 'qw'):
            assert isinstance(node[key], float)
            assert node[key] == round(original[key], 3)
        # seq is exact (never float-rounded).
        assert isinstance(compact['seq'], int)
        assert compact['seq'] == snap['seq']

    def test_full_frame_keeps_statics_and_exact_floats(self):
        snap = _sample_snapshot()
        full = sim.compact_snapshot(snap, full=True)
        for key in ('arena', 'preset', 'launcher', 'bonds', 'segments'):
            assert key in full
        # Full frame must not round node coordinates (bit-exact).
        node = full['nodes'][0]
        assert node['x'] == snap['nodes'][0]['x']

    def test_compact_is_smaller_than_full(self):
        snap = _sample_snapshot()
        full_body = json.dumps(sim.compact_snapshot(snap, full=True), separators=(',', ':'))
        compact_body = json.dumps(sim.compact_snapshot(snap, full=False), separators=(',', ':'))
        assert len(compact_body) < len(full_body)


class TestStaticSignature:
    def test_identical_snapshots_have_identical_signature(self):
        snap = _sample_snapshot()
        assert sim.static_signature(snap) == sim.static_signature(snap)

    def test_world_change_breaks_signature(self):
        snap = _sample_snapshot()
        other = dict(snap, world_id='other_world')
        assert sim.static_signature(snap) != sim.static_signature(other)

    def test_character_change_breaks_signature(self):
        snap = _sample_snapshot()
        other = dict(snap, ragdoll_id='other_character')
        assert sim.static_signature(snap) != sim.static_signature(other)

    def test_preset_change_breaks_signature(self):
        snap = _sample_snapshot()
        preset = dict(snap.get('preset') or {})
        other = dict(snap, preset=dict(preset, power_mps=preset.get('power_mps', 0) + 1.0))
        assert sim.static_signature(snap) != sim.static_signature(other)

    def test_statics_unchanged_when_dynamic_pose_changes(self):
        snap = _sample_snapshot()
        # Dynamic fields (sim_time, nodes) must not perturb the signature.
        changed = dict(snap)
        changed['sim_time'] = snap['sim_time'] + 1.0
        assert sim.static_signature(snap) == sim.static_signature(changed)


class TestHzClamp:
    def _hz(self, path):
        with app.test_request_context(path):
            return _stream_hz_from_query()

    def test_default_hz(self):
        assert self._hz('/ragdoll/stream') == 45.0

    def test_hz_in_range_accepted(self):
        assert self._hz('/ragdoll/stream?hz=60') == 60.0

    def test_hz_clamped_to_bounds(self):
        assert self._hz('/ragdoll/stream?hz=999') == 120.0
        assert self._hz('/ragdoll/stream?hz=1') == 5.0

    def test_hz_garbage_falls_back_to_default(self):
        assert self._hz('/ragdoll/stream?hz=banana') == 45.0
        assert self._hz('/ragdoll/stream?hz=nan') == 45.0


class TestStreamGenerator:
    """Drain-to-newest + handshake frame via the route's generator, in-process."""

    def test_handshake_frame_then_compact_frames(self):
        q = queue.Queue(maxsize=8)
        sim.subscribe_stream(q)
        try:
            with app.test_request_context('/ragdoll/stream?hz=120'):
                resp = stream()
            it = resp.response
            try:
                assert next(it) == ': connected\n\n'
                handshake = next(it)
                assert handshake.startswith('data:')
                handshake_frame = json.loads(handshake[len('data: '):].strip())
                # First frame is a full handshake frame.
                assert 'arena' in handshake_frame
                assert 'preset' in handshake_frame
                assert 'seq' in handshake_frame
                assert 'server_time' in handshake_frame
                assert 'tick_rate' in handshake_frame
                assert 'time_scale' in handshake_frame
                assert 'gravity' in handshake_frame
            finally:
                it.close()
        finally:
            sim.unsubscribe_stream(q)

    def test_stale_intermediates_are_dropped(self):
        """A slow client never replays a backlog of stale frames."""
        # The route creates its internal subscriber queue — find it after
        # stream() registers it, so we can starve the throttle and pre-fill
        # stale frames into it.
        before = {id(q) for q in sim._stream_subscribers}
        with app.test_request_context('/ragdoll/stream?hz=120'):
            resp = stream()
        internal_q = next(q for q in sim._stream_subscribers if id(q) not in before)
        try:
            snap = _sample_snapshot()
            # Pre-fill 3 distinct snapshots: the generator must drain to the
            # newest and emit only that one (never the two stale ones).
            for i in range(3):
                o = dict(snap)
                o['sim_time'] = snap['sim_time'] + i + 0.001
                o['seq'] = snap['seq'] + i
                internal_q.put(o)
            it = resp.response
            try:
                next(it)  # ': connected'
                next(it)  # handshake frame (full)
                drained = next(it)
                frame = json.loads(drained[len('data: '):].strip())
                assert frame['seq'] == snap['seq'] + 2, \
                    'generator must emit the newest frame, not the stale backlog'
            finally:
                it.close()
        finally:
            sim.unsubscribe_stream(internal_q)


class TestStateEndpointIsFull:
    def test_get_snapshot_carries_full_frame_fields(self):
        snap = sim.get_snapshot()
        for key in (
            'sim_time', 'paused', 'speed', 'world_id', 'ragdoll_id', 'launched',
            'settled', 'arena', 'preset', 'preview', 'ground_y', 'spawn_point',
            'launcher', 'nodes', 'bonds', 'segments', 'bones', 'debris',
            'props', 'spinners', 'sweepers', 'damage_report', 'telemetry',
            'bullet_time', 'bullet_time_active', 'bullet_time_phase',
            'soft_tissue', 'combo', 'air_stats', 'impact_events', 'trajectory',
            'seq', 'server_time', 'tick_rate', 'gravity', 'time_scale',
        ):
            assert key in snap, f'missing {key}'
