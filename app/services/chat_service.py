from typing import Tuple, List, Optional
from sqlalchemy import select, or_, and_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from fastapi import HTTPException, status
from app.models.chat import ChatSession, EncryptedMessage
from app.core.security import generate_session_key, dual_envelope_encrypt

class ChatService:
    """
    Business service layer managing chat sessions and messages.
    Equivalent to Django's managers/services layer.
    """
    
    @staticmethod
    async def get_or_create_session(
        db: AsyncSession, 
        user1_id: int, 
        user2_id: int, 
        context_type: str = "DIRECT"
    ) -> Tuple[ChatSession, bool]:
        """
        Retrieves an existing chat session or creates a new one with a 
        unique envelope-encrypted key.
        Enforces user1_id < user2_id to prevent duplicates and race conditions.
        """
        # Enforce ordering constraint
        u1, u2 = min(user1_id, user2_id), max(user1_id, user2_id)
        
        # Check for existing session
        stmt = select(ChatSession).where(
            and_(ChatSession.user1_id == u1, ChatSession.user2_id == u2)
        )
        result = await db.execute(stmt)
        session = result.scalars().first()
        
        if session:
            return session, False
            
        # Create a new session with dynamic envelope encryption key
        raw_session_key = generate_session_key()
        encrypted_session_key = dual_envelope_encrypt(raw_session_key)
        
        new_session = ChatSession(
            user1_id=u1,
            user2_id=u2,
            context_type=context_type,
            chat_key=encrypted_session_key,
            is_active=True
        )
        db.add(new_session)
        await db.commit()
        await db.refresh(new_session)
        return new_session, True

    @staticmethod
    async def send_message(
        db: AsyncSession, 
        session_id: int, 
        sender_id: int, 
        text: str
    ) -> EncryptedMessage:
        """
        Sends an encrypted message within a chat session.
        Validates participant permissions and session status.
        """
        # Fetch the session
        stmt = select(ChatSession).where(ChatSession.id == session_id)
        result = await db.execute(stmt)
        session = result.scalars().first()
        
        if not session:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, 
                detail="Chat session not found."
            )
            
        if not session.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, 
                detail="This chat session is closed."
            )
            
        if sender_id not in (session.user1_id, session.user2_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, 
                detail="Sender is not a participant in this session."
            )
            
        recipient_id = session.user2_id if sender_id == session.user1_id else session.user1_id
        
        # Instantiate message (transparent encryption happens on flush via event listeners)
        message = EncryptedMessage(
            session_id=session.id,
            sender_id=sender_id,
            recipient_id=recipient_id,
            text=text,
            read=False
        )
        db.add(message)
        await db.commit()
        await db.refresh(message)
        return message

    @staticmethod
    async def get_messages(
        db: AsyncSession, 
        session_id: int, 
        user_id: int
    ) -> List[EncryptedMessage]:
        """
        Retrieves and decrypts messages for a session, filtering based on soft-delete visibility.
        Eagerly loads the ChatSession relation to prevent N+1 query execution during decryption.
        """
        # Validate that the session exists and the user is a participant
        stmt_session = select(ChatSession).where(ChatSession.id == session_id)
        result_session = await db.execute(stmt_session)
        session = result_session.scalars().first()
        
        if not session:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, 
                detail="Chat session not found."
            )
            
        if user_id not in (session.user1_id, session.user2_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, 
                detail="Access denied."
            )

        # Query messages with eager loading of session to prevent lazy-load hits in the getter
        stmt_messages = (
            select(EncryptedMessage)
            .where(EncryptedMessage.session_id == session_id)
            .options(selectinload(EncryptedMessage.session))
            .order_by(EncryptedMessage.created_at.asc())
        )
        result_messages = await db.execute(stmt_messages)
        messages = result_messages.scalars().all()
        
        filtered_messages = []
        for msg in messages:
            # Apply soft delete visibility checks
            if msg.sender_id == user_id and not msg.visible_to_sender:
                continue
            if msg.recipient_id == user_id and not msg.visible_to_recipient:
                continue
            filtered_messages.append(msg)
            
        return filtered_messages

    @staticmethod
    async def soft_delete_message(
        db: AsyncSession, 
        message_id: int, 
        user_id: int
    ) -> bool:
        """
        Hides a message for a specific user (soft delete).
        """
        stmt = select(EncryptedMessage).where(EncryptedMessage.id == message_id)
        result = await db.execute(stmt)
        message = result.scalars().first()
        
        if not message:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, 
                detail="Message not found."
            )
            
        if user_id not in (message.sender_id, message.recipient_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, 
                detail="Access denied."
            )
            
        # Hide based on role
        if message.sender_id == user_id:
            message.visible_to_sender = False
        if message.recipient_id == user_id:
            message.visible_to_recipient = False
            
        await db.commit()
        return True

    @staticmethod
    async def close_session(db: AsyncSession, session_id: int) -> bool:
        """
        Closes a session. No new messages can be sent.
        """
        stmt = select(ChatSession).where(ChatSession.id == session_id)
        result = await db.execute(stmt)
        session = result.scalars().first()
        
        if not session:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, 
                detail="Chat session not found."
            )
            
        session.is_active = False
        await db.commit()
        return True


