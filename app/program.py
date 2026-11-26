"""闭幕短片场试排：带“必放片”约束与总片长上下限的选片优化。

规则
----
* 只有“已填整数片长”且“收齐两份有效评分”的作品才可入选；
* 必放片必须入选；若必放片缺片长或缺有效评分，整次试排停止并指出该片；
* 入选组合的总片长须落在 ``[min_total, max_total]`` 内；
* 首选组合：总评分最高；同分时总片长较短者优先；
* 对每一部“合格但落选”的作品，求“必须纳入它”的最高分组合，
  并与首选比较换入 / 换下的片目及分差（首选总分 - 该组合总分）。

算法
----
作品数 ≤ 24，总时长上限 ≤ 240 分钟，因此用按分钟展开的 0/1 背包 DP：
对固定必放集合，在剩余容量内为每个精确总时长记录最高总分（分数换算成
“分”的整数，避免浮点误差）。每部落选片各重跑一次 DP（24 × 24 × 240
量级，瞬时完成）。DP 同时保存入选位掩码，用于还原具体片目。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

MAX_TOTAL_MINUTES = 240


@dataclass(frozen=True)
class ProgramWork:
    code: str
    title: str
    position: int
    duration: int | None
    must_include: bool
    valid_scores: int
    total_score: float | None

    @property
    def eligible(self) -> bool:
        return (self.duration is not None
                and self.valid_scores == 2
                and self.total_score is not None)


@dataclass
class Combo:
    works: list[ProgramWork]
    total_duration: int
    total_score: float

    def to_dict(self) -> dict:
        return {
            "codes": [w.code for w in self.works],
            "works": [
                {"code": w.code, "title": w.title,
                 "duration": w.duration, "score": w.total_score}
                for w in self.works
            ],
            "total_duration": self.total_duration,
            "total_score": round(self.total_score, 2),
        }


def _cents(score: float) -> int:
    return int(round(score * 100))


def _best_combo(
    eligible: list[ProgramWork],
    mandatory_codes: set[str],
    min_total: int,
    max_total: int,
) -> Combo | None:
    """在必放集合之上，求总时长在区间内、总分最高的组合。"""
    mandatory = [w for w in eligible if w.code in mandatory_codes]
    if len(mandatory) != len(mandatory_codes):
        return None  # 必放片不合格，调用方应先行报错

    mandatory_duration = sum(w.duration for w in mandatory)  # type: ignore[misc]
    if mandatory_duration > max_total:
        return None
    capacity = max_total - mandatory_duration
    lower_opt = max(0, min_total - mandatory_duration)
    if lower_opt > capacity:
        return None

    optional = [w for w in eligible if w.code not in mandatory_codes]

    # best_cents[d] = 精确总时长 d 下的最高总分（分）；-1 表示不可达
    best_cents = [-1] * (capacity + 1)
    best_mask = [0] * (capacity + 1)
    best_cents[0] = 0

    for i, w in enumerate(optional):
        dur = w.duration  # type: ignore[assignment]
        if dur > capacity:
            continue
        cents = _cents(w.total_score)  # type: ignore[arg-type]
        bit = 1 << i
        for d in range(capacity, dur - 1, -1):
            prev = d - dur
            if best_cents[prev] < 0:
                continue
            cand = best_cents[prev] + cents
            cand_mask = best_mask[prev] | bit
            if cand > best_cents[d] or (
                cand == best_cents[d] and cand_mask < best_mask[d]
            ):
                best_cents[d] = cand
                best_mask[d] = cand_mask

    chosen = None  # (cents, duration, mask)
    for d in range(lower_opt, capacity + 1):
        if best_cents[d] < 0:
            continue
        mask = best_mask[d]
        if not mandatory and mask == 0:
            continue  # 空片单不算合规组合（至少放一部片）
        if chosen is None or best_cents[d] > chosen[0] or (
            best_cents[d] == chosen[0] and d < chosen[1]
        ):
            chosen = (best_cents[d], d, mask)

    if chosen is None:
        return None

    _cents_total, opt_duration, mask = chosen
    picked = [w for i, w in enumerate(optional) if mask & (1 << i)]
    works = sorted(mandatory + picked, key=lambda w: (w.position, w.code))
    return Combo(
        works=works,
        total_duration=mandatory_duration + opt_duration,
        total_score=round(sum(w.total_score for w in works), 2),
    )


def _ineligible_reason(w: ProgramWork) -> str:
    parts: list[str] = []
    if w.duration is None:
        parts.append("缺片长")
    if w.valid_scores != 2:
        if w.valid_scores > 2:
            parts.append(f"有效评分 {w.valid_scores} 份（异常，应为 2）")
        else:
            parts.append(f"有效评分 {w.valid_scores}/2（需收齐两份）")
    return "；".join(parts) or "不合格"


def _must_issue_reason(w: ProgramWork) -> str:
    parts: list[str] = []
    if w.duration is None:
        parts.append("缺片长")
    if w.valid_scores != 2 or w.total_score is None:
        if w.valid_scores > 2:
            parts.append(f"有效评分 {w.valid_scores} 份（异常，应为 2）")
        else:
            parts.append(f"有效评分 {w.valid_scores}/2（需收齐两份）")
    return "；".join(parts)


def _brief(w: ProgramWork) -> dict:
    return {"code": w.code, "title": w.title,
            "duration": w.duration, "score": w.total_score}


def works_from_settings(settings: dict) -> list[ProgramWork]:
    """从已保存的试排设置还原输入快照。

    试算“强制入选”时复用原试排开始时的有效总分，保证与首选可比；
    这也符合“每次试排用计算开始时的有效总分”。
    """
    snapshot: list[ProgramWork] = []
    for i, w in enumerate(settings.get("works", [])):
        snapshot.append(ProgramWork(
            code=w["code"],
            title=w.get("title", "") or "",
            position=i,
            duration=w.get("duration"),
            must_include=bool(w.get("must_include")),
            valid_scores=int(w.get("valid_scores", 0)),
            total_score=w.get("total_score"),
        ))
    return snapshot


def plan_program(
    works: Iterable[ProgramWork],
    min_total: int,
    max_total: int,
    force_code: str | None = None,
) -> dict:
    """计算首选组合与逐部落选片的“强制入选”最优组合。

    返回的 ``stopped`` 表示必放片（或强制纳入片）缺片长/缺分，此时不做
    任何排片；``infeasible`` 表示条件齐全但时长区间内无可行组合。
    ``force_code`` 用于“试算一次强制入选”：把它当作额外必放片再求最优。
    """
    work_list = sorted(works, key=lambda w: (w.position, w.code))
    musts = [w for w in work_list if w.must_include]
    force_work = None
    if force_code:
        force_work = next((w for w in work_list if w.code == force_code), None)
        if force_work is None:
            return {
                "stopped": True,
                "issues": [{"code": force_code, "title": "",
                            "reason": "作品不存在"}],
                "infeasible": False, "primary": None, "forced": [],
                "eligible": [], "excluded": [],
                "must_include": [w.code for w in musts],
                "force_code": force_code,
            }
        if force_work not in musts:
            reason = _must_issue_reason(force_work)
            if reason:
                return {
                    "stopped": True,
                    "issues": [{"code": force_work.code,
                                "title": force_work.title,
                                "reason": reason}],
                    "infeasible": False, "primary": None, "forced": [],
                    "eligible": [_brief(w) for w in work_list if w.eligible],
                    "excluded": [
                        {"code": w.code, "title": w.title,
                         "reason": _ineligible_reason(w)}
                        for w in work_list if not w.eligible
                    ],
                    "must_include": [w.code for w in musts],
                    "force_code": force_code,
                }
            musts = musts + [force_work]

    issues = []
    for w in musts:
        reason = _must_issue_reason(w)
        if reason:
            issues.append({"code": w.code, "title": w.title, "reason": reason})
    if issues:
        return {
            "stopped": True,
            "issues": issues,
            "infeasible": False,
            "primary": None,
            "forced": [],
            "eligible": [],
            "excluded": [
                {"code": w.code, "title": w.title,
                 "reason": _ineligible_reason(w)}
                for w in work_list if not w.eligible
            ],
            "must_include": [w.code for w in musts],
            "force_code": force_code,
        }

    eligible = [w for w in work_list if w.eligible]
    excluded = [
        {"code": w.code, "title": w.title, "reason": _ineligible_reason(w)}
        for w in work_list if not w.eligible
    ]
    mandatory = {w.code for w in musts}

    primary = _best_combo(eligible, mandatory, min_total, max_total)
    if primary is None:
        return {
            "stopped": False,
            "issues": [],
            "infeasible": True,
            "primary": None,
            "forced": [],
            "eligible": [_brief(w) for w in eligible],
            "excluded": excluded,
            "must_include": [w.code for w in musts],
            "force_code": force_code,
        }

    primary_codes = {w.code for w in primary.works}
    forced: list[dict] = []
    for w in eligible:
        if w.code in primary_codes:
            continue
        combo = _best_combo(
            eligible, mandatory | {w.code}, min_total, max_total
        )
        entry = {"code": w.code, "title": w.title, "feasible": combo is not None}
        if combo is None:
            entry["reason"] = "在总片长上下限内无法纳入本片"
            forced.append(entry)
            continue

        combo_codes = {x.code for x in combo.works}
        swap_in = [x for x in combo.works if x.code not in primary_codes]
        swap_out = [x for x in primary.works if x.code not in combo_codes]
        loss = round(primary.total_score - combo.total_score, 2)
        if loss < 0 and abs(loss) < 0.005:
            loss = 0.0
        entry.update({
            "combo": combo.to_dict(),
            "swap_in": [_brief(x) for x in swap_in],
            "swap_out": [_brief(x) for x in swap_out],
            "score_loss": loss,
            "duration_delta": combo.total_duration - primary.total_duration,
        })
        forced.append(entry)

    return {
        "stopped": False,
        "issues": [],
        "infeasible": False,
        "primary": primary.to_dict(),
        "forced": forced,
        "eligible": [_brief(w) for w in eligible],
        "excluded": excluded,
        "must_include": [w.code for w in musts],
        "force_code": force_code,
    }
