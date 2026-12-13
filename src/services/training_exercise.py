import uuid
from typing import List
import logging

from src.services.base import BaseService
from src.services.fixtures.training_exercise import TRAINING_EXERCISES
from src.schemas.training_exercise import (
    ExerciseShortResponse,
    ExerciseDetailResponse,
    ExerciseCompletionResponse,
)
from src.models.training_exercises import (
    TrainingExerciseOrm,
    TrainingQuestionOrm,
    TrainingVariantOrm,
    TrainingCompletedExerciseOrm
)

from src.services.gamification import GamificationService

logger = logging.getLogger(__name__)


class TrainingExerciseService(BaseService):

    async def seed_exercises(self):
        for ex_data in TRAINING_EXERCISES:

            ex_id = uuid.UUID(ex_data["id"])

            existing = await self.db.training_exercise.get_by_id(ex_id)

            if existing:
                # обновляем базовые поля
                existing.title = ex_data["title"]
                existing.description = ex_data["description"]
                existing.picture_link = ex_data["picture_link"]
                existing.time_to_read = ex_data["time_to_read"]

                # удаляем старые вопросы (cascade удалит варианты)
                await self.db.training_exercise.delete_questions(ex_id)

                exercise = existing
            else:
                exercise = TrainingExerciseOrm(
                    id=ex_id,
                    title=ex_data["title"],
                    description=ex_data["description"],
                    picture_link=ex_data["picture_link"],
                    time_to_read=ex_data["time_to_read"],
                )
                await self.db.training_exercise.add(exercise)

            await self.db.training_exercise.flush()

            # создаём вопросы
            for q in ex_data["questions"]:
                question = TrainingQuestionOrm(
                    text=q["text"],
                    formulation=q.get("formulation") or q["text"],
                    training_exercise_id=exercise.id,
                )
                await self.db.training_exercise.add(question)
                await self.db.training_exercise.flush()

                # варианты
                for v in q["variants"]:
                    variant = TrainingVariantOrm(
                        title=v["title"],
                        correct=v["correct"],
                        explanation=v["explanation"],
                        question_id=question.id,
                    )
                    await self.db.training_exercise.add(variant)

        await self.db.commit()

    async def get_all_exercises(self, user_id) -> List[ExerciseShortResponse]:
        exercises = await self.db.training_exercise.get_all()
        fixture_order = {
            uuid.UUID(exercise_data["id"]): index
            for index, exercise_data in enumerate(TRAINING_EXERCISES)
        }
        exercises.sort(
            key=lambda exercise: (
                fixture_order.get(exercise.id, len(fixture_order)),
                exercise.title.casefold(),
                str(exercise.id),
            )
        )

        result = []
        completed_ids = set()

        if user_id:
            completed_ids = await self.db.training_exercise.get_completed_map(user_id)

        for ex in exercises:
            result.append(
                ExerciseShortResponse(
                    id=ex.id,
                    title=ex.title,
                    picture_link=ex.picture_link,
                    is_completed=ex.id in completed_ids,
                )
            )
        return result

    async def get_exercise_by_id(self, exercise_id: uuid.UUID, user_id):
        exercise = await self.db.training_exercise.get_by_id(exercise_id)

        if not exercise:
            raise ValueError("Exercise not found")

        is_completed = False
        if user_id:
            is_completed = await self.db.training_exercise.is_completed(exercise_id, user_id)

        return ExerciseDetailResponse(
            id=exercise.id,
            title=exercise.title,
            picture_link=exercise.picture_link,
            description=exercise.description,
            time_to_read=exercise.time_to_read,
            is_completed=is_completed,
        )

    async def get_exercise_structure_by_id(self, exercise_id: uuid.UUID, user_id):
        exercise = await self.db.training_exercise.get_with_structure(exercise_id)

        if not exercise:
            raise ValueError("Exercise not found")

        fixture_exercise = next(
            (
                fixture
                for fixture in TRAINING_EXERCISES
                if uuid.UUID(fixture["id"]) == exercise_id
            ),
            None,
        )
        # The order is defined by the fixture so reads do not depend on the
        # optional DB column introduced by a later migration.
        fixture_question_order = {
            question["text"]: position
            for position, question in enumerate(
                fixture_exercise["questions"] if fixture_exercise else (),
                start=1,
            )
        }
        questions = sorted(
            exercise.questions,
            key=lambda question: (
                fixture_question_order.get(
                    question.text, len(fixture_question_order) + 1
                ),
                question.text.casefold(),
                str(question.id),
            ),
        )

        return {
            "id": exercise.id,
            "title": exercise.title,
            "description": exercise.description,
            "picture_link": exercise.picture_link,
            "time_to_read": exercise.time_to_read,
            "questions": [
                {
                    "id": question.id,
                    "text": question.text,
                    "formulation": question.formulation,
                    "training_exercise_id": question.training_exercise_id,
                    "position": position,
                    "variants": [
                        {
                            "id": variant.id,
                            "title": variant.title,
                            "correct": variant.correct,
                            "explanation": variant.explanation,
                            "question_id": variant.question_id,
                        }
                        for variant in question.variants
                    ],
                }
                for position, question in enumerate(questions, start=1)
            ],
        }

    async def is_exercise_completed_by_id(self, exercise_id: uuid.UUID, user_id):
        if not user_id:
            return {"is_completed": False}

        is_completed = await self.db.training_exercise.is_completed(exercise_id, user_id)

        return {"is_completed": is_completed}

    async def complete_exercise(
        self, exercise_id: uuid.UUID, user_id: uuid.UUID
    ) -> ExerciseCompletionResponse:
        exercise = await self.db.training_exercise.get_by_id(exercise_id)
        if not exercise:
            raise ValueError("Training exercise not found")

        existing = await self.db.training_completed_exercise.get_one_or_none(
            training_exercise_id=exercise_id,
            user_id=user_id
        )

        if existing:
            return ExerciseCompletionResponse(
                status="ok",
                id=existing.id,
                score=0,
                picture_link=exercise.picture_link,
                view="blue",
                success_message=(
                    f"Вы уже прошли обучающее упражнение «{exercise.title}». "
                    "Спасибо, что возвращаетесь к обучению!"
                ),
            )

        completed = TrainingCompletedExerciseOrm(
            training_exercise_id=exercise_id,
            user_id=user_id,
        )
        try:
            gamification_service = GamificationService(self.db)
            new_score = await gamification_service.add_points_for_activity(user_id, "training_exercise_completed")
            logger.info(
                f"Добавлены баллы за прохождение обучающего упражнения для пользователя {user_id}. Новый счет: {new_score}")
        except Exception as gamification_error:

            logger.error(
                f"Ошибка при добавлении баллов за обучающее упражнение: {gamification_error}")

        await self.db.training_exercise.add(completed)
        await self.db.commit()
        return ExerciseCompletionResponse(
            status="ok",
            id=completed.id,
            score=GamificationService.POINTS_PER_ACTIVITY,
            picture_link=exercise.picture_link,
            view="blue",
            success_message=(
                f"Молодец! Вы успешно прошли обучающее упражнение "
                f"«{exercise.title}». Спасибо за старание!"
            ),
        )
