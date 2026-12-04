"""Offline verification of the WebOS remote desktop auth and lifecycle."""
import sys
import time
import asyncio
from pathlib import Path
from types import SimpleNamespace
import unittest

from aiohttp import WSServerHandshakeError, WSMsgType, web
from aiohttp.test_utils import TestClient, TestServer
from webos_storage.policy import Denied

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server.relay import OwnerRelay, PATH, PROTOCOL

OWNER = 'user:11111111-1111-4111-8111-111111111111'
OTHER = 'user:22222222-2222-4222-8222-222222222222'
ORIGIN = 'http://127.0.0.1:8080'
FIELDS = {'resource': 'remote-desktop', 'operation': 'monitor-ticket',
          'target': 'llm-49', 'mode': 'monitor'}


class RelayTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sessions = {'owner-session'}
        self.now = time.time()
        self.relay = OwnerRelay(
            ORIGIN, OWNER, '/usr/bin/cat',
            lambda owner, sid: owner == OWNER and sid in self.sessions,
            clock=lambda: self.now,
        )
        self.owner = SimpleNamespace(kind='registered', sub=OWNER, sid='owner-session',
                                     deadline=int(self.now)+600)
        app = web.Application()
        app.router.add_get(PATH, self.relay.websocket)
        self.client = TestClient(TestServer(app))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()

    async def connect(self, ticket, origin=ORIGIN):
        return await self.client.ws_connect(
            PATH, headers={'Origin': origin}, protocols=[PROTOCOL, ticket])

    async def denied(self, ticket, origin=ORIGIN):
        with self.assertRaises(WSServerHandshakeError) as result:
            await self.connect(ticket, origin)
        self.assertIn(result.exception.status, (403, 409))

    async def test_owner_only_and_fixed_target(self):
        for user in (
            SimpleNamespace(kind='anonymous', sub=OWNER, sid='owner-session'),
            SimpleNamespace(kind='registered', sub=OTHER, sid='owner-session'),
            SimpleNamespace(kind='registered', sub=OWNER, sid='absent'),
        ):
            with self.assertRaises(Denied):
                self.relay.issue(user, FIELDS)
        for changed in ({'target': 'r730'}, {'mode': 'workspace'}, {'address': 'localhost'}):
            with self.assertRaises(Denied):
                self.relay.issue(self.owner, FIELDS | changed)
        await self.denied('a'*43)

    async def test_one_use_origin_and_bidirectional_close(self):
        ticket = self.relay.issue(self.owner, FIELDS)['ticket']
        await self.denied(ticket, 'http://127.0.0.1:8081')
        connection = await self.connect(ticket)
        self.assertEqual(connection.protocol, PROTOCOL)
        await connection.send_bytes(b'RFB frame')
        reply = await connection.receive(timeout=3)
        self.assertEqual(reply.type, WSMsgType.BINARY)
        self.assertEqual(reply.data, b'RFB frame')
        await self.denied(ticket)
        next_ticket = self.relay.issue(self.owner, FIELDS)['ticket']
        await self.denied(next_ticket)
        await connection.close()
        async with asyncio.timeout(3):
            while self.relay.connected:
                await asyncio.sleep(.01)
        self.assertFalse(self.relay.connected)

    async def test_expiry_and_revocation(self):
        expired = self.relay.issue(self.owner, FIELDS)['ticket']
        self.now += 21
        await self.denied(expired)
        ticket = self.relay.issue(self.owner, FIELDS)['ticket']
        connection = await self.connect(ticket)
        self.sessions.clear()
        self.assertEqual((await connection.receive(timeout=4)).type, WSMsgType.CLOSE)
        self.assertFalse(self.relay.connected)

    async def test_workspace_assignment_and_independent_connections(self):
        workspace_session = 'workspace-session'
        workspace = SimpleNamespace(kind='registered', sub=OTHER, sid=workspace_session,
                                    deadline=self.owner.deadline)
        sessions = {(OWNER, self.owner.sid), (OTHER, workspace_session)}
        self.relay = OwnerRelay(ORIGIN, OWNER, '/usr/bin/cat', lambda sub, sid: (sub, sid) in sessions,
                                clock=lambda: self.now, workspace={'subject': OTHER, 'command': '/usr/bin/cat'})
        app = web.Application()
        app.router.add_get(PATH, self.relay.websocket)
        await self.client.close()
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        listing = {'resource': 'remote-desktop', 'operation': 'list'}
        monitor = {'target': 'llm-49', 'mode': 'monitor'}
        desktop = {'target': 'llm-79', 'mode': 'workspace'}
        self.assertEqual(self.relay.issue(self.owner, listing), {'destinations': [monitor]})
        self.assertEqual(self.relay.issue(workspace, listing), {'destinations': [desktop]})
        for principal, wrong in [(workspace, monitor), (self.owner, desktop),
                                 (workspace, desktop | {'mode': 'monitor'})]:
            with self.assertRaises(Denied):
                self.relay.issue(principal, FIELDS | wrong)
        third = SimpleNamespace(kind='registered', sub='user:33333333-3333-4333-8333-333333333333',
                                sid='unassigned', deadline=self.owner.deadline)
        sessions.add((third.sub, third.sid))
        self.assertEqual(self.relay.issue(third, listing), {'destinations': []})
        with self.assertRaises(Denied):
            self.relay.issue(third, FIELDS | desktop)
        with self.assertRaises(Denied):
            self.relay.issue(SimpleNamespace(kind='anonymous'), listing)
        active_monitor = await self.connect(self.relay.issue(self.owner, FIELDS)['ticket'])
        active_workspace = await self.connect(self.relay.issue(workspace, FIELDS | desktop)['ticket'])
        await self.denied(self.relay.issue(workspace, FIELDS | desktop)['ticket'])
        await active_workspace.send_bytes(b'workspace')
        self.assertEqual((await active_workspace.receive(timeout=3)).data, b'workspace')
        sessions.remove((OTHER, workspace_session))
        self.assertEqual((await active_workspace.receive(timeout=4)).type, WSMsgType.CLOSE)
        await active_monitor.send_bytes(b'monitor')
        self.assertEqual((await active_monitor.receive(timeout=3)).data, b'monitor')
        await active_monitor.close()


if __name__ == '__main__':
    unittest.main()
