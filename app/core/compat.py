from __future__ import annotations

from pydantic import BaseModel as PydanticBaseModel


if hasattr(PydanticBaseModel, "model_validate"):
    BaseModel = PydanticBaseModel
else:

    class BaseModel(PydanticBaseModel):
        @classmethod
        def model_validate(cls, obj):
            return cls.parse_obj(obj)

        def model_dump(self, *args, **kwargs):
            kwargs.pop("mode", None)
            return self.dict(*args, **kwargs)
