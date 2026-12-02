import uuid
from sqlalchemy import select, exists, and_, delete
from sqlalchemy.orm import selectinload

from src.models.training_exercises import (
    TrainingCompletedExerciseOrm
)
from src.repositories.base import BaseRepository


class TrainingCompletedExerciseRepository(BaseRepository):
    model = TrainingCompletedExerciseOrm

    async def get_one_or_none(self, **filter_by):
        query = select(self.model).filter_by(**filter_by).limit(1)
        result = await self.session.execute(query)
        return result.scalars().first()
