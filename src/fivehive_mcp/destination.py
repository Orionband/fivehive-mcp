"""Client-visible destination contract shared by article creation tools."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator
from mcp.server.mcpserver.exceptions import ToolError


class ImportDestination(BaseModel):
    model_config = ConfigDict(extra='forbid')
    subjectSlug: str = Field(description='Exact destinations[].id from list_destinations, for example porting', min_length=1)
    unitId: str = Field(description='Exact units[].id from list_destinations, for example localimports', min_length=1)
    mode: Literal['create', 'update'] = 'create'
    contentId: str | None = None
    baseRevisionId: str | None = None

    @field_validator('subjectSlug', 'unitId')
    @classmethod
    def nonempty_id(cls, value):
        if not value.strip():
            raise ValueError('Destination IDs must not be blank')
        return value


def destination_dict(value):
    try:
        return ImportDestination.model_validate(value).model_dump(exclude_none=True)
    except ValueError:
        raise ToolError('INVALID_DESTINATION: Use exact camelCase keys subjectSlug and unitId from list_destinations. Example: {"subjectSlug":"porting","unitId":"localimports","mode":"create"}. subjectId, subject_slug and unit_id are not accepted.') from None
