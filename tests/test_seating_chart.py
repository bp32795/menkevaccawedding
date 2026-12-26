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

    def setUp(self):
        """Create two independent admin clients backed by one fake Cosmos document."""
        config_patch = patch.dict(app.config, {
            'TESTING': True, 'RSVP_ADMIN_PASSWORD': 'test-seating-password'
        })
        config_patch.start()
        self.addCleanup(config_patch.stop)
        self.client = app.test_client()
        self.partner = app.test_client()
        self.auth = ('admin', 'test-seating-password')
        self.document = None
        self.container = Mock()
        self.container.query_items.return_value = [
            {'id': 'household-one', 'names': ['Taylor Smith', 'Jordan Smith']},
            {'id': 'household-two', 'names': ['Taylor Smith']}
        ]
        self.container.read_item.side_effect = self.read_chart
        self.container.create_item.side_effect = self.create_chart
        self.container.replace_item.side_effect = self.replace_chart
        container_patch = patch('app.get_response_container', return_value=self.container)
        container_patch.start()
        self.addCleanup(container_patch.stop)

    def read_chart(self, **kwargs):
        """Read a copy, as a remote client would."""
        if self.document is None:
            raise exceptions.CosmosResourceNotFoundError(status_code=404)
        return copy.deepcopy(self.document)

    def create_chart(self, body):
        """Allow only one writer to create the shared chart."""
        if self.document is not None:
            raise exceptions.CosmosResourceExistsError(status_code=409)
        self.document = dict(copy.deepcopy(body), _etag='version-1')
        return copy.deepcopy(self.document)

    def replace_chart(self, item, body, etag, match_condition):
        """Simulate Cosmos's atomic conditional replacement."""
        self.assertEqual(match_condition, MatchConditions.IfNotModified)
        if etag != self.document['_etag']:
            raise exceptions.CosmosAccessConditionFailedError(status_code=412)
        version = int(self.document['_etag'].split('-')[1]) + 1
        self.document = dict(copy.deepcopy(body), _etag=f'version-{version}')
        return copy.deepcopy(self.document)

    def load_chart(self, client=None):
        """Load the page and its JSON bootstrap data."""
        response = (client or self.client).get('/rsvp/admin/seating', auth=self.auth)
        self.assertEqual(response.status_code, 200)
        soup = BeautifulSoup(response.data, 'html.parser')
        return json.loads(soup.select_one('#seating-data').string)

    def save_chart(self, data, assignments, client=None):
        """Submit one chart version using the client's own CSRF token."""
        return (client or self.client).post('/rsvp/admin/seating', auth=self.auth, json={
            'csrf_token': data['csrf_token'],
            'version': data['version'],
            'assignments': assignments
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
        self.assertEqual(self.document['document_type'], 'seating_chart')
        self.assertNotIn('csrf_token', self.document)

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
        self.assertEqual(self.document['assignments'], {'1': guest_id})
        self.document = None
        self.container.create_item.side_effect = exceptions.CosmosResourceExistsError(status_code=409)
        self.assertEqual(self.save_chart(first, {}).status_code, 409)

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

    def test_roster_changes_preserve_saved_names(self):
        """Removing an imported household must not silently erase assigned seats."""
        data = self.load_chart()
        guest_id = next(iter(data['guests']))
        self.save_chart(data, {'1': guest_id})
        self.container.query_items.return_value = []
        latest = self.load_chart()
        self.assertIn(guest_id, latest['guests'])
        self.assertEqual(latest['assignments'], {'1': guest_id})
        self.assertEqual(self.save_chart(latest, {}).status_code, 200)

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
