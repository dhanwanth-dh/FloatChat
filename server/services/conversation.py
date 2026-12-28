"""Remembers each session's last question for follow-ups. Bounded, in memory, no text stored."""
import threading
from collections import OrderedDict

MAX_SESSIONS = 2000


class ConversationManager:
    def __init__(self):
        self._queries, self._lock = OrderedDict(), threading.Lock()

    def last_query(self, session_id):
        with self._lock:
            return self._queries.get(session_id)

    def set_query(self, session_id, query):
        with self._lock:
            self._queries[session_id] = query
            self._queries.move_to_end(session_id)
            while len(self._queries) > MAX_SESSIONS:
                self._queries.popitem(last=False)


conversation_manager = ConversationManager()
