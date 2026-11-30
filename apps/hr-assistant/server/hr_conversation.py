"""Bounded, owner-isolated dialogue conditions kept only in this process.

Only original user questions are retained. Previous assistant answers are never
evidence, and no question/result is written to a file or log. A full conversation
requires an explicit reset instead of dropping older conditions.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math
import threading
import time
import unicodedata
from uuid import UUID, uuid4

from server import hr_evidence

TTL_SECONDS = 3600
MAX_TURNS = 6
MAX_CHARS = 2400
MAX_CONVERSATIONS = 256
MAX_QUESTION_CHARS = 500


class ConversationUnavailable(Exception):
    """A fixed user-safe message; never include an owner, ID, or question."""

    def __init__(self, code: str, reason: str, status_code: int = 404):
        super().__init__(reason)
        self.code = code
        self.reason = reason
        self.status_code = status_code
        self.status = status_code


def _unavailable():
    # Identical errors prevent distinguishing unknown, expired and other owners.
    return ConversationUnavailable("CONVERSATION_UNAVAILABLE", "대화를 확인할 수 없습니다. 새 대화를 시작해 주세요.")


@dataclass(repr=False)
class _Conversation:
    owner: str
    last_activity: float
    questions: list[str] = field(default_factory=list)
    total_chars: int = 0
    overflow_requires_reset: bool = False


class ConversationStore:
    def __init__(self, *, ttl_seconds=TTL_SECONDS, max_turns=MAX_TURNS,
                 max_chars=MAX_CHARS, capacity=MAX_CONVERSATIONS, clock=time.monotonic):
        if (isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, (int, float))
                or not math.isfinite(ttl_seconds) or ttl_seconds <= 0):
            raise ValueError("POSITIVE_CONVERSATION_TTL_REQUIRED")
        if any(type(value) is not int or value < 1 for value in (max_turns, max_chars, capacity)):
            raise ValueError("POSITIVE_CONVERSATION_LIMITS_REQUIRED")
        if not callable(clock):
            raise ValueError("CONVERSATION_CLOCK_REQUIRED")
        self.ttl_seconds = ttl_seconds
        self.max_turns = max_turns
        self.max_chars = max_chars
        self.capacity = capacity
        self._clock = clock
        self._conversations: dict[str, _Conversation] = {}
        self._lock = threading.RLock()

    @staticmethod
    def _validate_owner(owner):
        if not isinstance(owner, str) or not owner.strip() or len(owner) > 256:
            raise _unavailable()

    @staticmethod
    def _validate_id(conversation_id):
        if not isinstance(conversation_id, str) or len(conversation_id) != 36:
            raise _unavailable()
        try:
            if str(UUID(conversation_id)) != conversation_id:
                raise ValueError
        except ValueError:
            raise _unavailable() from None

    @staticmethod
    def _validate_question(question):
        if not isinstance(question, str) or not 2 <= len(question) <= MAX_QUESTION_CHARS or not question.strip():
            raise ConversationUnavailable("CONVERSATION_INPUT_INVALID", "질문은 2~500자로 입력해 주세요.", 409)
        if hr_evidence.PRIVATE.search(unicodedata.normalize("NFKC", question)):
            raise ConversationUnavailable("CONVERSATION_PRIVATE_INPUT", "개인정보나 인증 정보를 제외하고 다시 질문해 주세요.", 409)

    def _purge_expired(self, now):
        for identity in [key for key, value in self._conversations.items()
                         if now - value.last_activity >= self.ttl_seconds]:
            del self._conversations[identity]

    def _lookup(self, owner, conversation_id, now):
        self._validate_id(conversation_id)
        self._purge_expired(now)
        conversation = self._conversations.get(conversation_id)
        if conversation is None or conversation.owner != owner:
            raise _unavailable()
        return conversation

    def _context(self, conversation):
        return dict(history=[{"question": question} for question in conversation.questions],
            overflow_requires_reset=conversation.overflow_requires_reset,
            turn_count=len(conversation.questions), total_chars=conversation.total_chars,
            max_turns=self.max_turns, max_chars=self.max_chars,
            remaining_turns=max(0, self.max_turns - len(conversation.questions)),
            remaining_chars=max(0, self.max_chars - conversation.total_chars))

    def context(self, owner: str, conversation_id: str | None) -> tuple[str, dict]:
        """Return a detached question history; only None may allocate a new ID.

        Callers must check overflow_requires_reset and the incoming question's
        size against remaining_chars before asking a model. Reading a valid
        conversation refreshes its one-hour inactivity deadline.
        """
        self._validate_owner(owner)
        with self._lock:
            now = self._clock()
            if conversation_id is None:
                self._purge_expired(now)
                if len(self._conversations) >= self.capacity:
                    raise ConversationUnavailable("CONVERSATION_CAPACITY", "대화 저장 공간이 가득 찼습니다. 기존 대화를 초기화하거나 잠시 후 다시 시도해 주세요.", 409)
                identity = str(uuid4())
                while identity in self._conversations:
                    identity = str(uuid4())
                conversation = _Conversation(owner, now)
                self._conversations[identity] = conversation
            else:
                identity = conversation_id
                conversation = self._lookup(owner, identity, now)
            conversation.last_activity = now
            return identity, self._context(conversation)

    def append(self, owner: str, conversation_id: str, question: str, result) -> dict:
        """Append one validated user question. The assistant result is ignored.

        Overflow is sticky and never trims existing history. A rejected input
        changes neither stored questions nor their inactivity deadline.
        """
        self._validate_owner(owner)
        self._validate_question(question)
        with self._lock:
            now = self._clock()
            conversation = self._lookup(owner, conversation_id, now)
            if (conversation.overflow_requires_reset or len(conversation.questions) >= self.max_turns
                    or conversation.total_chars + len(question) > self.max_chars):
                conversation.overflow_requires_reset = True
                raise ConversationUnavailable("CONVERSATION_OVERFLOW", "앞선 조건을 빠뜨리지 않도록 새 대화를 시작해 주세요.", 409)
            conversation.questions.append(question)
            conversation.total_chars += len(question)
            conversation.last_activity = now
            conversation.overflow_requires_reset = (len(conversation.questions) >= self.max_turns
                or conversation.total_chars >= self.max_chars)
            return self._context(conversation)

    def delete(self, owner: str, conversation_id: str) -> None:
        """Explicitly forget only the authenticated owner's conversation."""
        self._validate_owner(owner)
        with self._lock:
            self._lookup(owner, conversation_id, self._clock())
            del self._conversations[conversation_id]

    def delete_owner(self, owner: str) -> int:
        """Forget every conversation on logout/expiry; repeated cleanup is safe."""
        self._validate_owner(owner)
        with self._lock:
            identities = [key for key, value in self._conversations.items() if value.owner == owner]
            for identity in identities:
                del self._conversations[identity]
            return len(identities)


STORE = ConversationStore()
