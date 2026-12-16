"""決策評分核心：對每個 Hero 決策提供建議與嚴重度估算，定 tier/顏色。

翻前查 GTO 範圍表；翻後委派注入的 PostflopBackend。Evaluator 不知道
背後是 equity 還是 solver——後端隱於介面之後，可切換、可測試。
"""

from __future__ import annotations

from collections.abc import Mapping

from ..enrich import Decision, HeroContext, assign_positions
from ..gto.preflop_charts import ChartKey, lookup_with_detail, stack_bucket
from ..models import (
    ActionType,
    DecisionEval,
    GtoSuggestion,
    Hand,
    HandEval,
    Position,
    QualityTier,
    Street,
)
from .postflop import PostflopBackend, PostflopNode
from .quality import QualityThresholds, hand_tier, tier_from_ev_loss


class DecisionEvaluator:
    def __init__(
        self,
        postflop: PostflopBackend,
        thresholds: QualityThresholds | None = None,
        opponent_range_keys: Mapping[str, str | None] | None = None,
    ) -> None:
        self.postflop = postflop
        self.thresholds = thresholds or QualityThresholds()
        self.opponent_range_keys = opponent_range_keys or {}

    def evaluate_hand(self, hand: Hand, ctx: HeroContext) -> HandEval:
        """評估一手所有 Hero 決策，回傳逐決策 + 整手色。"""
        decisions: list[DecisionEval] = []
        for decision in ctx.decisions:
            if decision.street == Street.PREFLOP:
                decisions.append(self._eval_preflop(hand, ctx, decision))
            else:
                decisions.append(self._eval_postflop(hand, ctx, decision))
        return HandEval(
            hand_id=hand.hand_id,
            decisions=tuple(decisions),
            hand_tier=hand_tier(decisions),
            net_chips=ctx.net,
        )

    def _eval_preflop(self, hand: Hand, ctx: HeroContext, decision: Decision) -> DecisionEval:
        action_kind = _chart_action(decision)
        if action_kind is None:
            return _uncovered_preflop(hand, decision)
        eff_bb = decision.eff_stack_bb
        if eff_bb is None:
            eff_bb = ctx.eff_stack_bb
        chart_key = ChartKey(
            hero_pos=ctx.position,
            vs_pos=_villain_position(hand, decision),
            action=action_kind,
            stack_bucket=stack_bucket(eff_bb, action_kind),
        )
        chart = lookup_with_detail(chart_key)
        if chart is None:
            return _uncovered_preflop(hand, decision)

        freq = chart.range.frequency(*hand.hero_hole)
        profile = chart.range.action_profile(*hand.hero_hole)
        if profile:
            # SB 補盲後，來源表用 call 表示 BB 免費看牌。
            if action_kind == "vs_limp" and not decision.to_call and "call" in profile:
                profile["check"] = profile.pop("call")
            best = _profile_best_action(profile)
            actions = _profile_actions(profile)
            ev_loss = _preflop_ev_loss_profile(decision, profile, eff_bb)
        else:
            if _hero_chart_action(decision) == "allin":
                # 單一進入頻率不能分辨一般加注與全押。
                return _uncovered_preflop(hand, decision)
            best = _best_preflop_action(decision, freq)
            actions = _preflop_actions(best, freq)
            ev_loss = _preflop_ev_loss(decision, best, freq, eff_bb)
        # 避免把不合法動作的權重硬分配給其他動作，製造不存在的策略。
        if decision.legal_actions and (
            best not in decision.legal_actions
            or any(name not in decision.legal_actions for name, weight in actions if weight > 0)
        ):
            return _uncovered_preflop(hand, decision)
        suggestion = GtoSuggestion(
            actions=actions,
            best_action=best,
            source="preflop_chart",
            detail={
                **chart.detail,
                "effective_stack_bb": round(eff_bb, 1),
                "hand_frequency": freq,
                "action_profile": profile,
                "assessment_scope": "action_type_only",
            },
        )
        tier = tier_from_ev_loss(ev_loss, self.thresholds)
        text, key, params = _explain(decision, suggestion, ev_loss)
        return DecisionEval(
            hand_id=hand.hand_id,
            street=decision.street,
            hero_action=decision.hero_action,
            suggestion=suggestion,
            ev_loss_bb=ev_loss,
            tier=tier,
            explanation=text,
            explanation_key=key,
            explanation_params=params,
        )

    def _eval_postflop(self, hand: Hand, ctx: HeroContext, decision: Decision) -> DecisionEval:
        street = next((s for s in hand.streets if s.street == decision.street), None)
        if street is None:
            return _unknown(hand, decision, "Street data not found", "explain.no_street")

        node = PostflopNode(
            street=decision.street,
            hero_hole=hand.hero_hole,
            board=street.board,
            pot_before=decision.pot_before,
            to_call=decision.to_call,
            eff_stack=int(ctx.eff_stack_bb * hand.tournament.bb),
            villain_range_key=(
                self.opponent_range_keys.get(decision.villain)
                if decision.villain is not None
                else None
            ),
            bb=hand.tournament.bb,
        )
        suggestion = self.postflop.evaluate(node)
        ev_loss = _postflop_ev_loss(decision, suggestion, hand.tournament.bb)
        tier = tier_from_ev_loss(ev_loss, self.thresholds)
        text, key, params = _explain(decision, suggestion, ev_loss)
        return DecisionEval(
            hand_id=hand.hand_id,
            street=decision.street,
            hero_action=decision.hero_action,
            suggestion=suggestion,
            ev_loss_bb=ev_loss,
            tier=tier,
            explanation=text,
            explanation_key=key,
            explanation_params=params,
        )


