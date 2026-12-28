"""If optional catalogue data disappears, do not manufacture a break proof."""
import itertools
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from pintrace.__main__ import exit_code
from pintrace.inputs import load_manifest
from pintrace.model import parse_enet
from pintrace.run import analyze
from tests.make import part, payload
from tests.test_graph import results, rules


def row(name, sku='C123', model='JP2', uid='', pins=('L', 'R')):
    component = part(name, pins, uid=uid, sku=sku, model=model)
    for label in ('Supplier Part', 'Manufacturer Part', 'Unique ID'):
        if not component['props'][label]:
            del component['props'][label]
    return component


def board(*parts):
    return payload(part('J1', ['L']), part('J2', ['R']), *parts)


class MissingPartData(unittest.TestCase):
    def test_observed_fields_must_contradict_the_match(self):
        # The hidden part is either the same device or one with an explicit conflict.
        # Exporting fewer catalogue fields must never create stronger evidence.
        choices = list(itertools.product(('', 'C123', 'C987'), ('', 'JP2', 'JMP')))
        for left, right in itertools.product(choices, repeat=2):
            with self.subTest(left=left, right=right):
                a = parse_enet(board(row('P', *left, uid='p')))
                b = parse_enet(board(row('Q', *right)))
                out = results(rules('P'), a, b)[1]
                conflicts = any(x != y for x, y in zip(left, right) if x and y)
                if conflicts:
                    self.assertEqual(out['state'], 'fail')
                else:
                    self.assertEqual(out['code'], 'possible_rename')
                    self.assertEqual(out['path'], [])

    def test_uid_pinout_and_review_controls(self):
        a = parse_enet(board(row('P', uid='p')))
        for new, expected in ((row('Q', sku='', uid='p'), 'unexpected_rename'),
                              (row('Q', sku='', uid='q'), None),
                              (row('Q', sku='', pins={'1': 'L', '3': 'R'}), None),
                              (row('P', sku='', uid='p'), 'different_part')):
            b = parse_enet(board(new))
            out = results(rules('P'), a, b)[1]
            if expected:
                self.assertEqual(out['code'], expected)
            else:
                self.assertEqual(out['state'], 'fail')
        b = parse_enet(board(row('Q', sku='')))
        self.assertEqual(results(rules('P', identity='reviewed_refs'), a, b)[1]['state'], 'fail')
        twin = row('Q', sku='', uid='q')
        before = parse_enet(board(row('P'), twin))
        after = parse_enet(board(twin))
        self.assertEqual(results(rules('P'), before, after)[1]['state'], 'fail')

    def test_candidate_order_cannot_hide_an_unresolved_rename(self):
        a = parse_enet(board(row('P', uid='p')))
        for pair in itertools.permutations((row('Q', sku='C987'), row('Z', model=''))):
            b = parse_enet(board(*pair))
            self.assertEqual(results(rules('P'), a, b)[1]['code'], 'possible_rename')

    def test_no_false_verified_removal_in_report_or_gate(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            doc = dict(schema='pintrace/1', title='Jumpers', source='J1.1', target='J2.1',
                       bridges=[dict(ref='P', pins=['1', '2'])],
                       snapshots=[dict(id=i, enet=i+'.enet') for i in 'AB'],
                       replay={'from': 'A', 'to': 'B'})
            (root/'A.enet').write_bytes(board(row('P', uid='p')))
            path = root/'manifest.json'
            path.write_text(json.dumps(doc), encoding='utf-8')
            for sku, model in itertools.product(('', 'C123'), ('', 'JP2')):
                with self.subTest(sku=sku, model=model):
                    (root/'B.enet').write_bytes(board(row('Q', sku, model)))
                    report = analyze(load_manifest(path))
                    final = report['snapshots'][1]
                    self.assertEqual((final['state'], final['code']), ('unknown', 'possible_rename'))
                    self.assertIsNone(final['change'])
                    self.assertIsNone(report['summary']['first_break'])
                    self.assertEqual(report['replay']['state'], 'unavailable')
                    self.assertEqual(exit_code(report), 4)
