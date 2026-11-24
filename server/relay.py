"""Serve one fixed monitor through a signed, owner-only RFB relay."""

import asyncio
from dataclasses import dataclass
from pathlib import Path
import re
import secrets
import threading
import time
import uuid

from aiohttp import WSMsgType, web
from webos_storage.policy import Denied


PATH = '/remote-desktop-wire'
PROTOCOL = 'webos-rfb.v1'
TARGET = 'llm-49'
MODE = 'monitor'
TICKET_TTL = 20
MAX_CHUNK = 65536


@dataclass(frozen=True)
class Ticket:
    session: str
    expires: float
    session_deadline: int


class OwnerRelay:
    def __init__(self, origin, owner, command, active_session, clock=time.time):
        if not owner.startswith('user:') or str(uuid.UUID(owner[5:])) != owner[5:]:
            raise ValueError('A registered WebOS subject is required')
        command = Path(command)
        if not command.is_absolute() or not command.is_file():
            raise ValueError('An installed monitor connector is required')
        self.origin = origin
        self.owner = owner
        self.command = command
        self.active_session = active_session
        self.clock = clock
        self.tickets = {}
        self.lock = threading.Lock()
        self.connected = False

    def issue(self, principal, fields):
        if (
            principal.kind != 'registered'
            or principal.sub != self.owner
            or not self.active_session(self.owner, principal.sid)
        ):
            raise Denied('Remote desktop is available to the owner account.')
        if fields != {'resource': 'remote-desktop', 'operation': 'monitor-ticket', 'target': TARGET, 'mode': MODE}:
            raise Denied('This monitor is unavailable.')
        now = self.clock()
        deadline = min(now + TICKET_TTL, principal.deadline)
        if deadline <= now:
            raise Denied('The session expired.')
        with self.lock:
            self.tickets = {token: entry for token, entry in self.tickets.items() if entry.expires > now}
            if len(self.tickets) >= 8:
                raise Denied('Try opening the monitor again in a moment.')
            token = secrets.token_urlsafe(32)
            self.tickets[token] = Ticket(principal.sid, deadline, principal.deadline)
        return {'ticket': token, 'path': PATH}

    def claim(self, token):
        with self.lock:
            ticket = self.tickets.pop(token, None)
        if ticket is None or ticket.expires <= self.clock():
            raise web.HTTPForbidden()
        return ticket

    async def websocket(self, request):
        if request.raw_path != PATH or request.headers.getall('Origin', []) != [self.origin]:
            raise web.HTTPForbidden()
        offered = request.headers.getall('Sec-WebSocket-Protocol', [])
        if len(offered) != 1:
            raise web.HTTPForbidden()
        match = re.fullmatch(re.escape(PROTOCOL) + r', ?([A-Za-z0-9_-]{43})', offered[0])
        socket = web.WebSocketResponse(protocols=[PROTOCOL], max_msg_size=MAX_CHUNK, heartbeat=15)
        if not match or not socket.can_prepare(request).ok:
            raise web.HTTPForbidden()
        ticket = self.claim(match[1])
        if not await asyncio.to_thread(self.active_session, self.owner, ticket.session):
            raise web.HTTPForbidden()
        if self.connected:
            raise web.HTTPConflict(text='Another owner browser is using the monitor.')
        self.connected = True
        process = None
        try:
            process = await asyncio.create_subprocess_exec(
                self.command,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await socket.prepare(request)
            await self.bridge(socket, process, ticket)
        finally:
            try:
                if process is not None:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
                    await process.wait()
            finally:
                self.connected = False
        await socket.close()
        return socket

    async def bridge(self, socket, process, ticket):
        async def monitor_session():
            while self.clock() < ticket.session_deadline:
                if not await asyncio.to_thread(self.active_session, self.owner, ticket.session):
                    break
                await asyncio.sleep(2)

        async def send_to_desktop():
            async for message in socket:
                if message.type != WSMsgType.BINARY:
                    return
                process.stdin.write(message.data)
                await process.stdin.drain()

        async def send_to_browser():
            while chunk := await process.stdout.read(MAX_CHUNK):
                await socket.send_bytes(chunk)

        tasks = [asyncio.create_task(operation()) for operation in
                 (monitor_session, send_to_desktop, send_to_browser)]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except (ConnectionError, BrokenPipeError):
            pass
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