def _unknown(hand: Hand, decision: Decision, reason: str, key: str = "") -> DecisionEval:
    detail: dict[str, object] = {}
    if decision.street == Street.PREFLOP:
        detail = {
            "facing": decision.facing,
            "effective_stack_bb": decision.eff_stack_bb,
            "legal_actions": decision.legal_actions,
        }
    return DecisionEval(
        hand_id=hand.hand_id,
        street=decision.street,
        hero_action=decision.hero_action,
        suggestion=GtoSuggestion(actions=(), best_action="unknown", source="unknown", detail=detail),
        ev_loss_bb=0.0,
        ev_loss_kind="unavailable",
        tier=QualityTier.UNKNOWN,
        explanation=reason,
        explanation_key=key,
    )


def _uncovered_preflop(hand: Hand, decision: Decision) -> DecisionEval:
    return _unknown(
        hand, decision, "Preflop chart does not cover this spot yet", "explain.chart_uncovered"
    )


def _chart_action(decision: Decision) -> str | None:
    # 全押、多人底池與 4-bet 不能套用單一加注防守表。
    return {
        "unopened": "rfi",
        "limp": "vs_limp",
        "raise": "vs_rfi",
        "3bet": "vs_3bet",
    }.get(decision.facing)


def _villain_position(hand: Hand, decision: Decision) -> Position | None:
    if decision.villain is None or decision.facing == "unopened":
        return None
    return assign_positions(hand).get(decision.villain)


def _best_preflop_action(decision: Decision, freq: float) -> str:
    if freq <= 0:
        return "check" if decision.facing == "unopened" and decision.hero_action.type == ActionType.CHECK else "fold"
    if decision.facing == "unopened":
        return "raise"
    if decision.facing == "3bet" and freq >= 0.8:
        return "raise"
    return "call"


def _preflop_actions(best: str, freq: float) -> tuple[tuple[str, float], ...]:
    if best in {"fold", "check"}:
        return ((best, 1.0),)
    passive = "fold" if best in {"call", "raise"} else "check"
    return ((best, max(freq, 0.5)), (passive, max(0.0, 1.0 - freq)))


