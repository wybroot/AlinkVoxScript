from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter
from jinja2 import Environment, TemplateSyntaxError, nodes
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select

from app.api.auth import CurrentUser, Service
from app.api.configuration import Admin, save
from app.core.errors import AppError, ErrorCode
from app.models import SummaryTemplate

router = APIRouter(prefix="/api", tags=["templates"])


class Fields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=64, pattern=r"^[^\x00]+$")
    prompt: str = Field(min_length=1, max_length=64000, pattern=r"^[^\x00]+$")
    output_mode: Literal["md", "structured"] = "md"

    @field_validator("prompt")
    @classmethod
    def variables(cls, value: str) -> str:
        try:
            tree = Environment().parse(value)
        except (TemplateSyntaxError, RecursionError):
            raise ValueError("模板语法错误") from None
        for block in tree.body:
            if not isinstance(block, nodes.Output):
                raise ValueError("只能插入变量")
            for item in block.nodes:
                if not isinstance(item, nodes.TemplateData) and not (
                    isinstance(item, nodes.Name)
                    and item.name in {"title", "transcript", "language"}
                ):
                    raise ValueError("未知变量")
        return value


class Patch(Fields):
    name: str = Field(default="", min_length=1, max_length=64, pattern=r"^[^\x00]+$")
    prompt: str = Field(
        default="", min_length=1, max_length=64000, pattern=r"^[^\x00]+$"
    )


class Info(Fields):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    is_builtin: bool


@router.get("/summary-templates")
async def templates(user: CurrentUser, service: Service) -> list[Info]:
    items = await service.db.scalars(
        select(SummaryTemplate).order_by(
            SummaryTemplate.is_builtin.desc(), SummaryTemplate.id
        )
    )
    return [Info.model_validate(row) for row in items]


@router.get("/admin/summary-templates")
async def listing(user: Admin, service: Service) -> list[Info]:
    return await templates(user, service)


@router.post("/admin/summary-templates", status_code=201)
async def create(body: Fields, user: Admin, service: Service) -> Info:
    row = SummaryTemplate(
        id=uuid4(), **body.model_dump(), updated_by=user.id, is_builtin=False
    )
    service.db.add(row)
    await save(service, user, "template", "create", row.id)
    return Info.model_validate(row)


@router.patch("/admin/summary-templates/{tid}")
async def update(tid: UUID, body: Patch, user: Admin, service: Service) -> Info:
    row = await service.db.get(SummaryTemplate, tid, with_for_update=True)
    if not row:
        raise AppError(ErrorCode.NOT_FOUND, "模板不存在")
    for key, value in body.model_dump(exclude_unset=True).items():
        setattr(row, key, value)
    row.updated_by = user.id
    row.updated_at = datetime.now(UTC)
    await save(service, user, "template", "update", tid)
    return Info.model_validate(row)


@router.delete("/admin/summary-templates/{tid}", status_code=204)
async def remove(tid: UUID, user: Admin, service: Service) -> None:
    row = await service.db.get(SummaryTemplate, tid, with_for_update=True)
    if not row:
        raise AppError(ErrorCode.NOT_FOUND, "模板不存在")
    if row.is_builtin:
        raise AppError(ErrorCode.CONFIG_CONFLICT, "不能删除内置模板")
    await service.db.delete(row)
    await save(service, user, "template", "delete", tid)
