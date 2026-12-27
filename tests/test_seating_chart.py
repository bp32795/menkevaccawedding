"""Tests for the shared, private seating chart."""

import copy
import json
import unittest
from unittest.mock import Mock, patch

from azure.core import MatchConditions
from azure.cosmos import exceptions
from bs4 import BeautifulSoup

from app import app


class SeatingChartTestCase(unittest.TestCase):
    """Verify shared persistence, optimistic concurrency, and private access."""

    default_id = 'wedding-seating-chart'

    def setUp(self):
        """Create two independent admin clients backed by a fake Cosmos container."""
        config_patch = patch.dict(app.config, {
            'TESTING': True, 'RSVP_ADMIN_PASSWORD': 'test-seating-password'
        })
        config_patch.start()
        self.addCleanup(config_patch.stop)
        self.client = app.test_client()
        self.partner = app.test_client()
        self.auth = ('admin', 'test-seating-password')
        self.documents = {}
        self.container = Mock()
        self.households = [
            {'id': 'household-one', 'names': ['Taylor Smith', 'Jordan Smith']},
            {'id': 'household-two', 'names': ['Taylor Smith']}
        ]
        self.responses = [{
            'id': 'response-one', 'attending': 'yes',
            'party_names': 'Taylor Smith, Jordan Smith'
        }]
        self.overrides = [
            {'id': 'match-one', 'household_id': 'household-one', 'rsvp_ids': ['response-one']},
            {'id': 'match-two', 'household_id': 'household-two', 'rsvp_ids': ['response-one']}
        ]
        self.container.query_items.side_effect = self.query_documents
        self.container.read_item.side_effect = self.read_chart
        self.container.create_item.side_effect = self.create_chart
        self.container.replace_item.side_effect = self.replace_chart
        container_patch = patch('app.get_response_container', return_value=self.container)
        container_patch.start()
        self.addCleanup(container_patch.stop)

    def query_documents(self, query, parameters, **kwargs):
        """Return the requested type of mocked Cosmos document."""
        document_type = parameters[0]['value']
        return {
            'guest_household': self.households,
            'rsvp_household_match': self.overrides,
            'rsvp': self.responses,
            'named_seating_chart': [
                {key: chart[key] for key in ('name', '_etag') if key in chart}
                for chart in self.documents.values()
                if chart['document_type'] == 'named_seating_chart' or chart['id'] == self.default_id
            ]
        }[document_type]

    def read_chart(self, item, partition_key):
        """Read a copy, as a remote client would."""
        self.assertEqual(item, partition_key)
        if item not in self.documents:
            raise exceptions.CosmosResourceNotFoundError(status_code=404)
        return copy.deepcopy(self.documents[item])

    def create_chart(self, body):
        """Allow only one writer to create the shared chart."""
        if body['id'] in self.documents:
            raise exceptions.CosmosResourceExistsError(status_code=409)
        chart = self.documents[body['id']] = dict(copy.deepcopy(body), _etag='version-1')
        return copy.deepcopy(chart)

    def replace_chart(self, item, body, etag, match_condition):
        """Simulate Cosmos's atomic conditional replacement."""
        self.assertEqual(match_condition, MatchConditions.IfNotModified)
        self.assertEqual(item, body['id'])
        current_version = self.documents[item]['_etag']
        if etag != current_version:
            raise exceptions.CosmosAccessConditionFailedError(status_code=412)
        version = int(current_version.split('-')[1]) + 1
        chart = self.documents[item] = dict(copy.deepcopy(body), _etag=f'version-{version}')
        return copy.deepcopy(chart)

    def load_chart(self, client=None, name=''):
        """Load the page and its JSON bootstrap data."""
        response = (client or self.client).get(
            '/rsvp/admin/seating', auth=self.auth, query_string={'name': name}
        )
        self.assertEqual(response.status_code, 200)
        soup = BeautifulSoup(response.data, 'html.parser')
        return json.loads(soup.select_one('#seating-data').string)

    def save_chart(self, data, assignments, client=None, **fields):
        """Submit one chart version using the client's own CSRF token."""
        return (client or self.client).post('/rsvp/admin/seating', auth=self.auth, json={
            'csrf_token': data['csrf_token'],
            'version': data['version'],
            'assignments': assignments,
            **fields
        })

    def test_authentication_and_privacy_on_both_methods(self):
        """Protect guest names and writes before touching the database."""
        for method in ('get', 'post'):
            for auth in (None, ('admin', 'wrong'), ('guest', self.auth[1])):
                response = getattr(self.client, method)('/rsvp/admin/seating', auth=auth)
                self.assertEqual(response.status_code, 401)
                self.assertIn('no-store', response.headers['Cache-Control'])
                self.assertEqual(response.headers['X-Robots-Tag'], 'noindex, nofollow')
                self.assertEqual(response.headers['Referrer-Policy'], 'no-referrer')
        self.container.query_items.assert_not_called()
        with patch.dict(app.config, {'RSVP_ADMIN_PASSWORD': ''}):
            self.assertEqual(
                self.client.get('/rsvp/admin/seating', auth=self.auth).status_code, 503
            )

    def test_shared_copy_and_distinct_guests_with_same_name(self):
        """Persist boundary seats and load them from an independent browser session."""
        data = self.load_chart()
        self.assertEqual(len(data['guests']), 3)
        ids = list(data['guests'])
        self.assertNotEqual(ids[0], ids[2])
        assignments = {'1': ids[0], '96': ids[2]}
        saved = self.save_chart(data, assignments)
        self.assertEqual(saved.status_code, 200)
        partner_data = self.load_chart(self.partner)
        self.assertEqual(partner_data['assignments'], assignments)
        self.assertEqual(partner_data['version'], saved.json['version'])
        updated = self.save_chart(partner_data, {'16': ids[0]}, self.partner)
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(self.load_chart()['assignments'], {'16': ids[0]})
        self.assertEqual(self.documents[self.default_id]['document_type'], 'seating_chart')
        self.assertNotIn('csrf_token', self.documents[self.default_id])

    def test_named_charts_can_be_loaded_printed_and_overwritten_independently(self):
        """Keep the original chart and share separate named saves, including write-ins."""
        data = self.load_chart()
        guest = 'household-one:0'
        write_in = 'manual:933a86bf-6d56-437a-bdd8-13c84ee90bc6'
        initial = self.save_chart(data, {'1': guest})
        self.assertEqual(initial.status_code, 200)
        self.assertEqual(self.load_chart(name='Default')['assignments'], {'1': guest})
        first = self.save_chart(
            data, {'17': write_in}, name='  Family & friends  ',
            manual_guests={write_in: 'Guest A'}
        )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(self.save_chart(data, {'33': guest}, name='Alternate').status_code, 200)

        loaded = self.load_chart(self.partner, name='Family & friends')
        self.assertEqual(loaded['name'], 'Family & friends')
        self.assertEqual(loaded['assignments'], {'17': write_in})
        self.assertEqual(loaded['manual_guests'], {write_in: 'Guest A'})
        self.assertEqual(
            [chart['name'] for chart in loaded['saved_charts']],
            ['Default', 'Alternate', 'Family & friends']
        )
        self.assertEqual(loaded['saved_charts'][0]['version'], initial.json['version'])
        printed = self.partner.get(
            '/rsvp/admin/seating', auth=self.auth,
            query_string={'name': 'Family & friends', 'print': 1}
        )
        soup = BeautifulSoup(printed.data, 'html.parser')
        self.assertIn('Family & friends', soup.h1.get_text())
        self.assertIn('Guest A', soup.select('[data-print-table]')[1].get_text())
        self.assertNotIn('Taylor Smith', soup.get_text())

        overwritten = self.save_chart(loaded, {'18': write_in}, self.partner, name=loaded['name'])
        self.assertEqual(overwritten.status_code, 200)
        self.assertEqual(self.load_chart(name=loaded['name'])['assignments'], {'18': write_in})
        self.assertEqual(self.load_chart(name='Alternate')['assignments'], {'33': guest})
        self.assertEqual(self.load_chart()['assignments'], {'1': guest})
        default_updated = self.save_chart(
            loaded, {'2': guest}, self.partner, name='default', version=initial.json['version']
        )
        self.assertEqual(default_updated.status_code, 200)
        self.assertEqual(self.load_chart()['assignments'], {'2': guest})

    def test_named_charts_reject_stale_overwrites_and_invalid_or_missing_names(self):
        """Protect a named chart from stale writers and accidental creation on load."""
        data = self.load_chart()
        self.assertEqual(self.save_chart(data, {}, name='Draft').status_code, 200)
        loaded = self.load_chart(self.partner, name='Draft')
        self.assertEqual(self.save_chart(loaded, {}, self.partner, name='Draft').status_code, 200)
        self.assertEqual(self.save_chart(data, {}, name='Draft').status_code, 409)
        self.assertEqual(self.save_chart(loaded, {}, self.partner, name='Draft').status_code, 409)
        for name in ('  ', 'a' * 81, 'Draft\nOne', None):
            self.assertEqual(self.save_chart(data, {}, name=name).status_code, 400)
        missing = self.client.get(
            '/rsvp/admin/seating', auth=self.auth, query_string={'name': 'Missing'}
        )
        self.assertEqual(missing.status_code, 404)

    def test_table_names_are_saved_per_layout_and_printed_after_rsvp_cleanup(self):
        """Preserve custom names through seat cleanup and keep layouts independent."""
        default = self.load_chart()
        self.assertEqual(default['table_names'], {})
        saved = self.save_chart(
            default, {'1': 'household-one:0'}, name='Family',
            table_names={'1': '  Family & friends  ', '6': 'Wedding Party'}
        )
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(self.load_chart()['table_names'], {})
        self.responses.clear()
        self.overrides.clear()
        printed = self.partner.get(
            '/rsvp/admin/seating', auth=self.auth,
            query_string={'name': 'Family', 'print': 1}
        )
        self.assertEqual(printed.status_code, 200)
        tables = BeautifulSoup(printed.data, 'html.parser').select('[data-print-table]')
        self.assertIn('Family & friends', tables[0].h2.get_text())
        self.assertIn('Table 2', tables[1].h2.get_text())
        self.assertIn('Wedding Party', tables[5].caption.get_text())
        loaded = self.load_chart(self.partner, name='Family')
        self.assertEqual(loaded['assignments'], {})
        self.assertEqual(loaded['table_names'], {'1': 'Family & friends', '6': 'Wedding Party'})
        self.assertEqual(
            self.save_chart(loaded, {}, self.partner, name='Family').status_code, 200
        )
        loaded = self.load_chart(name='Family')
        self.assertIn('1', loaded['table_names'])
        self.assertEqual(
            self.save_chart(loaded, {}, name='Family', table_names={'6': 'Wedding Party'})
            .status_code, 200
        )
        self.assertEqual(self.load_chart(name='Family')['table_names'], {'6': 'Wedding Party'})

    def test_invalid_table_names_do_not_save(self):
        """Reject unknown tables, non-text labels, and unprintable or oversized names."""
        data = self.load_chart()
        for names in ([], {'7': 'Outside'}, {'1': 12}, {'1': '  '},
                      {'2': 'Line\nbreak'}, {'6': 'a' * 61}):
            with self.subTest(names=names):
                self.assertEqual(self.save_chart(data, {}, table_names=names).status_code, 400)
        self.container.create_item.assert_not_called()

    def test_stale_saves_and_creation_races_do_not_overwrite(self):
        """Conflicts retain the first writer's seats, including atomic write races."""
        first = self.load_chart()
        second = self.load_chart(self.partner)
        guest_id = next(iter(first['guests']))
        self.assertEqual(self.save_chart(first, {'1': guest_id}).status_code, 200)
        self.assertEqual(self.save_chart(second, {'2': guest_id}, self.partner).status_code, 409)
        current = self.load_chart()
        self.container.replace_item.side_effect = exceptions.CosmosAccessConditionFailedError(
            status_code=412
        )
        self.assertEqual(self.save_chart(current, {'3': guest_id}).status_code, 409)
        self.assertEqual(self.documents[self.default_id]['assignments'], {'1': guest_id})
        self.documents.clear()
        self.container.create_item.side_effect = exceptions.CosmosResourceExistsError(status_code=409)
        self.assertEqual(self.save_chart(first, {}).status_code, 409)

    def test_write_ins_persist_across_sessions_and_rsvp_cleanup(self):
        """A seating-only guest stays available and printable without a Yes RSVP."""
        guest_id = 'manual:933a86bf-6d56-437a-bdd8-13c84ee90bc6'
        data = self.load_chart()
        saved = self.client.post('/rsvp/admin/seating', auth=self.auth, json={
            'csrf_token': data['csrf_token'],
            'version': data['version'],
            'assignments': {'1': 'household-one:0'},
            'manual_guests': {guest_id: 'Write-in Guest'}
        })
        self.assertEqual(saved.status_code, 200)
        partner_data = self.load_chart(self.partner)
        self.assertEqual(partner_data['guests'][guest_id], 'Write-in Guest')
        self.assertEqual(self.save_chart(
            partner_data, {'1': 'household-one:0', '2': guest_id}, self.partner
        ).status_code, 200)

        self.responses[0]['attending'] = 'no'
        printed = self.client.get('/rsvp/admin/seating?print=1', auth=self.auth)
        self.assertEqual(printed.status_code, 200)
        self.assertIn(b'Write-in Guest', printed.data)
        self.assertEqual(self.load_chart()['assignments'], {'2': guest_id})

    def test_invalid_write_ins_cannot_overwrite_rsvp_guests(self):
        """Reject imported IDs, blank names and invalid write-in payloads."""
        data = self.load_chart()
        guest_id = 'manual:933a86bf-6d56-437a-bdd8-13c84ee90bc6'
        for manual_guests in ([], {'household-one:0': 'Override'}, {guest_id: '  '},
                              {guest_id: 'X' * 101}):
            with self.subTest(manual_guests=manual_guests):
                response = self.client.post('/rsvp/admin/seating', auth=self.auth, json={
                    'csrf_token': data['csrf_token'],
                    'version': data['version'],
                    'assignments': {},
                    'manual_guests': manual_guests
                })
                self.assertEqual(response.status_code, 400)
        self.container.create_item.assert_not_called()

    def test_invalid_assignments_and_csrf_are_rejected(self):
        """Reject malformed input, unknown names, duplicate guests, and out-of-range seats."""
        data = self.load_chart()
        guest_id = next(iter(data['guests']))
        for assignments in (
                [], {'0': guest_id}, {'97': guest_id}, {'01': guest_id},
                {'1': 'unknown'}, {'1': guest_id, '2': guest_id},
                {'1': None}, {'1': ['invalid']}):
            with self.subTest(assignments=assignments):
                self.assertEqual(self.save_chart(data, assignments).status_code, 400)
        response = self.client.post('/rsvp/admin/seating', auth=self.auth, json={
            'csrf_token': 'wrong', 'version': None, 'assignments': {}
        })
        self.assertEqual(response.status_code, 400)
        for payload in ([], {'csrf_token': 123}, {'csrf_token': data['csrf_token']}):
            response = self.client.post('/rsvp/admin/seating', auth=self.auth, json=payload)
            self.assertEqual(response.status_code, 400)
        self.container.create_item.assert_not_called()
        self.container.replace_item.assert_not_called()

    def test_ineligible_guests_are_removed_from_saved_seats(self):
        """An RSVP change removes affected seats from the shared saved document."""
        data = self.load_chart()
        self.save_chart(data, {'1': 'household-one:0', '2': 'household-one:1'})
        self.responses.append({
            'id': 'declined', 'party_names': 'Jordan Smith', 'attending': 'no'
        })
        self.overrides[0]['rsvp_ids'].append('declined')

        latest = self.load_chart()

        self.assertEqual(latest['assignments'], {'1': 'household-one:0'})
        self.assertNotIn('household-one:1', latest['guests'])
        self.assertEqual(self.documents[self.default_id]['assignments'], {'1': 'household-one:0'})
        self.assertEqual(latest['version'], 'version-2')
        self.assertEqual(self.load_chart(self.partner)['assignments'], latest['assignments'])

    def test_unmatched_no_response_is_conservatively_excluded(self):
        """A duplicate name on an unmatched decline is not offered for seating."""
        self.households = [
            {'id': 'one', 'names': ['Taylor Smith', 'Alex Lee']},
            {'id': 'two', 'names': ['Jordan Smith', 'Alex Lee']}
        ]
        self.responses = [
            {'id': 'yes-one', 'party_names': 'Taylor Smith', 'attending': 'yes'},
            {'id': 'yes-two', 'party_names': 'Jordan Smith', 'attending': 'yes'},
            {'id': 'no', 'party_names': 'Alex Lee', 'attending': 'no'}
        ]
        self.overrides = []

        data = self.load_chart()

        self.assertEqual(data['guests'], {
            'one:0': 'Taylor Smith', 'two:0': 'Jordan Smith'
        })

    def test_decline_manually_matched_elsewhere_does_not_exclude_a_namesake(self):
        """A resolved decline affects only the household it was matched to."""
        self.households = [
            {'id': 'one', 'names': ['Taylor Smith', 'Alex Lee']},
            {'id': 'two', 'names': ['Jordan Smith', 'Alex Lee']}
        ]
        self.responses = [
            {'id': 'yes-one', 'party_names': 'Taylor Smith', 'attending': 'yes'},
            {'id': 'yes-two', 'party_names': 'Jordan Smith', 'attending': 'yes'},
            {'id': 'no', 'party_names': 'Alex Lee', 'attending': 'no'}
        ]
        self.overrides = [{
            'id': 'match-two', 'household_id': 'two',
            'rsvp_ids': ['yes-two', 'no']
        }]

        data = self.load_chart()

        self.assertEqual(data['guests'], {
            'one:0': 'Taylor Smith', 'one:1': 'Alex Lee', 'two:0': 'Jordan Smith'
        })

    def test_only_yes_households_excluding_explicit_no_responses_are_seatable(self):
        """Include matched yes households, but exclude declines and unanswered households."""
        self.households = [
            {'id': 'one', 'names': ['Taylor Smith', 'Jordan Smith', 'Sam Smith']},
            {'id': 'two', 'names': ['Alex Jones']},
            {'id': 'three', 'names': ['Casey Brown']},
            {'id': 'four', 'names': ['Riley Green']}
        ]
        self.responses = [
            {'id': 'yes', 'party_names': 'Taylor Smith', 'attending': 'yes'},
            {'id': 'no', 'party_names': 'JORDAN SMITH', 'attending': 'no'},
            {'id': 'declined', 'party_names': 'Alex Jones', 'attending': 'no'}
        ]
        self.overrides = [{
            'id': 'match-four', 'household_id': 'four',
            'rsvp_ids': [], 'admin_declined': True
        }]

        data = self.load_chart()

        self.assertEqual(data['guests'], {
            'one:0': 'Taylor Smith', 'one:2': 'Sam Smith'
        })
        self.assertEqual(self.save_chart(data, {'1': 'one:1'}).status_code, 400)
        self.assertEqual(self.save_chart(data, {'1': 'two:0'}).status_code, 400)

    def test_automatic_seat_removal_does_not_overwrite_concurrent_edits(self):
        """An atomic conflict reports failure instead of discarding another edit."""
        data = self.load_chart()
        self.save_chart(data, {'1': 'household-one:0'})
        self.responses[0]['attending'] = 'no'
        self.container.replace_item.side_effect = exceptions.CosmosAccessConditionFailedError(
            status_code=412
        )
        response = self.client.get('/rsvp/admin/seating', auth=self.auth)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.documents[self.default_id]['assignments'], {'1': 'household-one:0'})

    def test_print_view_uses_the_saved_shared_chart(self):
        """Print the saved seats and occupancy, without unassigned guests."""
        self.households[1]['names'] = ['Unassigned Guest']
        data = self.load_chart()
        guest_id = next(iter(data['guests']))
        saved = self.save_chart(data, {'1': guest_id, '96': 'household-one:1'})
        self.assertEqual(saved.status_code, 200)

        response = self.client.get('/rsvp/admin/seating?print=1', auth=self.auth)

        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response.headers['Cache-Control'])
        soup = BeautifulSoup(response.data, 'html.parser')
        tables = soup.select('[data-print-table]')
        self.assertEqual(len(tables), 6)
        expected_rows = [[f'Seat {seat}', f'Seat {seat + 1}'] for seat in range(1, 17, 2)]
        for table in tables:
            self.assertEqual(
                [[cell.get_text(strip=True) for cell in row.select('th')]
                 for row in table.select('tbody tr')],
                expected_rows
            )
        self.assertIn('1 / 16', tables[0].get_text(' ', strip=True))
        self.assertEqual(tables[0].select_one('tbody tr').td.get_text(strip=True), 'Taylor Smith')
        self.assertIn('0 / 16', tables[1].get_text(' ', strip=True))
        self.assertIn('1 / 16', tables[5].get_text(' ', strip=True))
        self.assertEqual(tables[5].select('tbody tr:last-child td')[1].get_text(strip=True),
                         'Jordan Smith')
        self.assertNotIn('Unassigned Guest', soup.get_text())
        self.assertEqual(self.client.get('/rsvp/admin/seating?print=1').status_code, 401)

    def test_print_view_requires_a_saved_chart(self):
        """An unsaved chart cannot be mistaken for an exported shared chart."""
        response = self.client.get('/rsvp/admin/seating?print=1', auth=self.auth)
        self.assertEqual(response.status_code, 409)
        self.assertIn(b'Save the chart before printing', response.data)

    def test_print_view_removes_newly_ineligible_seats(self):
        """Printing uses the reconciled shared chart rather than stale assignments."""
        data = self.load_chart()
        self.assertEqual(self.save_chart(data, {'1': 'household-one:1'}).status_code, 200)
        self.responses.append({
            'id': 'declined', 'party_names': 'Jordan Smith', 'attending': 'no'
        })
        self.overrides[0]['rsvp_ids'].append('declined')

        response = self.client.get('/rsvp/admin/seating?print=1', auth=self.auth)

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'Jordan Smith', response.data)
        self.assertEqual(self.documents[self.default_id]['assignments'], {})

    def test_database_errors_are_visible(self):
        """Database failures are not mistaken for an empty or successfully saved chart."""
        with patch('app.get_response_container', return_value=None):
            response = self.client.get('/rsvp/admin/seating', auth=self.auth)
        self.assertEqual(response.status_code, 503)
        self.container.read_item.side_effect = exceptions.CosmosHttpResponseError(status_code=503)
        self.assertEqual(
            self.client.get('/rsvp/admin/seating', auth=self.auth).status_code, 503
        )
        self.container.read_item.side_effect = self.read_chart
        data = self.load_chart()
        self.container.create_item.side_effect = exceptions.CosmosHttpResponseError(status_code=503)
        self.assertEqual(self.save_chart(data, {}).status_code, 503)

    def test_homepage_welcome_party_details(self):
        """Publish the party's actual date, time, venue, and drop-in invitation."""
        response = self.client.get('/')
        soup = BeautifulSoup(response.data, 'html.parser')
        party = soup.select_one('#welcome-party')
        self.assertIsNotNone(party)
        text = party.get_text(' ', strip=True)
        for detail in ('December 31, 2026', '5:00', '8:00', 'Aunt Chilada', 'Drop in and out'):
            self.assertIn(detail, text)


if __name__ == '__main__':
    unittest.main()
