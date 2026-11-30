"""Personal consent schema. Invented benefit catalogs have been removed."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def business_date():
    return datetime.now(timezone(timedelta(hours=9))).date()


class BenefitValues(BaseModel):
    model_config = ConfigDict(extra="forbid")
    hire_date: date | None = None
    employment_type: Literal["regular", "fixed_term", "part_time"] | None = None
    children_ages: list[int] | None = Field(default=None, max_length=10)
    household_size: int | None = Field(default=None, ge=1, le=20)

    @field_validator("children_ages", mode="before")
    @classmethod
    def valid_ages(cls, values):
        if values is not None and (not isinstance(values, list) or any(type(age) is not int or not 0 <= age <= 30 for age in values)):
            raise ValueError("자녀 나이는 0~30세 정수로 입력하세요.")
        return values

    @field_validator("hire_date")
    @classmethod
    def valid_date(cls, value):
        if value and not date(1960, 1, 1) <= value <= business_date():
            raise ValueError("입사일을 확인하세요.")
        return value


class BenefitProfile(BenefitValues):
    employment_consent: bool = False
    family_consent: bool = False

    def consented(self) -> "BenefitProfile":
        data = self.model_dump()
        if not self.employment_consent:
            data.update(hire_date=None, employment_type=None)
        if not self.family_consent:
            data.update(children_ages=None, household_size=None)
        return BenefitProfile(**data)


# Legacy UI fixture catalogs are retired. Welfare reads canonical KEPCO sources.
DEMO_PROFILE = BenefitProfile()
CATALOG = []