# ==============================================================================
# DJANGO COMPARISON & DEEP-DIVE WORLD-CLASS QUERY OPTIMIZATION
# ==============================================================================
#
# 1. EAGER LOADING STRATEGIES: SELECTINLOAD VS. JOINEDLOAD VS. SUBQUERYLOAD
#
# In async ORMs, accessing a relationship that is not yet loaded (e.g. accessing `message.session` 
# when it was queried lazily) raises a database error. To prevent this, we must eagerly load 
# relationships. SQLAlchemy provides three primary eager loading strategies:
#
# - joinedload() (SQL JOIN):
#   * How it works: Emits a single SQL query using a `LEFT OUTER JOIN` to fetch the parent and 
#     child data together.
#   * Best for: Many-to-One (e.g. loading a message's sender User) or One-to-One relationships.
#   * The Danger: Using it on One-to-Many collections (e.g. loading a session's 10,000 messages) 
#     creates a cartesian product. If a session has 10,000 messages, the SQL result will return 
#     10,000 rows where the session's metadata (columns like title, created_at, key) is duplicated 
#     10,000 times. This wastes network bandwidth and consumes significant CPU/memory to parse.
#
# - selectinload() (SQL IN):
#   * How it works: Emits two separate queries. The first query fetches the parent records. The 
#     second query fetches the children using an `IN` clause populated with the parent IDs:
#     `SELECT ... FROM messages WHERE session_id IN (1, 2, 3, ...)`.
#   * Best for: One-to-Many collections (e.g. loading messages for a list of chat sessions).
#   * Advantages: Avoids the cartesian product entirely. The session metadata is only sent once 
#     in query 1, and the messages are sent once in query 2. This is the cleanest collection loading 
#     strategy for modern APIs.
#
# - subqueryload() (SQL SUBQUERY):
#   * How it works: Emits two queries. The second query joins the child table with the parent 
#     table using the original parent query as a subquery.
#   * Best for: Legacy database compatibility, but generally slower than `selectinload` because 
#     the database engine has to evaluate the complex parent query twice.
#
# - Django Equivalent: 
#   * Django REST Framework developers use `select_related()` (which translates to `joinedload`) 
#     and `prefetch_related()` (which translates to `selectinload`).
#
# ------------------------------------------------------------------------------
# 2. TRANSACTION COMMIT OVERHEAD & WRITE-AHEAD LOG (WAL) FLUSHES
#
# - Why db.commit() inside a loop destroys throughput:
#   * If you need to save 1,000 messages, executing `await db.commit()` inside a `for` loop will 
#     cause your database writes to run at a crawl.
#   * The reason: Every time a transaction is committed, PostgreSQL must write the changes to 
#     the physical disk's Write-Ahead Log (WAL) and execute a synchronous write flush (fsync) 
#     to guarantee durability (guaranteeing the data won't be lost if the server loses power). 
#     This disk write flush introduces 5ms to 20ms of hardware latency per commit.
#
# - The Solution (Unit of Work Batching):
#   * Instead of committing on every iteration, add all 1,000 objects to the session using `db.add_all()` 
#     and execute `await db.commit()` **once** at the very end of the batch.
#   * Under the hood, SQLAlchemy flushes all changes together, and PostgreSQL writes all 1,000 records 
#     to the WAL in a single sequential disk write. This increases write throughput by up to 100x.
#
# ------------------------------------------------------------------------------
# 3. PESSIMISTIC LOCKING (SELECT FOR UPDATE) & ISOLATION LEVELS
#
# - Race Conditions in Session Creation:
#   * When `get_or_create_session` is executed under high load, two requests checking for the same 
#     user pair might both see "not found" at the same time and attempt to insert the session, 
#     triggering a database duplicate error.
#   * To prevent this in high-traffic applications, we can use a pessimistic lock:
#     `stmt = select(ChatSession).where(...).with_for_update()`
#   * This appends `FOR UPDATE` to the SQL query. It blocks other transactions from reading or 
#     modifying those matching rows until your active transaction commits or rolls back, ensuring 
#     perfect serialization of operations.
#

