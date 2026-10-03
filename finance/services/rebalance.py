"""
Rebalance planner.

Given a portfolio (the user's items and their last_price values), a set of
percentage targets (per item type and/or per category group), and an optional
set of source items to sell, produce a plan that says how much to buy of what
and how much to sell of what.

Two funding modes:

* ``fresh_money`` -- no sources selected. New outside money is added to the
  portfolio, so the total grows and nothing is sold. Groups that are not
  targeted keep their current value, which is what fixes the new total:

      new_total = untargeted_value / (1 - sum_of_target_fractions)

* ``sell_sources`` -- sources selected. The total stays the same; money moves
  from the selected items into the target groups, split across sources in
  proportion to their current value. If a source item happens to sit inside a
  target group, selling it shrinks that group too, so the amount to move is:

      X = needed / (1 - source_value_inside_targets / source_value)

* ``transform`` -- no sources selected, but the "transform" option is on. The
  total stays the same and the targets themselves decide what gets sold: every
  targeted group above its target is sold down to it, and the proceeds buy the
  targeted groups below theirs. If the sells raise more than the buys need, the
  rest goes into ``spare_category`` (Cash); if less, the buys are scaled down pro rata.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class TargetPlan:
    """One target group (an item type or a category) and what to do about it."""

    basis: str  # "type" or "category"
    key: str
    label: str
    types: list  # item type values that count toward this group
    current_value: float
    current_pct: float
    target_pct: float
    target_value: float = 0.0
    buy_value: float = 0.0
    sold_from_group: float = 0.0
    unit_price: float | None = None  # per-unit value derived from holdings
    buy_units: float | None = None
    candidates: list = field(default_factory=list)  # [{label, unit_price, units}]
    over_target: bool = False


@dataclass
class SourcePlan:
    """One selected source item and how much of it to sell."""

    item: object
    current_value: float
    sell_value: float
    unit_price: float | None
    sell_units: float | None
    remaining_value: float
    inside_target: bool


@dataclass
class AfterRow:
    """One category's value and share before and after the plan is carried out."""

    label: str
    before_value: float
    after_value: float
    before_pct: float
    after_pct: float
    targeted: bool = False


@dataclass
class RebalancePlan:
    mode: str  # "fresh_money", "sell_sources" or "transform"
    total_before: float = 0.0
    total_after: float = 0.0
    targets: list = field(default_factory=list)
    sources: list = field(default_factory=list)
    money_needed: float = 0.0  # fresh outside money to add (fresh_money mode)
    total_to_move: float = 0.0  # total value bought (both modes)
    spare_money: float = 0.0  # money that goes into untargeted ("don't care") groups
    shortfall: float = 0.0  # sources not worth enough to fund the plan
    after: list = field(default_factory=list)  # [AfterRow] -- the split once the plan is done
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)

    @property
    def ok(self):
        return not self.errors


def _unit_price_from_items(items):
    """
    Per-unit value (price x factor) implied by the user's own holdings of a
    type: total value / total stock. Free -- no network fetch.
    """
    total_value = 0.0
    total_stock = 0.0
    for item in items:
        if not item.last_price:
            continue
        stock = float(item.stock) if item.stock else 0.0
        if stock <= 0:
            continue
        total_value += float(item.last_price)
        total_stock += stock
    if total_stock <= 0 or total_value <= 0:
        return None
    return total_value / total_stock


def _free_value(item):
    """Sellable value of an item: last_price minus whatever part is blocked."""
    fraction = getattr(item, "free_fraction", 1.0)
    return float(item.last_price or 0) * fraction


