"""Account access actions and the four admin-managed Cloudflare settings."""
import asyncio
import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field, StringConstraints

from backend.api.dependencies import ConnectionContext, require_local_access
from backend.api.response_formatter import ResponseFormatter
from backend.services.auth import get_current_user, get_current_admin_for_account_change, get_current_admin_user, get_auth_service
from backend.services.access_accounts import get_access_accounts

router = APIRouter(prefix='/api', tags=['access'])
logger = logging.getLogger(__name__)
workstation_admin = [Depends(require_local_access)]
PendingIdentityId = Annotated[int, Path(gt=0, le=2**63 - 1)]


class AccessSettingsUpdate(BaseModel):
    team_domain: str | None = Field(default=None, max_length=256)
    application_audience: str | None = Field(default=None, max_length=256)
    worker_address: str | None = Field(default=None, max_length=2048)
    worker_key: str | None = Field(default=None, max_length=4096)


class LabPassword(BaseModel):
    new_password: str = Field(min_length=8, max_length=256)


class LinkPendingIdentity(BaseModel):
    user_id: int = Field(gt=0, le=2**63 - 1)


class CreatePendingAccount(BaseModel):
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=100)]
    role: Literal['user', 'admin']


@router.get('/admin/access-pending-identities', dependencies=workstation_admin)
def list_pending_identities(user=Depends(get_current_admin_user)):
    return ResponseFormatter.success(data=get_access_accounts().pending_identities())


@router.post('/admin/access-pending-identities/{pending_id}/link', dependencies=workstation_admin)
def link_pending_identity(pending_id: PendingIdentityId, body: LinkPendingIdentity,
                          user=Depends(get_current_admin_for_account_change)):
    account = get_access_accounts().resolve_pending(pending_id, int(user['user_id']), user_id=body.user_id)
    return ResponseFormatter.success(data=account)


@router.post('/admin/access-pending-identities/{pending_id}/create', dependencies=workstation_admin)
def create_pending_account(pending_id: PendingIdentityId, body: CreatePendingAccount,
                           user=Depends(get_current_admin_for_account_change)):
    account = get_access_accounts().resolve_pending(
        pending_id, int(user['user_id']), username=body.username, role=body.role,
    )
    return ResponseFormatter.success(data=account, status_code=201)


@router.delete('/admin/access-pending-identities/{pending_id}', dependencies=workstation_admin)
def dismiss_pending_identity(pending_id: PendingIdentityId, user=Depends(get_current_admin_for_account_change)):
    dismissed = get_access_accounts().resolve_pending(pending_id, int(user['user_id']))
    return ResponseFormatter.success(data=dismissed)


@router.get('/admin/access-settings')
def read_settings(user=Depends(get_current_admin_user)):
    return ResponseFormatter.success(data=get_access_accounts().settings.public())


@router.put('/admin/access-settings')
def save_settings(
    body: AccessSettingsUpdate,
    user=Depends(get_current_admin_user),
    connection: ConnectionContext = Depends(require_local_access),
):
    try:
        value = get_access_accounts().settings.save(body.model_dump(exclude_none=True))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return ResponseFormatter.success(data=value)


@router.post('/admin/access-settings/resync', dependencies=workstation_admin)
async def resync_settings(user=Depends(get_current_admin_user)):
    try:
        result = await get_access_accounts().poll_and_close(resync=True)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        logger.warning('Access resync failed', exc_info=True)
        raise HTTPException(502, 'Access Worker changes could not be synced') from exc
    return {'ok': True, **result.resync}


@router.post('/auth/access-request')
async def request_access(user=Depends(get_current_user)):
    value = await asyncio.to_thread(get_access_accounts().request_access, int(user['user_id']))
    return ResponseFormatter.success(data=value)


@router.post('/auth/lab-password')
def set_lab_password(body: LabPassword, user=Depends(get_current_user)):
    service = get_auth_service()
    password_hash = service.get_password_hash(body.new_password)
    with service.db._lock, service.db._get_connection() as conn:
        # This action only initializes a password. Existing passwords use Change password.
        changed = conn.execute('UPDATE users SET password_hash=?, has_lab_password=1, must_reset=0 WHERE id=? AND has_lab_password=0 AND is_active=1',
                               (password_hash, int(user['user_id']))).rowcount
        conn.commit()
    if not changed:
        raise HTTPException(409, 'Use Change password for this account')
    return ResponseFormatter.success(data={'has_lab_password': True})
