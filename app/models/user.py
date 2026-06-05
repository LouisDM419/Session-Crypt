from sqlalchemy import Column, Integer, String
from app.core.database import Base

class User(Base):
    """
    User model representing a system user.
    Equivalent to Django's AbstractUser or custom User model.
    """
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(150), unique=True, nullable=False, index=True)
    email = Column(String(255), unique=True, nullable=False)

    def __repr__(self) -> str:
        return f"<User {self.username}>"