def build_rebalance_plan(
    items,
    targets,
    source_items,
    type_to_category,
    category_types,
    type_label,
    transform=False,
    spare_category=None,
):
    """
    Build a :class:`RebalancePlan`.

    ``items``            -- iterable of the user's Item objects (all of them).
    ``targets``          -- [{"basis": "type"|"category", "key": str, "target_pct": float}, ...]
    ``source_items``     -- Item objects the user chose to sell from (may be empty).
    ``type_to_category`` -- {type_value: category_label}
    ``category_types``   -- {category_label: [type_value, ...]}
    ``type_label``       -- callable(type_value) -> human label
    ``transform``        -- with no sources, sell over-target groups to fund
                            under-target ones instead of adding new money.
    ``spare_category``   -- category that receives transform's leftover proceeds.
    """
    items = [i for i in items if i.last_price]
    items_by_type = {}
    for item in items:
        items_by_type.setdefault(item.type, []).append(item)

    value_by_type = {
        t: sum(float(i.last_price) for i in group) for t, group in items_by_type.items()
    }
    total = sum(value_by_type.values())

    if source_items:
        mode = "sell_sources"
    elif transform:
        mode = "transform"
    else:
        mode = "fresh_money"
    plan = RebalancePlan(mode=mode, total_before=total, total_after=total)

    if total <= 0:
        plan.errors.append(
            "Your portfolio has no value yet. Recalculate item prices first."
        )
        return plan

    # ---- resolve targets into groups -------------------------------------
    seen = set()
    groups = []
    targeted_categories = set()
    for entry in targets:
        basis = entry["basis"]
        key = entry["key"]
        pct = float(entry["target_pct"])
        if (basis, key) in seen:
            continue
        seen.add((basis, key))
        if basis == "category":
            types = list(category_types.get(key, []))
            label = key
            targeted_categories.add(key)
        else:
            types = [key]
            label = type_label(key)
        current = sum(value_by_type.get(t, 0.0) for t in types)
        groups.append(
            TargetPlan(
                basis=basis,
                key=key,
                label=label,
                types=types,
                current_value=current,
                current_pct=current / total * 100,
                target_pct=pct,
            )
        )

    if not groups:
        plan.errors.append("Set a target percentage on at least one type or category.")
        return plan

    # Overlap check: a type target nested inside a targeted category, or two
    # category targets sharing a type, makes the percentages contradictory.
    nested = set()
    for g in groups:
        if g.basis == "type":
            cat = type_to_category.get(g.key)
            if cat and cat in targeted_categories:
                nested.add(g.key)
                plan.errors.append(
                    f"“{g.label}” is part of the category “{cat}”, which you also "
                    f"gave a target. Target one or the other, not both."
                )
    claimed = {}
    for g in groups:
        for t in g.types:
            if t in claimed and claimed[t] is not g and t not in nested:
                plan.errors.append(
                    f"“{type_label(t)}” is counted by both “{claimed[t].label}” "
                    f"and “{g.label}”. Targets must not overlap."
                )
            claimed[t] = g

    target_fraction = sum(g.target_pct for g in groups) / 100.0
    if target_fraction <= 0:
        plan.errors.append("Target percentages must be greater than zero.")
    if target_fraction > 1.0001:
        plan.errors.append(
            f"Your targets add up to {target_fraction * 100:.1f}%, which is more than 100%."
        )
    if plan.errors:
        return plan

    targeted_value = sum(g.current_value for g in groups)
    untargeted_value = total - targeted_value

    # ---- mode: fresh outside money ---------------------------------------
    if mode == "fresh_money":
        # A blank target means "I don't care", not "hold this still". So money
        # may also be parked in the untargeted groups, and the new total is not
        # pinned by them -- it only has a floor. Two floors apply:
        #   * nothing is ever sold, so every target needs p_g * T' >= V_g;
        #   * the untargeted groups can receive money but not give it up, so
        #     the value left over for them, T' * (1 - P), must cover what they
        #     already hold.
        # The smallest T' satisfying both is the cheapest plan.
        floors = [total]
        for g in groups:
            if g.target_pct > 0:
                floors.append(g.current_value / (g.target_pct / 100.0))
        if target_fraction < 0.9999:
            floors.append(untargeted_value / (1.0 - target_fraction))
        elif untargeted_value > 0.005:
            plan.errors.append(
                "Your targets add up to 100%, but you hold "
                f"{untargeted_value:,.0f} in groups you did not target. Adding money can never "
                "get those to zero — select them as items to sell instead."
            )
            return plan
        new_total = max(floors)

        plan.total_after = new_total
        for g in groups:
            g.target_value = g.target_pct / 100.0 * new_total
            g.buy_value = max(g.target_value - g.current_value, 0.0)
            # Over-weight groups are not sold down; they are diluted by the
            # money going elsewhere, so there is simply nothing to buy.
            g.over_target = g.current_pct > g.target_pct + 0.005 and g.buy_value <= 0.005
        # Whatever is not spent on a target goes into the groups you did not
        # target -- that is what makes the target percentages land.
        plan.spare_money = max(new_total * (1.0 - target_fraction) - untargeted_value, 0.0)
        plan.money_needed = new_total - total
        plan.total_to_move = sum(g.buy_value for g in groups)

    # ---- mode: transform (targets decide what is sold) ------------------
    elif mode == "transform":
        for g in groups:
            g.target_value = g.target_pct / 100.0 * total
        excess = {g.key: max(g.current_value - g.target_value, 0.0) for g in groups}
        # A group can only be sold down as far as its unblocked value allows.
        for g in groups:
            if excess[g.key] <= 0.005:
                continue
            free = sum(_free_value(i) for t in g.types for i in items_by_type.get(t, []))
            if free < excess[g.key] - 0.005:
                plan.warnings.append(
                    f"“{g.label}” can only be sold down by {free:,.0f} — the rest is blocked — "
                    f"so it stays above its {g.target_pct:g}% target."
                )
                excess[g.key] = free
        deficit = {g.key: max(g.target_value - g.current_value, 0.0) for g in groups}
        sell_total = sum(excess.values())
        buy_total = sum(deficit.values())

        if buy_total <= 0.005:
            plan.errors.append(
                "Every target is already met or exceeded — nothing to buy."
            )
            return plan
        if sell_total <= 0.005:
            plan.errors.append(
                "Transform sells only targeted groups that are above their target, and none "
                "are. Give a lower target to something you want to sell from, tick items as "
                "sources, or turn transform off to use new money."
            )
            return plan

        buy_scale = min(sell_total / buy_total, 1.0)
        if buy_scale < 0.9999:
            plan.shortfall = buy_total - sell_total
            plan.warnings.append(
                f"Selling the over-target groups down raises {sell_total:,.0f}, but reaching "
                f"every under-target group needs {buy_total:,.0f}. The buys below are scaled "
                f"down to {buy_scale * 100:.0f}% of what each needs."
            )

        for g in groups:
            if excess[g.key] > 0.005:
                g.over_target = True
                g.sold_from_group = excess[g.key]
                g_items = [
                    i for t in g.types for i in items_by_type.get(t, []) if _free_value(i) > 0
                ]
                g_total = sum(_free_value(i) for i in g_items)
                for item in g_items:
                    value = float(item.last_price)
                    sell = excess[g.key] * _free_value(item) / g_total
                    unit = _unit_price_from_items([item])
                    plan.sources.append(
                        SourcePlan(
                            item=item,
                            current_value=value,
                            sell_value=sell,
                            unit_price=unit,
                            sell_units=(sell / unit) if unit else None,
                            remaining_value=value - sell,
                            inside_target=False,
                        )
                    )
            g.buy_value = deficit[g.key] * buy_scale

        plan.total_to_move = sum(g.buy_value for g in groups)
        plan.spare_money = max(sell_total - plan.total_to_move, 0.0)

    # ---- mode: sell selected sources -------------------------------------
    else:
        # Only the unblocked part of a source can be sold.
        sources = [i for i in source_items if _free_value(i) > 0]
        source_values = {i.pk: _free_value(i) for i in sources}
        sources_total = sum(source_values.values())
        if sources_total <= 0:
            plan.errors.append(
                "The items you selected as the source have no sellable value "
                "(nothing, or all of it is blocked)."
            )
            return plan

        targeted_types = set(claimed.keys())
        inside_total = sum(
            source_values[i.pk] for i in sources if i.type in targeted_types
        )
        ratio_inside = inside_total / sources_total
        if ratio_inside >= 0.9999:
            plan.errors.append(
                "Every item you selected as the source is itself inside a group you are "
                "targeting, so selling them cannot raise those percentages. Pick sources "
                "outside your targets."
            )
            return plan

        for g in groups:
            g.target_value = g.target_pct / 100.0 * total

        # How much of each group's value is held by the selected sources, as a
        # share of all source value: selling shrinks that group as it funds
        # others, so the amount to move depends on itself. A group that is
        # already over target contributes nothing (it cannot be bought down),
        # which makes the relation non-linear -- solve it by iteration rather
        # than letting an over-weight group cancel out an under-weight one.
        inside_share = {}
        for g in groups:
            g_source_value = sum(
                source_values[i.pk] for i in sources if i.type in set(g.types)
            )
            inside_share[g.key] = g_source_value / sources_total

        move = 0.0
        for _ in range(200):
            nxt = sum(
                max(g.target_value - g.current_value + move * inside_share[g.key], 0.0)
                for g in groups
            )
            if abs(nxt - move) < 0.001:
                move = nxt
                break
            move = nxt
        if move <= 0.005:
            plan.errors.append(
                "Your targets are already met or exceeded at the current total — nothing to buy. "
                "To bring a group down, tick its own items as the source."
            )
            return plan

        if move > sources_total + 0.005:
            plan.shortfall = move - sources_total
            plan.errors.append(
                f"Selling everything you selected raises {sources_total:,.0f}, but this plan "
                f"needs {move:,.0f}. Select more items to sell, or lower the targets."
            )
            return plan

        plan.total_to_move = move
        sold_by_type = {}
        for item in sources:
            value = source_values[item.pk]
            if value <= 0:
                continue
            sell = move * (value / sources_total)
            unit = _unit_price_from_items([item])
            plan.sources.append(
                SourcePlan(
                    item=item,
                    current_value=float(item.last_price),
                    sell_value=sell,
                    unit_price=unit,
                    sell_units=(sell / unit) if unit else None,
                    remaining_value=float(item.last_price) - sell,
                    inside_target=item.type in targeted_types,
                )
            )
            sold_by_type[item.type] = sold_by_type.get(item.type, 0.0) + sell

        for g in groups:
            g.sold_from_group = sum(sold_by_type.get(t, 0.0) for t in g.types)
            raw = g.target_value - g.current_value + g.sold_from_group
            if raw < -0.005:
                g.over_target = True
                g.buy_value = 0.0
                plan.warnings.append(
                    f"“{g.label}” is already at {g.current_pct:.1f}%, above your "
                    f"{g.target_pct:g}% target."
                )
            else:
                g.buy_value = max(raw, 0.0)

    # ---- what to buy, in units where we can tell --------------------------
    for g in groups:
        if g.basis == "type":
            unit = _unit_price_from_items(items_by_type.get(g.key, []))
            g.unit_price = unit
            g.buy_units = (g.buy_value / unit) if (unit and g.buy_value) else None
        else:
            for t in g.types:
                unit = _unit_price_from_items(items_by_type.get(t, []))
                if not unit:
                    continue
                g.candidates.append({
                    "label": type_label(t),
                    "unit_price": unit,
                    "units": (g.buy_value / unit) if g.buy_value else 0.0,
                })
            g.candidates.sort(key=lambda c: -c["unit_price"])

    plan.targets = groups
    plan.after = _after_split(
        plan, value_by_type, items_by_type, category_types, type_to_category, type_label,
        spare_category,
    )
    return plan


