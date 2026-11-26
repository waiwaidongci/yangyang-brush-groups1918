from sqlalchemy import JSON, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.config.database import Base


class Handoff(Base):
    """正式交接单：批准通过时一次性生成的不可变快照。

    同一份台账同一时刻只有最新一份正式交接单生效；旧交接单保留原组号，
    仍可按原号下载，因此序号在每个台账内单调递增且唯一。
    """

    __tablename__ = 'handoffs'
    __table_args__ = (UniqueConstraint('dataset_id', 'sequence', name='uq_handoff_dataset_sequence'),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey('analysis_runs.id'), index=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey('datasets.id'), index=True)
    sequence: Mapped[int] = mapped_column()
    # 本交接单组号是基于哪一份旧交接单重配的；该台账的首份交接单为空。
    based_on_handoff_id: Mapped[int | None] = mapped_column(nullable=True)
    snapshot: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(String(32))
