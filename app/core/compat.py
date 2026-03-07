from __future__ import annotations

from typing import Any

from pydantic import BaseModel as PydanticBaseModel


class BaseModel(PydanticBaseModel):
    @classmethod
    def model_validate(cls, obj: Any):
        return cls.parse_obj(obj)

    def model_dump(self, *args, **kwargs):
        kwargs.pop("mode", None)
        return self.dict(*args, **kwargs)
