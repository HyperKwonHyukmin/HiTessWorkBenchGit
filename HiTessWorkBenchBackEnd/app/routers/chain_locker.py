"""Chain Locker Assessment 라우터."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator

from ..dependencies import authenticated_employee_id, require_auth
from ..services.chain_locker_service import run_chain_locker

router = APIRouter(prefix="/api/chain-locker", tags=["chain-locker"])


def _positive(upper: float, description: str):
    # 상한은 오입력(단위 착오, 1e200 같은 값)이 계산 중 OverflowError(500)로 번지지 않게 하는 울타리다.
    # ⚠ 프론트 utils/chainLocker.js FIELD_GROUPS 의 max 와 같은 값이다(같이 고칠 것).
    return Field(..., gt=0, le=upper, allow_inf_nan=False, description=description)


class ChainLockerRequest(BaseModel):
    chain_diameter_mm: float = _positive(1000, "체인 지름 d (mm)")
    chain_length_m: float = _positive(10000, "한쪽 Locker 에 들어가는 체인 길이 L (m)")
    chain_weight_ton: float = _positive(10000, "한쪽 Locker 에 들어가는 체인 무게 W (ton)")
    density_kg_m3: float = _positive(30000, "밀도 ρ (kg/m3)")
    locker_diameter_m: float = _positive(100, "Chain Locker 지름 D (m)")
    locker_height_m: float = _positive(100, "Chain Locker 높이 h (m)")
    panel_length_mm: float = _positive(100000, "바닥 판 패널 길이 a, 긴 변 (mm)")
    panel_breadth_mm: float = _positive(100000, "바닥 판 패널 폭 b, 짧은 변 (mm)")
    employee_id: str = Field(default="unknown", description="요청 사번")

    @model_validator(mode="after")
    def _breadth_not_longer(self):
        # a, b 를 바꿔 넣으면 αp = 1.2 − b/(2.1a) 가 작아지거나 음수가 되어 바닥 두께가
        # 최소 5 mm 로 잘못(비보수적으로) 나온다. 그래서 계산 전에 막는다.
        if self.panel_breadth_mm > self.panel_length_mm:
            raise ValueError("바닥 판 패널 폭 b 는 길이 a 보다 클 수 없습니다. a 에 긴 변, b 에 짧은 변을 넣으세요.")
        return self


@router.post("/calculate")
def calculate(
    body: ChainLockerRequest,
    current_user: str = Depends(require_auth),
):
    """Chain Locker 용적, 치수 검사와 벽, 바닥 필요 두께를 계산합니다."""
    try:
        return run_chain_locker(
            body.model_dump(exclude={"employee_id"}),
            authenticated_employee_id(body.employee_id, current_user),
        )
    except ValueError as exc:
        # 계산할 수 없는 입력(너무 작은 값 등) — 500 대신 원인 문구를 422 로 돌려준다.
        raise HTTPException(status_code=422, detail=str(exc)) from exc
