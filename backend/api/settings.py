"""Installation folders and lab settings for administrators."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.api.dependencies import require_local_access
from backend.lab_settings import LAB_SETTINGS, SettingsUnavailable, lab_settings, pyhsl_install_folder
from backend.services.auth import get_current_user
from backend.services.pyhsl_client import pyhsl_data_directory


def require_admin(user=Depends(get_current_user)):
    if user.get("role") != "admin":
        raise HTTPException(403, "Admin access required")


router = APIRouter(prefix="/api/settings", tags=["settings"], dependencies=[Depends(require_admin)])
local_write = [Depends(require_local_access)]


class PyHslLocationUpdate(BaseModel):
    install_folder: str = Field(max_length=4096)


class LabSettingUpdate(BaseModel):
    value: str = Field(max_length=4096)


def _pyhsl_location(install):
    current = install / "current.json"
    try:
        data, error = str(pyhsl_data_directory(install)), None
    except (OSError, ValueError, RecursionError):
        data, error = None, "Could not read the PyHSL data folder from current.json"
    return dict(install_folder=str(install), current_file=str(current), data_folder=data, error=error)


@router.get("/pyhsl")
def get_pyhsl():
    try:
        return _pyhsl_location(pyhsl_install_folder())
    except SettingsUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc


@router.put("/pyhsl", dependencies=local_write)
def put_pyhsl(body: PyHslLocationUpdate):
    try:
        return _pyhsl_location(pyhsl_install_folder(body.install_folder))
    except SettingsUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/lab")
def get_lab():
    try:
        return lab_settings()
    except SettingsUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc


@router.put("/lab/{key}", dependencies=local_write)
def put_lab(key: str, body: LabSettingUpdate):
    if key not in LAB_SETTINGS:
        raise HTTPException(404, "Lab setting not found")
    try:
        return lab_settings(key, body.value)
    except SettingsUnavailable as exc:
        raise HTTPException(503, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
