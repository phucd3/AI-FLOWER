"""Loopback-only TEST delivery, retry, deduplication and operator lifecycle rehearsal."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from json import dumps, loads
from sqlite3 import connect
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler
from uuid import UUID, uuid4


SEVERITY = {
    "REVIEW_EXPIRED": "P1", "LEDGER_MISMATCH": "P0", "DECISION_BLOCKED": "P1",
    "CALLBACK_ABNORMAL": "P1", "WORKER_INTERRUPTED": "P0", "BACKUP_INVALID": "P0",
}


def exercise(observed, scratch):
    assert set(observed) == set(SEVERITY) and all(callable(handler) for handler in observed.values())
    receiver_path = scratch / "received.sqlite"
    outbox_path = scratch / "outbox.sqlite"
    with connect(receiver_path) as db:
        db.execute("CREATE TABLE received(id TEXT PRIMARY KEY, kind TEXT UNIQUE, state TEXT NOT NULL)")
        db.execute("CREATE TABLE history(id TEXT NOT NULL, state TEXT NOT NULL, UNIQUE(id,state))")
    with connect(outbox_path) as db:
        db.execute("CREATE TABLE outbox(kind TEXT PRIMARY KEY,id TEXT UNIQUE, attempts INT DEFAULT 0, sent INT DEFAULT 0)")
    failures = dict.fromkeys(SEVERITY, 0)
    deliveries = []

    class Receiver(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 384:
                self.send_error(413)
                return
            raw = self.rfile.read(size)
            try:
                body = loads(raw)
                UUID(body["id"])
                if self.path == "/deliver" and set(body) == {"id", "kind", "severity", "environment"}:
                    status = self.deliver(body, raw)
                elif self.path in ("/acknowledge", "/resolve") and set(body) == {"id"}:
                    status = self.transition(body["id"])
                else:
                    status = 400
            except (KeyError, ValueError, TypeError):
                status = 400
            self.send_response(status)
            self.end_headers()

        def deliver(self, body, raw):
            kind = body["kind"]
            if body["environment"] != "TEST" or SEVERITY.get(kind) != body["severity"]:
                return 400
            deliveries.append(raw)
            failures[kind]+=1
            if failures[kind] == 1:
                return 503  # Channel unavailable before delivery.
            with connect(receiver_path) as db:
                saved = db.execute("INSERT OR IGNORE INTO received VALUES (?,?,'RECEIVED')", (body["id"],kind))
                if saved.rowcount:
                    db.execute("INSERT INTO history VALUES (?,'RECEIVED')", (body["id"],))
                elif not db.execute("SELECT 1 FROM received WHERE id=? AND kind=?", (body["id"],kind)).fetchone():
                    return 409
            # Exercise acknowledgment loss after durable receipt, so replay
            # must deduplicate at the receiver as well as in the outbox.
            if failures[kind] == 2:
                return 503
            return 204

        def transition(self, alert_id):
            previous, current = ("RECEIVED","ACKNOWLEDGED") if self.path=="/acknowledge" else ("ACKNOWLEDGED","RESOLVED")
            with connect(receiver_path) as db:
                if not db.execute("UPDATE received SET state=? WHERE id=? AND state=?", (current,alert_id,previous)).rowcount:
                    return 409
                db.execute("INSERT INTO history VALUES (?,?)", (alert_id,current))
            return 204

    with ThreadingHTTPServer(("127.0.0.1",0),Receiver) as receiver:
        serving = Thread(target=receiver.serve_forever, daemon=True)
        serving.start()
        opener = build_opener(ProxyHandler({}))
        origin = f"http://127.0.0.1:{receiver.server_port}"

        def submit(path, payload):
            request=Request(origin+path, dumps(payload).encode(), {"Content-Type":"application/json"}, method="POST")
            try:
                with opener.open(request, timeout=3) as response:
                    return response.status
            except HTTPError as error:
                with error:
                    return error.code

        try:
            # Each poll sees the same open incident. Stable incident keys keep
            # the outbox at one entry per incident after repeated detection.
            for _ in range(3):
                with connect(outbox_path) as db:
                    db.executemany("INSERT OR IGNORE INTO outbox(kind,id) VALUES (?,?)",
                                   [(kind,str(uuid4())) for kind in observed])
            for attempt, expected in enumerate((503,503,204)):
                with connect(outbox_path) as db:
                    for kind, alert_id in db.execute("SELECT kind,id FROM outbox WHERE sent=0").fetchall():
                        payload = {"id":alert_id,"kind":kind,"severity":SEVERITY[kind],"environment":"TEST"}
                        status = submit("/deliver", payload)
                        assert status == expected
                        db.execute("UPDATE outbox SET attempts=attempts+1,sent=? WHERE id=?", (status==204,alert_id))
                with connect(receiver_path) as db:
                    assert db.execute("SELECT count(*) FROM received").fetchone() == (0 if attempt==0 else 6,)
            with connect(outbox_path) as db:
                ids = list(db.execute("SELECT kind,id FROM outbox WHERE sent=1 AND attempts=3"))
            assert len(ids) == 6
            for kind, alert_id in ids:
                assert submit("/resolve", {"id":alert_id}) == 409
                assert submit("/acknowledge", {"id":alert_id}) == 204
                observed[kind]()
                assert submit("/resolve", {"id":alert_id}) == 204
            with connect(receiver_path) as db:
                assert db.execute("SELECT count(*) FROM received WHERE state='RESOLVED'").fetchone() == (6,)
                assert db.execute("SELECT count(*) FROM history").fetchone() == (18,)
            assert len(deliveries)==18
            assert all(set(loads(raw)) == {"id","kind","severity","environment"} for raw in deliveries)
            assert all(loads(raw)["environment"] == "TEST" for raw in deliveries)
        finally:
            receiver.shutdown()
            serving.join(timeout=5)
    return {"delivered":6, "acknowledged":6, "resolved":6, "delivery_attempts":18,
            "duplicate_incidents":0, "kinds":sorted(observed)}
