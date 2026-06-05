import datetime
from sqlalchemy import (
    Column,
    Integer,
    String,
    Boolean,
    Text,
    DateTime,
    ForeignKey,
    CheckConstraint,
    UniqueConstraint,
    event
)
from sqlalchemy.orm import relationship
from app.core.database import Base

class ChatSession(Base):
    """
    Represents a unique chat room/conversation between two users.
    Equivalent to Django's DialogsModel.
    """
    __tablename__ = "chat_sessions"

    id = Column(Integer, primary_key=True, autoincrement=True, index=True)
    
    # We enforce user1_id < user2_id via a check constraint to prevent
    # duplicate sessions (e.g. user 1 & 2 vs user 2 & 1) and race conditions.
    user1_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    user2_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    
    deleted_by_user1 = Column(Boolean, default=False, nullable=False)
    deleted_by_user2 = Column(Boolean, default=False, nullable=False)
    
    # Context choices: DIRECT, SUPPORT, SYSTEM
    context_type = Column(String(20), default="DIRECT", nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    
    # The envelope-encrypted session key (KEK layer)
    chat_key = Column(Text, nullable=True)
    
    created_at = Column(DateTime(timezone=True), default=datetime.datetime.utcnow, nullable=False)
    updated_at = Column(
        DateTime(timezone=True), 
        default=datetime.datetime.utcnow, 
        onupdate=datetime.datetime.utcnow, 
        nullable=False
    )

    # Relationships
    user1 = relationship("User", foreign_keys=[user1_id])
    user2 = relationship("User", foreign_keys=[user2_id])
    messages = relationship("EncryptedMessage", back_populates="session", cascade="all, delete-orphan")

    __table_args__ = (
        CheckConstraint("user1_id < user2_id", name="check_user_order"),
        UniqueConstraint("user1_id", "user2_id", name="unique_user_pair"),
    )

    def __repr__(self) -> str:
        return f"<ChatSession {self.id}: {self.user1_id} <-> {self.user2_id}>"


class EncryptedMessage(Base):
    """
    Represents an encrypted message sent within a ChatSession.
    Equivalent to Django's MessageModel.
    """
    __tablename__ = "messages"

    id = Column(Integer, primary_key=True, autoincrement=True, index=True)
    sender_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    recipient_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    session_id = Column(Integer, ForeignKey("chat_sessions.id", ondelete="CASCADE"), nullable=False)
    
    # Text stored as ciphertext in database
    text_encrypted = Column("text", Text, nullable=False)
    
    read = Column(Boolean, default=False, nullable=False)
    visible_to_sender = Column(Boolean, default=True, nullable=False)
    visible_to_recipient = Column(Boolean, default=True, nullable=False)
    
    created_at = Column(DateTime(timezone=True), default=datetime.datetime.utcnow, nullable=False)
    updated_at = Column(
        DateTime(timezone=True), 
        default=datetime.datetime.utcnow, 
        onupdate=datetime.datetime.utcnow, 
        nullable=False
    )

    # Relationships
    session = relationship("ChatSession", back_populates="messages")
    sender = relationship("User", foreign_keys=[sender_id])
    recipient = relationship("User", foreign_keys=[recipient_id])

    def __init__(self, **kwargs):
        # Intercept plaintext 'text' parameter and store it in an instance attribute
        self._text = kwargs.pop("text", None)
        super().__init__(**kwargs)

    @property
    def text(self) -> str:
        """
        Transparent getter. If we have a cached plaintext value, return it.
        Otherwise, decrypt 'text_encrypted' using the decrypted ChatSession key.
        """
        if hasattr(self, "_text") and self._text is not None:
            return self._text
        
        if self.text_encrypted:
            try:
                from app.core.security import decrypt_message, dual_envelope_decrypt
                
                # Fetch parent session's encrypted chat key
                # This could trigger a lazy load of self.session if not eagerly loaded.
                encrypted_chat_key = self.session.chat_key
                
                if encrypted_chat_key:
                    # Decrypt the session key using KEK, then decrypt the message using DEK
                    session_key = dual_envelope_decrypt(encrypted_chat_key)
                    self._text = decrypt_message(self.text_encrypted, session_key)
                else:
                    # Legacy fallback: decrypt with system master key directly
                    from app.core.security import dual_envelope_decrypt
                    self._text = dual_envelope_decrypt(self.text_encrypted)
                
                return self._text
            except Exception:
                return "[DECRYPTION ERROR]"
        return ""

    @text.setter
    def text(self, value: str) -> None:
        """
        Transparent setter. Updates the cached plaintext.
        The actual encryption and DB column binding happen during session flush (before_insert/before_update).
        """
        self._text = value




@event.listens_for(EncryptedMessage, "before_insert")
@event.listens_for(EncryptedMessage, "before_update")
def encrypt_message_text_listener(mapper, connection, target: EncryptedMessage) -> None:
    """
    SQLAlchemy event listener triggered before inserting or updating a message.
    Automatically encrypts plaintext and binds it to the database column.
    """
    if hasattr(target, "_text") and target._text is not None:
        from app.core.security import encrypt_message, dual_envelope_decrypt, dual_envelope_encrypt
        
        # Determine the encrypted session key
        session = target.session
        if session is None and target.session_id is not None:
            # Query the database session key using the raw DB connection if relationship is not loaded
            from sqlalchemy import text
            stmt = text("SELECT chat_key FROM chat_sessions WHERE id = :id")
            result = connection.execute(stmt, {"id": target.session_id}).fetchone()
            encrypted_chat_key = result[0] if result else None
        else:
            encrypted_chat_key = session.chat_key if session else None
            
        if encrypted_chat_key:
            # Encrypt message with DEK
            session_key = dual_envelope_decrypt(encrypted_chat_key)
            target.text_encrypted = encrypt_message(target._text, session_key)
        else:
            # Legacy fallback: encrypt directly with KEK
            target.text_encrypted = dual_envelope_encrypt(target._text)





