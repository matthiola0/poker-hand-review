import json
from pathlib import Path

import pytest

from poker_hand_review.analysis.stats import compute_stats
from poker_hand_review.enrich import Decision, build_context
from poker_hand_review.evaluate import DecisionEvaluator
from poker_hand_review.evaluate.evaluator import _preflop_ev_loss_profile
from poker_hand_review.evaluate.postflop import EquityBackend
from poker_hand_review.gto.preflop_charts import ChartKey, lookup_with_detail, stack_bucket
from poker_hand_review.models import Action, ActionType, Position, QualityTier, Street
from poker_hand_review.parser import parse_hand


def _review(position, cards, actions, *, depth=30, stacks=None):
    seats = ["BTN", "SB", "BB", "UTG", "UTG1", "MP", "HJ", "CO"]
    players = {pos: "Hero" if pos == position else pos for pos in seats}
    lines = [
        "Poker Hand #TMTEST: Tournament #1, Test $1 Hold'em No Limit "
        "- Level1(40/80(10)) - 2026/06/02 18:52:00",
        "Table '1' 8-max Seat #1 is the button",
    ]
    for i, pos in enumerate(seats, 1):
        chips = int((stacks or {}).get(pos, depth) * 80)
        lines.append(f"Seat {i}: {players[pos]} ({chips} in chips)")
    lines.extend(f"{player}: posts the ante 10" for player in players.values())
    lines.extend([
        f"{players['SB']}: posts small blind 40",
        f"{players['BB']}: posts big blind 80",
        "*** HOLE CARDS ***",
        f"Dealt to Hero [{cards}]",
    ])
    order = seats[3:] + seats[:3]
    lines.extend(f"{pos}: folds" for pos in order[:order.index(actions[0][0])])
    lines.extend(f"{players[pos]}: {action}" for pos, action in actions)
    hand = parse_hand("\n".join(lines))
    assert not hand.raw_unparsed
    ctx = build_context(hand)
    result = DecisionEvaluator(EquityBackend(mc_samples=1)).evaluate_hand(hand, ctx)
    return hand, ctx, result.decisions[-1]


def test_all_opening_charts_match_their_source_at_native_depth():
    root = Path("gto-preflop/mtt/8max/charts")
    sources = list(root.glob("*bb/rfi/*.json"))
    assert len(sources) == 16 * 7
    for path in sources:
        data = json.loads(path.read_text(encoding="utf-8"))
        depth = data["meta"]["stack_bb"]
        pos = Position["MP" if path.stem == "LJ" else path.stem]
        key = ChartKey(pos, None, "rfi", stack_bucket(depth))
        chart = lookup_with_detail(key)
        assert chart.detail["chart_source_type"] == "mtt_chart", key
        assert chart.detail["source_stack_bb"] == depth, key
        assert chart.range.actions == data["actions"], key
        assert chart.range.freqs == data["freqs"], key


@pytest.mark.parametrize("bb, expected", [(1, 3), (11, 10), (19.9, 20), (41, 40), (160, 100)])
def test_opening_depth_uses_nearest_chart_with_shallower_tie_break(bb, expected):
    assert stack_bucket(bb) == f"{expected}bb"


@pytest.mark.parametrize(
    "hero, villain, action, expected",
    [
        (Position.UTG1, None, "rfi", "rfi_UTG1_30bb"),
        (Position.BB, Position.UTG1, "vs_rfi", "vs_rfi_BB_vs_UTG1_25bb"),
        (Position.UTG1, Position.BTN, "vs_3bet", "vs_3bet_UTG1_vs_BTN_25bb"),
    ],
)
def test_utg_plus_one_lookup_uses_filename_token_but_retains_display_label(
    hero, villain, action, expected
):
    chart = lookup_with_detail(ChartKey(hero, villain, action, stack_bucket(30, action)))
    assert chart.detail["chart_id"] == expected
    assert chart.detail["chart_source_type"] == "mtt_chart"
    assert "UTG+1" in (chart.detail["hero_pos"], chart.detail["vs_pos"])


@pytest.mark.parametrize("depth", [10, 15, 20, 30, 50, 100])
def test_each_defense_depth_matches_its_source(depth):
    root = Path(f"gto-preflop/mtt/8max/charts/{depth}bb/vs-open")
    spots = [
        (Position.BB, Position.SB, "vs_limp", "BB-vs-SBlimp"),
        (Position.BB, Position.UTG1, "vs_rfi", "EP-vs-BB"),
        (Position.BB, Position.BTN, "vs_rfi", "BTN-vs-BB"),
    ]
    if depth >= 30:
        spots.append((Position.UTG1, Position.BTN, "vs_3bet", "EPopen-vs-IP3bet"))
    for hero, villain, action, name in spots:
        data = json.loads((root / f"{name}.json").read_text(encoding="utf-8"))
        key = ChartKey(hero, villain, action, stack_bucket(depth, action))
        chart = lookup_with_detail(key)
        assert chart.detail["source_stack_bb"] == depth
        assert chart.range.actions == data["actions"]


