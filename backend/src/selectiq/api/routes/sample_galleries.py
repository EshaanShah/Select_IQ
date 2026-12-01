import logging
from contextlib import ExitStack
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from selectiq.api.dependencies import get_settings
from selectiq.api.routes.projects import (
    ProjectStatus,
    limit_new_project,
    project_service,
    project_status,
)
from selectiq.application.project_service import PhotoUpload, ProjectService
from selectiq.infrastructure.sample_catalog import SampleGallery, load_samples

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/sample-galleries", tags=["sample galleries"])
Service = Annotated[ProjectService, Depends(project_service)]


class SampleMetadata(BaseModel):
    id: str
    name: str
    photoCount: int
    brief: str
    target: int


def available_samples(service: Service) -> list[SampleGallery]:
    return load_samples(
        get_settings().sample_gallery_root, service.min_gallery_size, service.max_gallery_size
    )


Samples = Annotated[list[SampleGallery], Depends(available_samples)]


@router.get("", response_model=list[SampleMetadata])
def list_sample_galleries(samples: Samples) -> list[SampleMetadata]:
    return [SampleMetadata.model_validate(gallery.entry, from_attributes=True) for gallery in samples]


@router.post("/{sample_id}/projects", response_model=ProjectStatus, status_code=201)
def create_sample_project(sample_id: str, samples: Samples, service: Service) -> ProjectStatus:
    gallery = next((item for item in samples if item.entry.id == sample_id), None)
    if gallery is None:
        raise HTTPException(status_code=404, detail="This sample gallery is unavailable.")

    limit_new_project()
    project = service.create_project()
    try:
        # Keep the number of open source files bounded even for a full-size sample.
        batch_size = 16
        accepted_count = 0
        for offset in range(0, len(gallery.files), batch_size):
            with ExitStack() as opened:
                batch = [
                    PhotoUpload(path.name, opened.enter_context(path.open("rb")))
                    for path in gallery.files[offset : offset + batch_size]
                ]
                result = service.import_photos(project.id, batch)
                if result.rejected:
                    raise ValueError("One or more sample JPEGs could not be imported.")
                accepted_count = result.accepted_count
        if accepted_count != gallery.entry.photoCount:
            raise ValueError("Sample import did not reach its configured photo count.")
        service.save_sample_brief(project.id, gallery.entry.brief, gallery.entry.target)
        return project_status(project.id, service)
    except Exception as error:
        logger.exception("Could not import sample gallery %s.", sample_id)
        service.delete_project(project.id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The sample gallery could not be imported. Please try again.",
        ) from error
