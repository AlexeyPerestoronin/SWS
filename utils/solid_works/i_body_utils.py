import re

from enum import Enum
from typing import TypeAlias, List, Tuple, Protocol, Optional
from pyswx.api.sldworks.interfaces import IBody2

import utils

__all__ = [
    'is_two_body_equal',
    'get_equal_bodies_groups',
    'BodyNameValidationApproach',
    'ValidBodyName',
    'BodyNameValidator',
    'SwInsertedPartBodyNameValidator',
    'SwAutoBodyNameValidator',
    'UserBodyNameValidator',
    'validate_and_parse_body_name',
]


from typing import Any  # Замените на IMathTransform, если у вас импортированы типы


def _is_rigid_rotation(transform: Any) -> bool:
    """
    Проверяет, является ли преобразование чистым поворотом/переносом (без зеркалирования).
    Вычисляет детерминант подматрицы вращения 3x3:
      +1 -> чистый поворот (правая тройка векторов сохраняется)
      -1 -> присутствует зеркальное отражение (инверсия осей)
    """

    # В зависимости от Python-враппера SolidWorks API свойство может называться
    # array_data (snake_case) или ArrayData (стандартный COM/pywin32).
    # Также в некоторых обертках это метод, а не свойство.
    raw_data = getattr(transform, "array_data", None) or getattr(
        transform, "ArrayData", None
    )
    m = raw_data() if callable(raw_data) else raw_data

    # Матрица трансформации SolidWorks всегда содержит 16 элементов:
    # индексы 0..8   — матрица поворота/отражения 3x3
    # индексы 9..11  — вектор переноса (X, Y, Z)
    # индекс  12     — коэффициент масштабирования
    # индексы 13..15 — служебные элементы (обычно 0, 0, 0)
    if not m or len(m) < 9:
        return False

    # Раскладываем первые 9 элементов по строкам матрицы 3x3 для наглядности:
    # | m[0]  m[1]  m[2] |  <- ось X
    # | m[3]  m[4]  m[5] |  <- ось Y
    # | m[6]  m[7]  m[8] |  <- ось Z
    det = (
        m[0] * (m[4] * m[8] - m[5] * m[7])
        - m[1] * (m[3] * m[8] - m[5] * m[6])
        + m[2] * (m[3] * m[7] - m[4] * m[6])
    )

    # Для ортогональной матрицы без масштабирования детерминант равен строго +1 или -1.
    # Используем порог > 0 (или > 0.5), чтобы избежать ошибок округления float.
    return det > 0.5


def is_two_body_equal(body1: IBody2, body2: IBody2) -> bool:
    """
    Checking two bodies if they are equal (fully geometrical coincidence without mirroring).
    """
    result, transform = body1.get_coincidence_transform_2(body2)

    # Если геометрического совпадения нет вообще, сразу возвращаем False,
    # не тратя время на проверку матрицы
    if not result:
        return False

    if result and transform:
        return _is_rigid_rotation(transform)

    return True


def get_equal_bodies_groups(bodies: List[IBody2]) -> List[List[IBody2]]:
    """
    Groups a list of SolidWorks solid bodies (IBody2) into unique sets based on geometric coincidence.

    Args:
        bodies (List[IBody2]): list of SW bodies for selection of unique

    Returns:
        List[List[IBody2]]: List of lists of same bodies
    """
    unique_bodies = []
    while len(bodies) != 0:
        remain_bodies = []
        body1 = bodies[0]
        unique_bodies.append([body1])
        for body2 in bodies[1:]:
            if is_two_body_equal(body1, body2):
                unique_bodies[-1].append(body2)
            else:
                remain_bodies.append(body2)
        bodies = remain_bodies
    return unique_bodies


class BodyNameValidationApproach(str, Enum):
    SW_INSERTED_PART = 'SolidWorks inserted part body-name'
    SW_AUTO_NAME = 'SolidWorks auto body-name'
    USER_NAME = "user's defined body-name"


