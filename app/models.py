from datetime import datetime
from typing import Optional
from sqlmodel import SQLModel, Field

class Link(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    code: str = Field(index=True, unique=True, min_length=4, max_length=32)
    target: str
    clicks: int = 0
    created_at: datetime = Field(default_factory=datetime.utcnow)
    last_access_at: Optional[datetime] = None
