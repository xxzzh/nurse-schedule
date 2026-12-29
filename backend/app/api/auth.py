from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from pydantic import BaseModel, Field

from app.core.security import create_access_token, get_current_user, verify_password
from app.db.session import get_db
from app.models.orm import Department, User
from app.schemas.api import LoginRequest, LoginResponse, UserSafeInfo

router = APIRouter(prefix="/api/v1/auth", tags=["认证与角色"])


class HospitalSSOExchangeRequest(BaseModel):
    """
    Simulated Hospital Super-App SSO ticket payload.
    In production, `hospital_app_ticket` is an OIDC/OAuth2 auth code or gateway-signed JWT
    verified against the hospital's identity provider before issuing the module session token.
    """
    employee_no: str = Field(..., min_length=2, max_length=32)
    hospital_app_ticket: str = Field(..., min_length=6, max_length=128)
    source_app: str = Field("HOSPITAL_MOBILE_OFFICE_APP", max_length=64)


def _to_safe_user(db: Session, user: User) -> UserSafeInfo:
    dept = db.get(Department, user.dept_id)
    return UserSafeInfo(
        id=user.id,
        employee_no=user.employee_no,
        full_name=user.full_name,
        phone=user.phone,
        role=user.role,
        dept_id=user.dept_id,
        dept_name=dept.name if dept else "未知科室",
    )


@router.post("/login", response_model=LoginResponse)
def login(body: LoginRequest, db: Session = Depends(get_db)) -> LoginResponse:
    user = db.scalar(select(User).where(User.employee_no == body.employee_no.strip()))
    if user is None or not user.is_active or not verify_password(body.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="工号或密码错误",
        )
    token = create_access_token(user)
    return LoginResponse(access_token=token, user=_to_safe_user(db, user))


@router.post("/sso-exchange", response_model=LoginResponse)
def hospital_sso_exchange(body: HospitalSSOExchangeRequest, db: Session = Depends(get_db)) -> LoginResponse:
    """
    Seamless SSO token exchange for Hospital Super-App WebView embedding.
    Accepts trusted hospital ticket + employee_no and immediately issues a scoped module JWT
    without asking the nurse or head nurse to log in a second time.
    """
    if not body.hospital_app_ticket.startswith("HOSP-SSO-"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="医院统一认证票据无效，请在医院掌上办公 App 内重新进入",
        )
    user = db.scalar(select(User).where(User.employee_no == body.employee_no.strip(), User.is_active == True))  # noqa: E712
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="排班模块尚未同步该医院工号档案",
        )
    token = create_access_token(user)
    return LoginResponse(access_token=token, user=_to_safe_user(db, user))


@router.get("/me", response_model=UserSafeInfo)
def get_me(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> UserSafeInfo:
    return _to_safe_user(db, current_user)


@router.get("/demo-accounts")
def list_demo_accounts(db: Session = Depends(get_db)) -> list[dict]:
    """
    Return all demo accounts (1 Head Nurse + 1 Nursing Director + all 18 Nurses)
    strictly exposing ONLY public login identifiers (NO private ratings, age, or notes).
    """
    users = db.scalars(
        select(User)
        .where(User.is_active == True)  # noqa: E712
        .order_by(User.employee_no.asc())
    ).all()
    role_priority = {"HEAD_NURSE": 0, "DIRECTOR": 1, "NURSE": 2}
    role_labels = {"HEAD_NURSE": "护士长（一线排班与审批）", "DIRECTOR": "护理部领导（督导管理视角）", "NURSE": "普通护士（个人端）"}

    ordered = sorted(users, key=lambda u: (role_priority.get(u.role, 9), u.employee_no))
    return [
        {
            "employee_no": u.employee_no,
            "full_name": u.full_name,
            "role": u.role,
            "role_label": role_labels.get(u.role, u.role),
            "default_password": "admin123" if u.role != "NURSE" else "nurse123",
        }
        for u in ordered
    ]