class ValidBodyName:
    MainName: TypeAlias = str
    Suffixes: TypeAlias = List[str]
    IndexOpt: TypeAlias = Optional[int]

    def __init__(self, main_name: MainName, suffixes: Suffixes, approach: BodyNameValidationApproach):
        self.__main_name = main_name
        self.__suffixes = suffixes
        self.__approach = approach

    def __str__(self) -> str:
        return f"{self.main_name} {' '.join(self.__suffixes)}"

    @property
    def approach(self) -> BodyNameValidationApproach:
        return self.__approach

    @property
    def main_name(self) -> MainName:
        return self.__main_name

    @property
    def suffixes(self) -> Suffixes:
        return self.__suffixes

    @property
    def index(self) -> IndexOpt:
        index = None
        for suffix in self.__suffixes:
            try:
                number = float(suffix)
            except ValueError:
                continue
            if number.is_integer():
                if not index:
                    index = int(number)
                else:
                    raise Exception(f"more then one suffixes are satisfying of index for body '{self.__main_name} {' '.join(self.__suffixes)}'")
        return index

    @property
    def has_new(self) -> bool:
        return 'new' in self.__suffixes


class BodyNameValidator(Protocol):
    """Body name validator protocol"""

    @property
    def name(self) -> str:
        ...

    def __call__(self, body: IBody2) -> Optional[ValidBodyName]:
        ...


class SwInsertedPartBodyNameValidator(BodyNameValidator):
    """Validator for bodies created by Insert Part (auto-named as <part>-<body>)"""

    @property
    def name(self) -> str:
        return str(BodyNameValidationApproach.SW_INSERTED_PART)

    def __call__(self, body: IBody2) -> Optional[ValidBodyName]:
        body_name = body.name
        body_name_pattern = r'(?P<main_name><.+?>-<.+?>)(?:\s(?P<index>\d+))?'
        match = re.fullmatch(body_name_pattern, body_name)
        if match:
            main_name = match.group('main_name')
            index = match.group('index')
            return ValidBodyName(main_name, [index] if index else [], BodyNameValidationApproach.SW_INSERTED_PART)
        return None


class SwAutoBodyNameValidator(BodyNameValidator):
    """Validator for unchanged SolidWorks auto-generated body names"""

    @property
    def name(self) -> str:
        return str(BodyNameValidationApproach.SW_AUTO_NAME)

    def __call__(self, body: IBody2) -> Optional[ValidBodyName]:
        body_name = body.name
        # CirPattern, Boss-Extrude, Cut-Extrude, Move/Copy1, etc.
        body_name_pattern = r'(Extrude|Revolve|Pattern|Move|Copy|Fillet|Mirror)'
        if re.search(body_name_pattern, body_name):
            return ValidBodyName(body_name, [], BodyNameValidationApproach.SW_AUTO_NAME)
        return None


class UserBodyNameValidator(BodyNameValidator):
    """User-own body name validator"""

    @property
    def name(self) -> str:
        return str(BodyNameValidationApproach.USER_NAME)

    def __call__(self, body: IBody2) -> Optional[ValidBodyName]:

        def check_main_name(main_name: str) -> Optional[str]:
            main_name_pattern = r'\w+(-\w)*'
            if not bool(re.match(main_name_pattern, main_name)):
                return None
            return main_name

        def check_name_suffixes(body_suffixes: List[str]) -> List[str]:
            available_suffixes = ['R', 'П', 'L', 'Л', 'U', 'В', 'D', 'Н', 'F', 'B', r'\d+', 'new']
            validated_suffixes = []
            for body_suffix in body_suffixes:
                if any([bool(re.match(available_suffix, body_suffix)) for available_suffix in available_suffixes]):
                    validated_suffixes.append(body_suffix)
                else:
                    raise Exception(f"unexpected body suffix: {body_suffix}")
            return validated_suffixes

        body_name = body.name
        if ' ' in body_name:
            parts = body_name.split(' ')
            main_name = check_main_name(parts[0])
            if main_name is None:
                return None
            return ValidBodyName(main_name, check_name_suffixes(parts[1:]), BodyNameValidationApproach.USER_NAME)
        else:
            main_name = check_main_name(body_name)
            if main_name is None:
                return None
            return ValidBodyName(main_name, [], BodyNameValidationApproach.USER_NAME)


def validate_and_parse_body_name(body: IBody2,
                                 *,
                                 validators: List[BodyNameValidator] = [
                                     SwInsertedPartBodyNameValidator(),
                                     SwAutoBodyNameValidator(),
                                     UserBodyNameValidator(),
                                 ]) -> ValidBodyName:
    """Validate and parse name of the SW-IBody2."""

    for validator in validators:
        valid_body_name_opt = validator(body)
        if valid_body_name_opt:
            return valid_body_name_opt
    raise Exception(f"body name '{body.name}' does not validate any of validators: {[validator.name for validator in validators]}")