def _preflop_ev_loss(decision: Decision, best: str, freq: float, eff_stack_bb: float) -> float:
    hero = decision.hero_action.type.value
    if hero == best or (best == "call" and hero == "raise" and freq >= 0.8):
        return 0.0
    if freq <= 0 and hero in {"call", "raise", "bet"}:
        return 2.2 if decision.facing in {"raise", "3bet"} else 1.0
    if freq > 0 and hero in {"fold", "check"}:
        return min(2.5, max(0.7, eff_stack_bb / 40))
    return 0.8


# ---- 四動作（raise/allin/call/fold）chart 評分 ----

# 翻前圖表的啟發式容忍門檻；不是從動作 EV 推導的差距。
_MIX_TOLERANCE = 0.05


def _hero_chart_action(decision: Decision) -> str:
    """Hero 實際動作 -> chart 動作名稱（raise/allin/call/fold/check）。"""
    t = decision.hero_action.type
    if t == ActionType.FOLD:
        return "fold"
    if t == ActionType.CHECK:
        return "check"
    if t == ActionType.CALL:
        return "call"
    if t in {ActionType.BET, ActionType.RAISE}:
        return "allin" if decision.hero_action.all_in else "raise"
    return "fold"


def _aggro(profile: dict[str, float]) -> float:
    return profile.get("raise", 0.0) + profile.get("allin", 0.0)


def _profile_best_action(profile: dict[str, float]) -> str:
    """最高頻動作；同頻時偏好較積極者。"""
    order = {"allin": 3, "raise": 2, "call": 1, "fold": 0}
    return max(profile, key=lambda a: (profile[a], order.get(a, 0)))


def _profile_actions(profile: dict[str, float]) -> tuple[tuple[str, float], ...]:
    items = [(a, round(f, 2)) for a, f in profile.items() if f > 0]
    items.sort(key=lambda kv: kv[1], reverse=True)
    return tuple(items)


def _hero_profile_freq(decision: Decision, profile: dict[str, float]) -> float:
    """Hero 動作在 chart 中的頻率；一般加注、全押、免費過牌分開評分。"""
    return profile.get(_hero_chart_action(decision), 0.0)


def _preflop_ev_loss_profile(
    decision: Decision, profile: dict[str, float], eff_stack_bb: float
) -> float:
    """以四動作頻率評分：Hero 動作落在 GTO 混合策略內即 0；偏離才扣分。"""
    best_f = max(profile.values()) if profile else 0.0
    if best_f <= 0:
        return 0.0
    hero_f = _hero_profile_freq(decision, profile)
    if hero_f >= _MIX_TOLERANCE:
        return 0.0
    hero = _hero_chart_action(decision)
    enter = _aggro(profile) + profile.get("call", 0.0)  # 非 fold 比例
    if hero in {"fold", "check"} and enter >= 0.5:
        return min(2.5, max(0.7, eff_stack_bb / 40))  # 該打卻棄
    if hero in {"raise", "allin", "call"} and enter <= 0.1:
        return 2.2 if decision.facing in {"raise", "3bet"} else 1.0  # 該棄卻投入
    return 0.8


