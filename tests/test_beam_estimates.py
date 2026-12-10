"""整轴估料：整克分摊对账、穿经一次、核定不可改写与晚到改版。"""
import sqlite3
import time
from contextlib import closing

from domain import jacquard_motifs, weave_orders
from runtime.storage import connect, transaction
from tests.setup_case import Scenario


class BeamEstimatesTests(Scenario):
    def motif(self, code='WARP-100', ends=12, grams_per_m=100):
        self.call('register-loom-motif', {'code': code, 'family': 'stripe', 'ends': ends, 'thread_um': 320, 'twist': 'S', 'color': 'ecru', 'grams_per_m': grams_per_m})

    def order(self, code, motif='WARP-100', meters=0.14, group='大货班'):
        self.call('register-weave-order', {'code': code, 'motif': motif, 'meters': meters, 'due_by': 500, 'priority': 2, 'class_group': group, 'hold_cost': 1})

    def pair(self, meters=0.14):
        self.motif()
        self.order('ORD-S', meters=meters, group='打样班')
        self.order('ORD-B', meters=meters, group='大货班')

    def lines_of(self, result):
        return {line['order']: line for line in result['lines']}

    def test_shared_beam_amortizes_threading_once(self):
        self.pair()
        result = self.call('beam-material', {'beam': 'AX-1', 'orders': ['ORD-S', 'ORD-B'], 'threading_to': 'ORD-B'})
        self.assertEqual(result['status'], 'verified')
        self.assertEqual((result['grams'], result['threading_grams'], result['threading_to']), (29, 1, 'ORD-B'))
        lines = self.lines_of(result)
        self.assertEqual((lines['ORD-S']['grams'], lines['ORD-S']['threading_grams']), (14, 0))
        self.assertEqual((lines['ORD-B']['grams'], lines['ORD-B']['threading_grams']), (15, 1))
        self.assertEqual(sum(line['grams'] for line in result['lines']), result['grams'])

    def test_threading_defaults_to_the_smallest_order_code(self):
        self.pair()
        result = self.call('beam-material', {'beam': 'AX-2', 'orders': ['ORD-S', 'ORD-B']})
        self.assertEqual(result['threading_to'], 'ORD-B')
        self.assertEqual(self.lines_of(result)['ORD-B']['grams'], 15)

    def test_fractional_grams_split_by_largest_remainder(self):
        self.pair(meters=0.145)
        result = self.call('beam-material', {'beam': 'AX-3', 'orders': ['ORD-S', 'ORD-B'], 'threading_to': 'ORD-B'})
        self.assertEqual(result['grams'], 30)
        # 各14.5克：余量并列时单号小者进整，穿经1克仍记指定单。
        self.assertEqual({code: line['grams'] for code, line in self.lines_of(result).items()}, {'ORD-S': 14, 'ORD-B': 16})

    def test_retry_returns_verified_grams_without_rebooking(self):
        self.pair()
        first = self.call('beam-material', {'beam': 'AX-4', 'orders': ['ORD-S', 'ORD-B'], 'threading_to': 'ORD-S'})
        again = self.call('beam-material', {'beam': 'AX-4', 'orders': ['ORD-B', 'ORD-S'], 'threading_to': 'ORD-S'})
        self.assertEqual(first, again)
        with closing(connect(self.path)) as conn:
            count = conn.execute('SELECT count(*) FROM beam_estimate_lines').fetchone()[0]
        self.assertEqual(count, 2)

    def test_retry_with_different_orders_is_a_conflict(self):
        self.pair()
        self.call('beam-material', {'beam': 'AX-5', 'orders': ['ORD-S', 'ORD-B']})
        self.rejected('beam-material', {'beam': 'AX-5', 'orders': ['ORD-S']}, 'beam_conflict')
        self.rejected('beam-material', {'beam': 'AX-5', 'orders': ['ORD-S', 'ORD-B'], 'threading_to': 'ORD-S'}, 'beam_conflict')
        self.assertEqual(self.call('get-beam-material', {'beam': 'AX-5'})['grams'], 29)

    def test_late_motif_revision_only_steers_new_beams(self):
        self.pair()
        first = self.call('beam-material', {'beam': 'AX-6', 'orders': ['ORD-S', 'ORD-B'], 'threading_to': 'ORD-S'})
        self.call('revise-loom-motif', {'code': 'WARP-100', 'if_revision': 1, 'grams_per_m': 200})
        replay = self.call('beam-material', {'beam': 'AX-6', 'orders': ['ORD-S', 'ORD-B'], 'threading_to': 'ORD-S'})
        self.assertEqual(replay, first)
        saved = self.call('get-beam-material', {'beam': 'AX-6'}, 'viewer')
        self.assertEqual(saved['grams'], 29)
        self.assertEqual([line['motif_revision'] for line in saved['lines']], [1, 1])
        self.order('ORD-S2', group='打样班')
        self.order('ORD-B2')
        new = self.call('beam-material', {'beam': 'AX-7', 'orders': ['ORD-S2', 'ORD-B2'], 'threading_to': 'ORD-S2'})
        self.assertEqual(new['grams'], 57)
        lines = self.lines_of(new)
        self.assertEqual((lines['ORD-S2']['grams'], lines['ORD-S2']['motif_revision']), (29, 2))
        self.assertEqual((lines['ORD-B2']['grams'], lines['ORD-B2']['grams_per_m']), (28, 200))

    def test_five_beams_of_128_orders_each_meet_the_shop_window(self):
        with transaction(self.path) as conn:
            jacquard_motifs.register(conn, {'code': 'FAST', 'family': 'stripe', 'ends': 12, 'thread_um': 320, 'twist': 'S', 'color': 'ecru', 'grams_per_m': 100}, 'admin')
            for beam in range(5):
                for seq in range(128):
                    weave_orders.register(conn, {'code': f'P{beam}-{seq:03}', 'motif': 'FAST', 'meters': 0.14, 'due_by': 500, 'priority': 2, 'class_group': f'第{beam}班', 'hold_cost': 1}, 'admin')
        for beam in range(5):
            orders = [f'P{beam}-{seq:03}' for seq in range(128)]
            started = time.perf_counter()
            result = self.call('beam-material', {'beam': f'FAST-{beam}', 'orders': orders})
            elapsed_ms = (time.perf_counter() - started) * 1000
            self.assertLess(elapsed_ms, 80)
            self.assertEqual(result['grams'], 1793)
            self.assertEqual(len(result['lines']), 128)
            self.assertEqual(sum(line['grams'] for line in result['lines']), result['grams'])

    def test_unknown_or_withdrawn_order_is_rejected(self):
        self.pair()
        self.rejected('beam-material', {'beam': 'AX-8', 'orders': ['ORD-S', 'ORD-GONE']}, 'unknown_reference')
        self.call('withdraw-weave-order', {'code': 'ORD-B', 'if_revision': 1})
        self.rejected('beam-material', {'beam': 'AX-8', 'orders': ['ORD-S', 'ORD-B']}, 'withdrawn_reference')

    def test_one_beam_shares_one_warp(self):
        self.motif('WARP-A', ends=12)
        self.motif('WARP-B', ends=24)
        self.order('ORD-W1', motif='WARP-A')
        self.order('ORD-W2', motif='WARP-B')
        self.rejected('beam-material', {'beam': 'AX-9', 'orders': ['ORD-W1', 'ORD-W2']}, 'warp_mismatch')

    def test_dirty_order_lists_are_rejected(self):
        self.pair()
        self.rejected('beam-material', {'beam': 'AX-A', 'orders': []}, 'invalid_field')
        self.rejected('beam-material', {'beam': 'AX-A', 'orders': ['ORD-S', 'ORD-S']}, 'invalid_field')
        self.rejected('beam-material', {'beam': 'AX-A', 'orders': ['ORD-S', 'ORD-B'], 'threading_to': 'ORD-X'}, 'invalid_field')
        self.rejected('beam-material', {'beam': 'AX-A', 'orders': ['ORD-S', 'ORD-B'], 'surprise': 1}, 'unknown_fields')
        self.rejected('beam-material', {'beam': 'AX-A'}, 'missing_field')

    def test_viewer_reads_but_cannot_verify(self):
        self.pair()
        self.rejected('beam-material', {'beam': 'AX-B', 'orders': ['ORD-S', 'ORD-B']}, 'forbidden', 'viewer')
        self.rejected('get-beam-material', {'beam': 'AX-B'}, 'unknown_reference', 'viewer')
        self.call('beam-material', {'beam': 'AX-B', 'orders': ['ORD-S', 'ORD-B']})
        self.assertEqual(self.call('get-beam-material', {'beam': 'AX-B'}, 'viewer')['grams'], 29)

    def test_database_rejects_rewriting_verified_estimate(self):
        self.pair()
        self.call('beam-material', {'beam': 'AX-C', 'orders': ['ORD-S', 'ORD-B']})
        attempts = (
            "UPDATE beam_estimates SET grams=0 WHERE code='AX-C'",
            "DELETE FROM beam_estimates WHERE code='AX-C'",
            "UPDATE beam_estimate_lines SET grams=0 WHERE beam='AX-C'",
            "DELETE FROM beam_estimate_lines WHERE beam='AX-C'",
        )
        with closing(connect(self.path)) as conn:
            for statement in attempts:
                with self.subTest(statement=statement):
                    with self.assertRaises(sqlite3.IntegrityError):
                        conn.execute(statement)
        self.assertEqual(self.call('get-beam-material', {'beam': 'AX-C'})['grams'], 29)
