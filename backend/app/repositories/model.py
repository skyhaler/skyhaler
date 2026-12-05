from typing import Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.model_info import Coverage
from app.models import ModelRun, Period, RiskCell


class ModelRepository:
    """Data access for ``model_runs`` and what each model version covers."""

    def __init__(self, db: Session):
        self.db = db

    def get_model_run(self, version: Optional[str] = None) -> Optional[ModelRun]:
        """The run for ``version``, or the most recent one when ``version`` is None."""
        if version is not None:
            return self.db.get(ModelRun, version)
        stmt = select(ModelRun).order_by(ModelRun.created_at.desc(), ModelRun.version.desc())
        return self.db.execute(stmt.limit(1)).scalars().first()

    def get_coverage(self, version: str) -> Coverage:
        """Periods, date range and number of risk cells loaded for ``version``.

        One aggregate over ``risk_cells`` (indexed on ``model_version``), joined to the
        periods it uses.
        """
        stmt = (
            select(
                func.count(func.distinct(RiskCell.period_id)),
                func.min(Period.start_date),
                func.max(Period.end_date),
                func.count(RiskCell.id),
            )
            .select_from(RiskCell)
            .join(Period, Period.id == RiskCell.period_id)
            .where(RiskCell.model_version == version)
        )
        periods, start_date, end_date, cells = self.db.execute(stmt).one()
        return Coverage(
            periods=int(periods or 0),
            start_date=start_date,
            end_date=end_date,
            risk_cells=int(cells or 0),
        )