def _postflop_ev_loss(decision: Decision, suggestion: GtoSuggestion, bb: int) -> float:
    hero = decision.hero_action.type.value
    # Equity-backend weights are heuristic recommendations, not a solver mix.
    # Assess the equity edge before considering a matching recommendation.
    equity = _detail_float(suggestion, "estimated_equity")
    required = _detail_float(suggestion, "required_equity")
    if suggestion.source == "equity_backend" and equity is not None:
        if decision.to_call and required is not None:
            call_ev_bb = (
                (equity - required)
                * (decision.pot_before + decision.to_call)
                / max(bb, 1)
            )
            if hero == "fold":
                return min(5.0, max(0.0, call_ev_bb))
            if hero == "call":
                return min(5.0, max(0.0, -call_ev_bb))
            if hero in {"bet", "raise"}:
                risk_bb = max(
                    decision.hero_action.amount,
                    decision.hero_action.to_amount,
                    decision.to_call,
                ) / max(bb, 1)
                if suggestion.best_action == "fold":
                    return min(
                        5.0,
                        max(-call_ev_bb, risk_bb * (0.5 + max(0.0, required - equity))),
                    )
                return min(5.0, max(0.5, risk_bb * 0.35))
        if hero in {"bet", "raise"} and suggestion.best_action == "check":
            risk_bb = max(
                decision.hero_action.amount,
                decision.hero_action.to_amount,
                decision.pot_before // 2,
            ) / max(bb, 1)
            return min(5.0, max(0.5, risk_bb * (0.5 + max(0.0, 0.55 - equity))))
        if hero == "check" and suggestion.best_action == "bet":
            opportunity_bb = decision.pot_before / max(bb, 1)
            return min(5.0, max(0.5, opportunity_bb * max(0.0, equity - 0.55)))
    if suggestion.source == "solver":
        # Frequency alone cannot establish EV loss for an action in the strategy.
        # Zero here means no heuristic penalty, not measured equality of action EVs.
        if any(action == hero and freq > 0 for action, freq in suggestion.actions):
            return 0.0
    elif hero == suggestion.best_action:
        return 0.0
    if decision.to_call:
        return min(3.0, max(0.5, decision.to_call / max(bb, 1) * 0.75))
    return 0.8


def _detail_float(suggestion: GtoSuggestion, key: str) -> float | None:
    value = suggestion.detail.get(key)
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _explain(
    decision: Decision, suggestion: GtoSuggestion, ev_loss: float
) -> tuple[str, str, dict[str, object]]:
    """回傳 (字面文字, i18n key, 參數)。字面維持原語言供 CLI；Web 依 key 翻譯。"""
    if suggestion.best_action == "unknown":
        return ("Not enough info to grade", "explain.no_score", {})
    if ev_loss < 0.01:
        if suggestion.source == "equity_backend":
            return _explain_equity(suggestion, aligned=True, ev_loss=ev_loss)
        return (
            f"No heuristic penalty under current {suggestion.source} guidance; not measured solver EV",
            "explain.aligned",
            {"source": suggestion.source},
        )
    if suggestion.source == "equity_backend":
        return _explain_equity(suggestion, aligned=False, ev_loss=ev_loss)
    return (
        f"Recommend {suggestion.best_action}; severity estimate ~{ev_loss:.2f}bb, not measured solver EV",
        "explain.deviate",
        {"action": suggestion.best_action, "ev_loss": f"{ev_loss:.2f}"},
    )


def _explain_equity(
    suggestion: GtoSuggestion, *, aligned: bool, ev_loss: float
) -> tuple[str, str, dict[str, object]]:
    equity = _detail_float(suggestion, "estimated_equity")
    required = _detail_float(suggestion, "required_equity")
    range_key = suggestion.detail.get("villain_range_key", "balanced")
    equity_text = f"estimated equity {equity:.1%}" if equity is not None else "estimated equity unavailable"
    required_text = f" vs {required:.1%} required" if required is not None else ""
    verdict = "action aligns" if aligned else f"recommend {suggestion.best_action}"
    literal = (
        f"{equity_text}{required_text} against {range_key} range; {verdict}. "
        f"Severity estimate {ev_loss:.2f}bb; not exact solver EV."
    )
    if equity is None:
        # 勝率不可得（罕見）：保留字面英文，Web 直接顯示。
        return (literal, "", {})
    params: dict[str, object] = {
        "eq": f"{equity:.1%}",
        "range": str(range_key),
        "ev": f"{ev_loss:.2f}",
    }
    if required is not None:
        params["req"] = f"{required:.1%}"
    if not aligned:
        params["action"] = suggestion.best_action
    state = "aligned" if aligned else "deviate"
    variant = "req" if required is not None else "noreq"
    return (literal, f"explain.equity.{state}.{variant}", params)
