"""Use WebOS Accounts' retained session records to close revoked monitor access."""
from contextlib import closing

from webos_accounts.policy_service import connection, policy


def active_session(issuer, subject, sid):
    with issuer.lock:
        now = issuer.now()
        for digest, session in issuer.sessions.items():
            if (
                session['sid'] == sid
                and session['sub'] == subject
                and session['kind'] == 'registered'
                and session['deadline'] > now
            ):
                with closing(connection(issuer.db)) as db:
                    db.execute('BEGIN')
                    row = db.execute(
                        'SELECT a.username FROM registered_sessions s JOIN accounts a ON a.subject=? '
                        'WHERE s.token_digest=? AND s.deadline>?',
                        (subject, digest, now),
                    ).fetchone()
                    if row is None or row[0] != session['name']:
                        return False
                    disabled, generation = policy(db, subject)
                    return not disabled and generation == session['_account_generation']
    return False