def _after_split(
    plan, value_by_type, items_by_type, category_types, type_to_category, type_label,
    spare_category=None,
):
    """
    Every category's share before and after the plan, so the result can be read
    as a whole portfolio rather than just the targeted rows. Sells come off the
    sold item's category; a buy lands in its target's category. Leftover money goes
    into spare_category (Cash).
    """
    after_by_type = dict(value_by_type)
    for s in plan.sources:
        after_by_type[s.item.type] = after_by_type.get(s.item.type, 0.0) - s.sell_value

    def cat_of(t):
        return type_to_category.get(t) or type_label(t)

    before_cat, after_cat, targeted = {}, {}, set()
    for t, v in value_by_type.items():
        before_cat[cat_of(t)] = before_cat.get(cat_of(t), 0.0) + v
    for t, v in after_by_type.items():
        after_cat[cat_of(t)] = after_cat.get(cat_of(t), 0.0) + v
    for g in plan.targets:
        cat = g.key if g.basis == "category" else cat_of(g.key)
        after_cat[cat] = after_cat.get(cat, 0.0) + g.buy_value
        before_cat.setdefault(cat, 0.0)
        targeted.add(cat)
    # Leftover money (transform's extra proceeds, fresh_money's spare) sits in cash.
    spare_home = spare_category
    if spare_home and plan.spare_money > 0.005:
        after_cat[spare_home] = after_cat.get(spare_home, 0.0) + plan.spare_money

    order = [c for c in category_types if c in before_cat or c in after_cat]
    order += sorted(c for c in set(before_cat) | set(after_cat) if c not in order)

    tb = plan.total_before or 1.0
    ta = plan.total_after or 1.0
    rows = []
    for c in order:
        b, a = before_cat.get(c, 0.0), max(after_cat.get(c, 0.0), 0.0)
        if b <= 0.005 and a <= 0.005:
            continue
        rows.append(AfterRow(c, b, a, b / tb * 100, a / ta * 100, c in targeted))
    if plan.spare_money > 0.005 and not spare_home:
        rows.append(AfterRow(
            "Spare money (for untargeted groups)", 0.0, plan.spare_money, 0.0,
            plan.spare_money / ta * 100,
        ))
    return rows