@pytest.mark.parametrize(
    "position, cards, depth, move, expected",
    [
        ("UTG1", "As 5s", 30, "raises 80 to 160", "raise"),
        ("BTN", "As Jh", 20, "raises 80 to 160", "raise"),
        ("BTN", "As Ah", 8, "raises 550 to 630 and is all-in", "allin"),
    ],
)
def test_native_opening_actions_grade_green(position, cards, depth, move, expected):
    _, _, ev = _review(position, cards, [(position, move)], depth=depth)
    assert ev.suggestion.actions == ((expected, 1.0),)
    assert ev.tier == QualityTier.GOOD


def test_twenty_bb_button_shove_is_not_graded_as_a_normal_open():
    _, _, ev = _review("BTN", "As Jh", [
        ("BTN", "raises 1510 to 1590 and is all-in"),
    ], depth=20)
    assert ev.suggestion.best_action == "raise"
    assert ev.tier == QualityTier.INACCURACY


def test_all_in_cannot_be_graded_from_a_single_enter_frequency():
    _, ctx, ev = _review("BTN", "As Ah", [
        ("BTN", "raises 80 to 160"), ("SB", "folds"),
        ("BB", "raises 240 to 400"), ("BTN", "raises 790 to 1190 and is all-in"),
    ], depth=15)
    assert ctx.decisions[-1].facing == "3bet"
    assert ev.tier == QualityTier.UNKNOWN
    assert ev.ev_loss_kind == "unavailable"


def test_shove_is_not_a_minraise_and_cannot_be_reraised_when_action_closes():
    other, other_ctx, normal = _review("BB", "As Ah", [
        ("BTN", "raises 80 to 160"), ("SB", "folds"), ("BB", "raises 400 to 560"),
    ])
    assert normal.suggestion.best_action == "raise"
    hand, ctx, ev = _review("BB", "As Ah", [
        ("BTN", "raises 2310 to 2390 and is all-in"), ("SB", "folds"),
        ("BB", "calls 2310 and is all-in"),
    ])
    node = ctx.decisions[0]
    assert node.facing == "allin"
    assert set(node.legal_actions) == {"call", "fold"}
    assert ev.tier == QualityTier.UNKNOWN
    assert ev.ev_loss_kind == "unavailable"
    assert ev.suggestion.best_action == "unknown"
    assert ev.suggestion.actions == ()
    assert ev.suggestion.detail["legal_actions"] == node.legal_actions
    assert compute_stats([hand, other], [ctx, other_ctx]).three_bet == 1.0


def test_live_player_behind_can_contest_side_pot_after_open_shove():
    _, ctx, ev = _review("SB", "As Ah", [
        ("BTN", "raises 710 to 790 and is all-in"), ("SB", "raises 800 to 1590"),
    ], stacks={"BTN": 10})
    node = ctx.decisions[0]
    assert node.facing == "allin"
    assert node.eff_stack_bb == 10
    assert set(node.legal_actions) == {"fold", "call", "raise", "allin"}
    assert ev.tier == QualityTier.UNKNOWN


def test_short_all_in_does_not_reopen_betting_for_the_opener():
    _, ctx, ev = _review("BTN", "As Ah", [
        ("BTN", "raises 80 to 160"), ("SB", "calls 120"),
        ("BB", "raises 30 to 190 and is all-in"), ("BTN", "calls 30"),
    ], stacks={"BB": 2.5})
    node = ctx.decisions[-1]
    assert node.facing == "allin"
    assert set(node.legal_actions) == {"fold", "call"}
    assert ev.tier == QualityTier.UNKNOWN


def test_shorter_hero_facing_covering_raise_has_only_call_or_fold():
    _, ctx, ev = _review("BB", "As Ah", [
        ("BTN", "raises 800 to 880"), ("SB", "folds"), ("BB", "calls 310 and is all-in"),
    ], stacks={"BB": 5})
    node = ctx.decisions[0]
    assert node.to_call == 310
    assert set(node.legal_actions) == {"call", "fold"}
    assert ev.tier == QualityTier.UNKNOWN


def test_effective_stack_is_specific_to_each_decision_and_ignores_folded_stacks():
    _, ctx, ev = _review("BTN", "As Ah", [
        ("BTN", "raises 80 to 160"), ("SB", "folds"),
        ("BB", "raises 320 to 480"), ("BTN", "calls 320"),
    ], depth=100, stacks={"SB": 50, "BB": 30})
    assert [d.eff_stack_bb for d in ctx.decisions] == [50, 30]
    assert ev.suggestion.detail["effective_stack_bb"] == 30
    assert ev.suggestion.detail["source_stack_bb"] == 30


