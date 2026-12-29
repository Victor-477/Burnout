# ============================================================
#  Burnout — what a `break` leaves, for backends whose target disagrees
#
#  In Cryo a `break` leaves the nearest loop or `switch`. A `match` is not a
#  level: its arms are ordinary blocks, so a `break` in one leaves the loop
#  around the `match`. Go and JavaScript both compile a `match` to THEIR
#  `switch`, which their `break` does leave — so there the jump has to name
#  its target, and the target needs a label.
# ============================================================
from ast_nodes import (
    DoWhile, For, ForEach, MatchStatement, Node, Switch, While,
)

LOOPS = (While, DoWhile, For, ForEach)
LEVELS = LOOPS + (Switch, MatchStatement)


class LabelledLevels:
    """For a backend that appends lines to `self._cur`. `_levels` holds the
    enclosing statements of the current function, innermost last."""

    _levels = ()
    _nlabels = 0

    def _level(self, n: Node, emit):
        """Run `emit(n)` as a level, labelling its first line if a `break`
        inside turned out to need the name."""
        cur, at = self._cur, len(self._cur)
        level = {'node': n, 'label': None}
        outer, self._levels = self._levels, (*self._levels, level)
        emit(n)
        self._levels = outer
        if level['label']:
            line = cur[at]
            text = line.lstrip()
            cur[at] = f"{line[:len(line) - len(text)]}{level['label']}: {text}"

    def _break_text(self):
        """`break`, `break <label>`, or None when nothing here can be left."""
        for i, level in enumerate(reversed(self._levels)):
            if isinstance(level['node'], MatchStatement):
                continue
            if i == 0:
                return "break"
            if not level['label']:
                self._nlabels += 1
                level['label'] = f"_l{self._nlabels}"
            return f"break {level['label']}"
        return None

    def _in_loop(self) -> bool:
        return any(isinstance(level['node'], LOOPS) for level in self._levels)


def branch_type(a: str, b: str):
    """The type of `c ? x : y` when one branch can be null, else None.

    `c ? 5 : null` is an `int?`, and the 5 needs wrapping as in any other
    `int?`: each typed backend asked only the first branch."""
    if a == 'null':
        a, b = b, a
    if a in ('unknown', 'any', 'null', 'array', 'map', None):
        return None
    if a.endswith('?'):
        return a
    return a + '?' if b == 'null' or b == a + '?' else None
