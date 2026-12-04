"""Relay signed WebOS sessions to their assigned monitor or workspace."""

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
TICKET_TTL = 20
MAX_CHUNK = 65536


@dataclass(frozen=True)
class Destination:
    subject: str
    target: str
    mode: str
    command: Path

    def __post_init__(self):
        if not self.subject.startswith('user:') or str(uuid.UUID(self.subject[5:])) != self.subject[5:]:
            raise ValueError('A registered WebOS subject is required')
        if not self.command.is_absolute() or not self.command.is_file():
            raise ValueError('An installed desktop connector is required')


@dataclass(frozen=True)
class Ticket:
    destination: Destination
    session: str
    expires: float
    session_deadline: int


class OwnerRelay:
    def __init__(self, origin, owner, command, active_session, clock=time.time, *, workspace=None):
        self.origin = origin
        self.destinations = [Destination(owner, 'llm-49', 'monitor', Path(command))]
        if workspace is not None:
            if not isinstance(workspace, dict) or set(workspace) != {'subject', 'command'}:
                raise ValueError('A workspace subject and connector are required')
            self.destinations.append(Destination(workspace['subject'], 'llm-79', 'workspace', Path(workspace['command'])))
        self.active_session = active_session
        self.clock = clock
        self.tickets = {}
        self.lock = threading.Lock()
        self.connected = set()

    def issue(self, principal, fields):
        if principal.kind != 'registered' or not self.active_session(principal.sub, principal.sid):
            raise Denied('Sign in to use Remote Desktop.')
        assigned = [dest for dest in self.destinations if dest.subject == principal.sub]
        if fields == {'resource': 'remote-desktop', 'operation': 'list'}:
            return {'destinations': [{'target': dest.target, 'mode': dest.mode} for dest in assigned]}
        for dest in assigned:
            if fields == {'resource': 'remote-desktop', 'operation': 'monitor-ticket',
                          'target': dest.target, 'mode': dest.mode}:
                break
        else:
            raise Denied('This remote desktop is unavailable.')
        now = self.clock()
        deadline = min(now + TICKET_TTL, principal.deadline)
        if deadline <= now:
            raise Denied('The session expired.')
        with self.lock:
            self.tickets = {token: entry for token, entry in self.tickets.items() if entry.expires > now}
            if sum(ticket.destination.subject == principal.sub for ticket in self.tickets.values()) >= 8:
                raise Denied('Try opening the desktop again in a moment.')
            token = secrets.token_urlsafe(32)
            self.tickets[token] = Ticket(dest, principal.sid, deadline, principal.deadline)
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
        dest = ticket.destination
        if not await asyncio.to_thread(self.active_session, dest.subject, ticket.session):
            raise web.HTTPForbidden()
        if dest in self.connected:
            raise web.HTTPConflict(text='Another browser is using this desktop.')
        self.connected.add(dest)
        process = None
        try:
            process = await asyncio.create_subprocess_exec(
                dest.command,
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
                self.connected.discard(dest)
        await socket.close()
        return socket

    async def bridge(self, socket, process, ticket):
        async def monitor_session():
            while self.clock() < ticket.session_deadline:
                if not await asyncio.to_thread(self.active_session, ticket.destination.subject, ticket.session):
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
