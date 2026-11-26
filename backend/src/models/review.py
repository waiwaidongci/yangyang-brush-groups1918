from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from src.config.database import Base


class Review(Base):
    """同一次运行可经历多轮复核：负责人退回或系统在并发切换后退回复核。"""

    __tablename__ = 'reviews'

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(ForeignKey('analysis_runs.id'), index=True)
    # 系统退回复核时没有操作人，允许为空。
    reviewer_id: Mapped[int | None] = mapped_column(ForeignKey('accounts.id'), nullable=True)
    decision: Mapped[str] = mapped_column(String(16))
    note: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String(32))
