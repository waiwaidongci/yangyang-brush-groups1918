"""组号继承算法的领域校验。

覆盖拆组、并组、无重合发新号、停用号不重发、并列确定性决胜，
以及同一份旧单、同一分组重算时组号保持一致。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.domain.numbering import (  # noqa: E402
    NumberingResult,
    allocate_numbers,
    best_assignment,
    code_number,
    group_code,
    groups_from_rows,
)


def bundle(prefix: str, index: int) -> str:
    return f'{prefix}-{index:03d}'


def make_groups(spec: dict[str, range]) -> dict[str, set[str]]:
    return {key: {bundle('LS', number) for number in numbers} for key, numbers in spec.items()}


def assert_inheritance(result: NumberingResult, expected: dict[str, str | None]) -> None:
    actual = {item.code: item.inherited_from for item in result.assignments}
    assert actual == expected, actual


def test_identical_partition_keeps_every_code():
    old = make_groups({'G01': range(1, 5), 'G02': range(5, 9), 'G03': range(9, 13)})
    result = allocate_numbers(dict(old), old, high_water=3)
    assert_inheritance(result, {'G01': 'G01', 'G02': 'G02', 'G03': 'G03'})
    assert result.retained_bundles == result.total_bundles == 12
    assert result.retired_codes == ()
    assert all(not item.issued_new for item in result.assignments)


def test_split_group_one_child_keeps_the_number():
    # G01 拆成两个新组，只有一个孩子能继承 G01，另一个发新号。
    old = make_groups({'G01': range(1, 7)})
    new = make_groups({'A': range(1, 5), 'B': range(5, 7)})
    result = allocate_numbers(new, old, high_water=1)
    assert_inheritance(result, {'G01': 'G01', 'G02': None})
    g01 = next(item for item in result.assignments if item.code == 'G01')
    g02 = next(item for item in result.assignments if item.code == 'G02')
    assert g01.shared_bundles == 4 and g01.issued_new is False
    assert g02.issued_new is True and g02.inherited_from is None
    assert result.high_water == 2


def test_merge_groups_only_one_number_survives_and_others_retire():
    # G01 与 G02 并成一组，共同刷束更多的 G02 留下，G01 停用。
    old = make_groups({'G01': range(1, 4), 'G02': range(4, 10)})
    new = make_groups({'A': range(1, 10)})
    result = allocate_numbers(new, old, high_water=2)
    assert_inheritance(result, {'G02': 'G02'})
    assert result.retired_codes == ('G01',)
    assert result.retained_bundles == 6
    # 停用号之后不得再发：新组应取 G03，而不是复用 G01。
    second = allocate_numbers(make_groups({'X': range(100, 103)}),
                              result.code_members(), result.retired_codes, result.high_water)
    assert [item.code for item in second.assignments] == ['G03']
    assert second.retired_codes == ('G01', 'G02')


def test_group_without_overlap_gets_new_number_and_old_number_retired():
    old = make_groups({'G01': range(1, 5)})
    new = make_groups({'A': range(50, 54)})  # 与旧组完全无重合
    result = allocate_numbers(new, old, high_water=1)
    assert [item.code for item in result.assignments] == ['G02']
    assert result.retired_codes == ('G01',)
    assert result.retained_bundles == 0 and result.matched_pairs == 0


def test_matching_maximizes_retained_bundles():
    # 贪心会把旧 G01 配给新 A（3 束），最优匹配却是 G01->B、G02->A（各 3 束，共 6 束）。
    old = {
        'G01': {'a', 'b', 'c'},
        'G02': {'a', 'b', 'd', 'e'},
    }
    new = {
        'A': {'a', 'b', 'd'},          # 与 G01 重合 2、与 G02 重合 3
        'B': {'a', 'b', 'c', 'f'},     # 与 G01 重合 3、与 G02 重合 2
    }
    result = allocate_numbers(new, old, high_water=2)
    by_bundle = {bundle: item.code for item in result.assignments for bundle in item.new_group}
    assert by_bundle['a'] == 'G02'  # 新组 A 继承 G02
    assert by_bundle['f'] == 'G01'  # 新组 B 继承 G01
    assert result.retained_bundles == 6
    assert result.matched_pairs == 2


def test_tie_breaking_is_deterministic():
    # 全并列的权重矩阵按旧组序优先匹配编号更小的新组（字典序决胜）。
    tied = [[1, 1], [1, 1]]
    assert best_assignment(tied) == (0, 1)

    # 两个旧组对两个新组各有 1 束共同刷束，权重完全并列。
    old = make_groups({'G01': range(1, 5), 'G02': range(5, 9)})
    new = make_groups({'A': [1, 5, 100], 'B': [2, 6, 200]})
    result_first = allocate_numbers(new, old, high_water=2)
    result_again = allocate_numbers(new, old, high_water=2)
    assert result_first.bundle_codes == result_again.bundle_codes
    codes = {tuple(sorted(item.new_group)): item.code for item in result_first.assignments}
    ordered_new = sorted(new.items(), key=lambda pair: min(pair[1]))
    assert codes[tuple(sorted(ordered_new[0][1]))] == 'G01'
    assert codes[tuple(sorted(ordered_new[1][1]))] == 'G02'
    assert result_first.retained_bundles == 2
    assert result_first.matched_pairs == 2


def test_recomputing_same_partition_against_same_sheet_is_stable():
    old = make_groups({'G01': range(1, 6), 'G02': range(6, 11)})
    new = make_groups({'A': range(1, 4), 'B': range(4, 8), 'C': range(8, 11)})
    first = allocate_numbers(new, old, high_water=2)
    second = allocate_numbers(new, old, high_water=2)
    assert first == second
    assert first.bundle_codes == second.bundle_codes


def test_retired_numbers_are_never_reissued():
    old = make_groups({'G01': range(1, 3), 'G02': range(3, 5), 'G03': range(5, 7)})
    # G02 停用，G01/G03 被继承；新组发号必须跳过 2。
    new = make_groups({'A': range(1, 3), 'B': range(5, 7), 'C': range(30, 33)})
    result = allocate_numbers(new, old, retired_codes=(), high_water=3)
    codes = {item.code: item.inherited_from for item in result.assignments}
    assert codes == {'G01': 'G01', 'G03': 'G03', 'G04': None}
    assert 'G02' in result.retired_codes
    # 再次重算时历史停用号依旧不发。
    again = allocate_numbers(make_groups({'Z': range(60, 63)}),
                             result.code_members(), result.retired_codes, result.high_water)
    assert [item.code for item in again.assignments] == ['G05']


def test_more_new_groups_than_old_all_get_unique_codes():
    old = make_groups({'G01': range(1, 5)})
    new = make_groups({'A': range(1, 3), 'B': range(3, 5), 'C': range(9, 11)})
    result = allocate_numbers(new, old, high_water=1)
    codes = sorted(item.code for item in result.assignments)
    assert codes == ['G01', 'G02', 'G03']
    assert len(set(codes)) == 3


def test_groups_from_rows_roundtrip():
    rows = [
        {'id': 'LS-001', 'group': 'G01'},
        {'id': 'LS-002', 'group': 'G01'},
        {'id': 'LS-003', 'group': 'G02'},
    ]
    assert groups_from_rows(rows) == {'G01': {'LS-001', 'LS-002'}, 'G02': {'LS-003'}}
    assert group_code(7) == 'G07' and code_number('G07') == 7


def main():
    checks = [value for name, value in sorted(globals().items()) if name.startswith('test_')]
    for check in checks:
        check()
        print(f'PASS {check.__name__}')
    print(f'\n{len(checks)} 项组号继承领域校验全部通过。')


if __name__ == '__main__':
    main()
