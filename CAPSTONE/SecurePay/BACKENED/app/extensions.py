from typing import TYPE_CHECKING, Any

from flask_cors import CORS
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    """Typed SQLAlchemy declarative base preserving runtime constructor behavior."""

    if TYPE_CHECKING:

        def __init__(self, **kwargs: Any) -> None: ...


db = SQLAlchemy(model_class=Base)
migrate = Migrate()
cors = CORS()
