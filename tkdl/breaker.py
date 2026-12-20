import time


class Breaker:
    def __init__(self, db, clock=time.time):
        self.db = db
        self.clock = clock

    def state(self, name):
        row = self.db.execute(
            "SELECT fails, opened_at FROM breaker WHERE provider=?", (name,)
        ).fetchone()
        if not row or row[1] is None:
            return "closed"
        return "half_open" if self.clock() - row[1] >= 300 else "open"

    def available(self, name):
        return self.state(name) != "open"

    def claim(self, name):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            state = self.state(name)
            if state == "half_open":
                # Reserve the sole probe, with a lease in case the process dies.
                self.db.execute(
                    "UPDATE breaker SET opened_at=? WHERE provider=?", (int(self.clock()), name)
                )
            return state != "open"

    def finish(self, name, error=None):
        with self.db:
            if error is None or error in {
                "E_PRIVATE",
                "E_INPUT",
                "E_NOT_FOUND",
                "E_GEO",
                "E_UNSUPPORTED_MEDIA",
                "E_NO_AUDIO",
                "E_FORMAT",
            }:
                self.db.execute("DELETE FROM breaker WHERE provider=?", (name,))
            else:
                self.db.execute(
                    """INSERT INTO breaker VALUES(?,1,NULL)
                    ON CONFLICT(provider) DO UPDATE SET fails=fails+1,
                    opened_at=CASE WHEN fails>=2 THEN ? END""",
                    (name, int(self.clock())),
                )
