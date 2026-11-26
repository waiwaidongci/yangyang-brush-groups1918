"""组号继承：新旧分组按共同刷束一对一继承组号。

换班重算后，刷束可能被拆组或并组。为了让班长仍能按组号找到首件记录，
新旧组之间按共同刷束数构造二分图，做最大权一对一匹配，使保留原组号的
刷束总数最多。匹配权重并列时用确定性的字典序规则决胜，保证同一份旧单、
同一分组重算得到完全一致的组号。
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class GroupAssignment:
    """一个新组的组号分配结果。"""

    code: str
    new_group: tuple[str, ...]
    inherited_from: str | None
    shared_bundles: int
    retained_bundles: int
    issued_new: bool


@dataclass(frozen=True)
class NumberingResult:
    """整次重算的组号分配结果。"""

    assignments: tuple[GroupAssignment, ...]
    bundle_codes: dict[str, str]
    retired_codes: tuple[str, ...]
    high_water: int
    retained_bundles: int
    total_bundles: int
    matched_pairs: int

    def code_members(self) -> dict[str, tuple[str, ...]]:
        return {item.code: item.new_group for item in self.assignments}


def group_code(number: int) -> str:
    return f'G{number:02d}'


def code_number(code: str) -> int:
    return int(code[1:])


def best_assignment(weights: list[list[int]]) -> tuple[int, ...]:
    """在二分图上求最大权一对一匹配，权重并列按旧组序优先匹配编号更小的新组。

    候选组数最多 8 个（见 project.SETTINGS），枚举排列即可，且天然确定性。
    只允许共同刷束数大于零的边参与匹配；返回与旧组等长的元组，第 i 项是该
    旧组匹配的新组序号，未匹配记 -1。
    """
    old_count = len(weights)
    new_count = len(weights[0]) if weights else 0

    def search(old_index: int, chosen: frozenset[int], score: int):
        if old_index == old_count:
            return score, ()
        # 旧组可以不匹配（与所有新组都无共同刷束，或新组已被其它旧组占用）。
        best_score, best_tail = search(old_index + 1, chosen, score)
        best_tail = (-1,) + best_tail
        for new_index in range(new_count):
            edge = weights[old_index][new_index]
            if new_index in chosen or edge <= 0:
                continue
            candidate_score, tail = search(
                old_index + 1, chosen | {new_index}, score + edge)
            # 同分优先建立继承（-1 不占用真实新组），再按新组序号字典序决胜。
            if candidate_score > best_score or (
                    candidate_score == best_score and best_tail[0] == -1):
                best_score, best_tail = candidate_score, (new_index,) + tail
        return best_score, best_tail

    if old_count == 0:
        return ()
    _, pairs = search(0, frozenset(), 0)
    return pairs


def _ordered_new_groups(new_groups: dict[str, set[str]]) -> list[tuple[str, tuple[str, ...]]]:
    """新组按组内最小刷束编号排序，保证无基线时与展示顺序一致、重算可复现。"""
    prepared = [(key, tuple(sorted(members))) for key, members in new_groups.items()]
    prepared.sort(key=lambda item: item[1][0])
    return prepared


def allocate_numbers(new_groups: dict[str, set[str]],
                     old_groups: dict[str, set[str]] | None = None,
                     retired_codes: tuple[str, ...] = (),
                     high_water: int = 0) -> NumberingResult:
    """按共同刷束把旧组号一对一继承给新组。

    new_groups：本次运行的分组，键为运行内临时组标识，值为刷束编号集合。
    old_groups：上一份正式交接单确认的分组，键为组号（如 G01），值为刷束集合。
    retired_codes：历史上已停用、不得再发的组号。
    high_water：历史上已发出的最大号码。
    """
    old_groups = old_groups or {}
    retired_numbers = {code_number(code) for code in retired_codes}
    ordered = _ordered_new_groups(new_groups)
    new_keys = [key for key, _ in ordered]
    new_members = [set(members) for _, members in ordered]
    old_codes = sorted(old_groups.keys(), key=code_number)
    old_members = [set(old_groups[code]) for code in old_codes]

    weights = [[len(old & new) for new in new_members] for old in old_members]
    pairs = best_assignment(weights)

    assignments: list[GroupAssignment] = []
    used_numbers: set[int] = set()
    retained_total = 0
    matched_pairs = 0
    matched_new_indices: set[int] = set()

    # 先落继承匹配：best_assignment 只返回共同刷束数大于零的匹配。
    for old_index, new_index in enumerate(pairs):
        if new_index < 0:
            continue
        number = code_number(old_codes[old_index])
        code = group_code(number)
        used_numbers.add(number)
        matched_new_indices.add(new_index)
        retained_total += weights[old_index][new_index]
        matched_pairs += 1
        assignments.append(GroupAssignment(
            code=code, new_group=tuple(sorted(new_members[new_index])),
            inherited_from=old_codes[old_index],
            shared_bundles=weights[old_index][new_index],
            retained_bundles=weights[old_index][new_index], issued_new=False,
        ))

    # 无重合的新组发新号：从水位号之后取未使用、未停用的最小整数。
    next_number = high_water
    for new_index, key in enumerate(new_keys):
        if new_index in matched_new_indices:
            continue
        next_number += 1
        while next_number in used_numbers or next_number in retired_numbers:
            next_number += 1
        code = group_code(next_number)
        used_numbers.add(next_number)
        high_water = max(high_water, next_number)
        assignments.append(GroupAssignment(
            code=code, new_group=tuple(sorted(new_members[new_index])),
            inherited_from=None, shared_bundles=0, retained_bundles=0, issued_new=True,
        ))

    # 未被任何新组继承的旧组号停用，且今后不再发出。
    inherited_old = {item.inherited_from for item in assignments if item.inherited_from}
    newly_retired = {code_number(code) for code in old_codes if code not in inherited_old}
    retired_all = tuple(group_code(number)
                        for number in sorted(retired_numbers | newly_retired))
    high_water = max([high_water, *(used_numbers or [0])])

    assignments.sort(key=lambda item: code_number(item.code))
    bundle_codes = {bundle: item.code for item in assignments for bundle in item.new_group}
    total_bundles = sum(len(members) for members in new_members)
    return NumberingResult(
        assignments=tuple(assignments), bundle_codes=bundle_codes,
        retired_codes=retired_all,
        high_water=high_water, retained_bundles=retained_total,
        total_bundles=total_bundles, matched_pairs=matched_pairs,
    )


def groups_from_rows(rows: list[dict], group_column: str = 'group',
                     id_column: str = 'id') -> dict[str, set[str]]:
    """从交接单成员表读出组号到刷束编号集合的映射。"""
    groups: dict[str, set[str]] = {}
    for row in rows:
        groups.setdefault(row[group_column], set()).add(row[id_column])
    return groups