def test_face_short_opener_with_deep_players_behind():
    _, ctx, ev = _review("BTN", "As Ah", [
        ("CO", "raises 80 to 160"), ("BTN", "raises 320 to 480"),
    ], depth=80, stacks={"CO": 20})
    assert ctx.eff_stack_bb == 20
    assert ev.suggestion.detail["effective_stack_bb"] == 20
    assert ev.suggestion.detail["source_stack_bb"] == 20


def test_limp_depth_tracks_small_blind_and_does_not_depend_on_later_actions():
    _, ctx, ev = _review("BB", "As Ah", [
        ("SB", "calls 40"), ("BB", "raises 160 to 240"), ("SB", "folds"),
    ], depth=80, stacks={"SB": 15})
    assert ctx.decisions[0].eff_stack_bb == 15
    assert ev.suggestion.detail["source_stack_bb"] == 15
    assert ev.suggestion.best_action == "raise"


def test_ordinary_raise_cannot_be_recommended_when_only_a_short_jam_fits():
    _, ctx, ev = _review("BB", "Ks Kh", [
        ("BTN", "raises 720 to 800"), ("SB", "folds"), ("BB", "calls 720"),
    ], depth=15)
    assert set(ctx.decisions[0].legal_actions) == {"call", "fold", "allin"}
    assert ev.tier == QualityTier.UNKNOWN
    assert not ev.suggestion.actions


@pytest.mark.parametrize("cards, move, best", [
    ("As Ah", "raises 160 to 240", "raise"),
    ("7s 2h", "checks", "check"),
])
def test_big_blind_vs_small_blind_limp_is_never_a_fold_or_call(cards, move, best):
    _, ctx, ev = _review("BB", cards, [("SB", "calls 40"), ("BB", move)], depth=100)
    node = ctx.decisions[0]
    assert (node.facing, node.villain, node.to_call) == ("limp", "SB", 0)
    assert ev.suggestion.detail["action"] == "vs_limp"
    assert ev.suggestion.actions == ((best, 1.0),)
    assert ev.tier == QualityTier.GOOD


def test_multiple_limpers_do_not_use_the_blind_vs_blind_chart():
    _, ctx, ev = _review("BB", "As Ah", [
        ("BTN", "calls 80"), ("SB", "calls 40"), ("BB", "raises 240 to 320"),
    ])
    assert ctx.decisions[0].facing != "unopened"
    assert ev.tier == QualityTier.UNKNOWN


@pytest.mark.parametrize("actions", [
    [("CO", "raises 80 to 160"), ("BTN", "calls 160"), ("SB", "folds"), ("BB", "calls 80")],
    [("CO", "raises 80 to 160"), ("BTN", "raises 320 to 480"), ("SB", "folds"), ("BB", "folds")],
    [("BTN", "raises 80 to 160"), ("SB", "folds"), ("BB", "raises 320 to 480"),
     ("BTN", "raises 480 to 960"), ("BB", "calls 480")],
])
def test_multiway_cold_and_four_bet_do_not_reuse_ordinary_charts(actions):
    _, ctx, ev = _review("BB", "As Ah", actions, depth=50)
    assert ctx.decisions[-1].facing in {"multiway", "4bet"}
    assert ev.tier == QualityTier.UNKNOWN


def test_all_in_three_bet_preserves_fold_to_three_bet_stat():
    hand, ctx, ev = _review("BTN", "Ah 5h", [
        ("BTN", "raises 80 to 160"), ("SB", "folds"),
        ("BB", "raises 630 to 790 and is all-in"), ("BTN", "folds"),
    ], stacks={"BB": 10})
    decision = ctx.decisions[-1]
    assert decision.facing == "allin"
    assert decision.eff_stack_bb == 10
    assert set(decision.legal_actions) == {"fold", "call"}
    assert ev.tier == QualityTier.UNKNOWN
    assert compute_stats([hand], [ctx]).fold_to_three_bet == 1.0


@pytest.mark.parametrize(
    ("all_in", "profile", "supported"),
    [
        (True, {"raise": 1.0, "allin": 0.0}, False),
        (False, {"raise": 0.0, "allin": 1.0}, False),
        (True, {"raise": 0.0, "allin": 1.0}, True),
        (False, {"raise": 1.0, "allin": 0.0}, True),
        (True, {"raise": 0.04, "allin": 0.04, "fold": 0.92}, False),
    ],
)
def test_preflop_raise_and_allin_use_separate_chart_frequencies(all_in, profile, supported):
    decision = Decision(
        street=Street.PREFLOP,
        facing="unopened",
        villain=None,
        pot_before=150,
        to_call=0,
        hero_action=Action("Hero", ActionType.RAISE, amount=3000, all_in=all_in),
        pot_odds=None,
    )

    loss = _preflop_ev_loss_profile(decision, profile, 30.0)

    assert (loss == 0.0) is supported
